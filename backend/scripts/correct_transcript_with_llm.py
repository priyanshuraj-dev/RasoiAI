"""Standalone Gemini LLM context-aware transcript correction experiment.

Reads backend/scripts/output/paneer_lababdar_context_input.json, processes one
complete WhisperX segment at a time using surrounding context, validates the
structured JSON response with Pydantic (up to 2 retries on malformed responses),
enforces conservative uncertainty/manual-review rules, and saves corrected JSON.

Also supports `--reevaluate-from` to re-evaluate an existing v1 correction JSON
against the strengthened v2 conservative rules without calling the Gemini API.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import httpx
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_PATH = SCRIPTS_DIR / "output" / "paneer_lababdar_context_input.json"
DEFAULT_OUTPUT_PATH = SCRIPTS_DIR / "output" / "paneer_lababdar_corrected_transcript.json"
DEFAULT_V2_OUTPUT_PATH = SCRIPTS_DIR / "output" / "paneer_lababdar_corrected_transcript_v2.json"
DEFAULT_ENV_PATH = BACKEND_DIR / ".env"
DEFAULT_GEMINI_MODEL = "gemini-3-flash-preview"
MAX_MALFORMED_RETRIES = 2
DEFAULT_TRANSCRIPT_BATCH_SIZE = 7

ConfidenceLevel = Literal["high", "medium", "low"]
EvidenceType = Literal[
    "linguistic_context",
    "neighboring_context",
    "cooking_context",
    "recipe_title_context",
    "uncertain",
]

_SEED_SPECULATION_TOKENS = ("मगज", "melon seed", "watermelon seed", "magaz")


class CorrectionItem(BaseModel):
    """Individual ASR correction applied to a segment span."""

    model_config = ConfigDict(extra="forbid")

    original_text: str = Field(..., min_length=1)
    corrected_text: str = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)
    confidence: ConfidenceLevel
    evidence_type: EvidenceType


class UncertainTermItem(BaseModel):
    """Term with multiple plausible interpretations retained without guessing."""

    model_config = ConfigDict(extra="forbid")

    raw_term: str = Field(..., min_length=1)
    possible_interpretations: list[str] = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)
    evidence_type: EvidenceType
    confidence: ConfidenceLevel

    @field_validator("possible_interpretations")
    @classmethod
    def validate_non_empty_interpretations(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if item and item.strip()]
        if not cleaned:
            raise ValueError("possible_interpretations must contain at least one non-empty value.")
        return cleaned


class QuantityUncertaintyFlag(BaseModel):
    """Allowed only when flagging an uncertain ASR quantity, never for silent edits."""

    model_config = ConfigDict(extra="forbid")

    original_quantity: str = Field(..., min_length=1)
    flagged_as_uncertain: Literal[True]
    possible_interpretations: list[str] = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)
    evidence_type: EvidenceType = "uncertain"
    confidence: ConfidenceLevel = "low"


class LlmSegmentCorrectionResponse(BaseModel):
    """Strict schema expected from the Gemini JSON response for one segment."""

    model_config = ConfigDict(extra="forbid")

    segment_id: int
    original_raw_text: str
    corrected_text: str = Field(..., min_length=1)
    corrections: list[CorrectionItem]
    uncertain_terms: list[UncertainTermItem]
    quantity_changes: list[QuantityUncertaintyFlag]
    needs_manual_review: bool


class SegmentCorrectionOutput(LlmSegmentCorrectionResponse):
    """Final persisted segment record preserving parent WhisperX timestamps."""

    start: float | None
    end: float | None
    avg_logprob: float | None = None
    source_whisperx_segment_id: int | None = None
    asr_model: str | None = None
    manual_review_reasons: list[str] = Field(default_factory=list)


class CorrectionSummary(BaseModel):
    """Aggregate summary across all corrected segments."""

    model_config = ConfigDict(extra="forbid")

    total_segments: int
    segments_with_corrections: int
    total_corrections: int
    total_uncertain_terms: int
    total_quantity_flags: int
    segments_needing_manual_review: int
    verification_disclaimer: str


class CorrectedTranscriptOutput(BaseModel):
    """Top-level persisted JSON document for the corrected transcript experiment."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    recipe_title: str
    model_used: str
    correction_summary: CorrectionSummary
    segments: list[SegmentCorrectionOutput]


class LlmBatchSegmentCorrectionResponse(BaseModel):
    """Strict container schema expected from a batched Gemini transcript correction call."""

    model_config = ConfigDict(extra="forbid")

    segments: list[LlmSegmentCorrectionResponse]


SegmentLlmCaller = Callable[[str, str], str]

SYSTEM_INSTRUCTION = """You are a conservative Hindi-English (Hinglish) ASR transcript editor for Indian cooking videos.
Your task is to correct ONLY clear Whisper ASR mistakes in ONE segment at a time using surrounding context, while strictly obeying all fidelity and uncertainty rules:

CRITICAL CORRECTION RULES:
1. Preserve the exact meaning of the original speech. Keep `original_raw_text` character-for-character identical to the input.
2. Never infer an ingredient solely because it is commonly used in the recipe.
3. Never infer a specific seed type (such as melon seeds / मगज) from the generic word 'बीज' or ambiguous 'बेच'.
4. Never silently resolve an uncertain quantity. If a quantity looks ASR-distorted (e.g., 'दस्त'), keep the original quantity token in `corrected_text`, flag it in `quantity_changes` with `flagged_as_uncertain: true`, and set `needs_manual_review: true`.
5. Using the recipe title to suggest a correction is allowed, but it MUST use `evidence_type: "recipe_title_context"` (never `linguistic_context`) and MUST set `needs_manual_review: true`.
6. Preserve incomplete or truncated speech exactly when its intended meaning cannot be established. Never complete missing words or sentences.
7. Do not force a single corrected word when evidence is insufficient; retain ambiguity in `uncertain_terms` (including `evidence_type` and `confidence`) and set `needs_manual_review: true`.
8. Do not remove repetitions or spoken details unless they are clearly ASR artifacts.
9. Never claim any correction is verified by audio or video.

Allowed `evidence_type` values ONLY:
- `linguistic_context`
- `neighboring_context`
- `cooking_context`
- `recipe_title_context`
- `uncertain`

Set `needs_manual_review: true` whenever ANY of these apply:
- A quantity is uncertain.
- An ingredient or term has multiple plausible interpretations.
- A correction depends primarily on `recipe_title_context`.
- The original speech is incomplete or truncated.
- A correction has `low` confidence or `uncertain` evidence_type.

Return ONLY valid JSON matching the requested schema, with no markdown fences."""


def load_gemini_config(env_path: Path = DEFAULT_ENV_PATH) -> tuple[str, str]:
    """Read GEMINI_API_KEY and configurable GEMINI_MODEL from environment or backend/.env."""
    file_values = dotenv_values(env_path) if env_path.exists() else {}

    api_key = (
        os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
        or file_values.get("GEMINI_API_KEY")
        or file_values.get("GOOGLE_API_KEY")
        or ""
    ).strip()

    if not api_key:
        raise RuntimeError(
            "Missing GEMINI_API_KEY. Set GEMINI_API_KEY in backend/.env or your environment."
        )

    model_name = (
        os.environ.get("GEMINI_MODEL")
        or file_values.get("GEMINI_MODEL")
        or DEFAULT_GEMINI_MODEL
    ).strip()

    return api_key, model_name


def compute_manual_review_requirements(
    *,
    corrections: list[CorrectionItem],
    uncertain_terms: list[UncertainTermItem],
    quantity_changes: list[QuantityUncertaintyFlag],
    has_incomplete_speech: bool,
) -> tuple[bool, list[str]]:
    """Determine deterministically whether a segment requires human review and why."""
    reasons: list[str] = []

    if quantity_changes:
        reasons.append("uncertain_quantity")

    if uncertain_terms:
        reasons.append("uncertain_terms_present")

    if any(c.evidence_type == "recipe_title_context" for c in corrections):
        reasons.append("recipe_title_context_inference")

    if any(c.evidence_type == "uncertain" for c in corrections):
        reasons.append("uncertain_correction_evidence")

    if any(c.confidence == "low" for c in corrections):
        reasons.append("low_confidence_correction")

    if has_incomplete_speech:
        reasons.append("incomplete_or_truncated_speech")

    return len(reasons) > 0, reasons


def _filter_seed_speculation(items: list[str]) -> list[str]:
    return [
        interp
        for interp in items
        if not any(tok in interp.lower() for tok in _SEED_SPECULATION_TOKENS)
    ]


def enforce_conservative_segment_rules(
    *,
    segment_id: int,
    original_raw_text: str,
    corrected_text: str,
    corrections: list[CorrectionItem],
    uncertain_terms: list[UncertainTermItem],
    quantity_changes: list[QuantityUncertaintyFlag],
    needs_manual_review: bool,
    has_incomplete_speech: bool,
) -> tuple[
    str,
    list[CorrectionItem],
    list[UncertainTermItem],
    list[QuantityUncertaintyFlag],
    bool,
    list[str],
]:
    """Enforce conservative uncertainty, non-speculation, and manual-review invariants."""
    updated_text = corrected_text
    cleaned_corrections: list[CorrectionItem] = []
    uncertain_raw_terms = {t.raw_term for t in uncertain_terms}
    uncertain_qty_tokens = {q.original_quantity for q in quantity_changes}

    for corr in corrections:
        evidence = corr.evidence_type
        reason_lower = corr.reason.lower()

        # Reclassify recipe-title-based guesses out of linguistic/neighboring evidence.
        if "recipe title" in reason_lower or "recipe_title" in reason_lower:
            evidence = "recipe_title_context"

        # Remove unsupported seed-type speculation unless melon/watermelon is explicitly in original raw text.
        has_explicit_seed_source = any(
            tok in original_raw_text.lower() for tok in ("खरब", "तर्ब", "melon")
        )
        reason_text = corr.reason
        if not has_explicit_seed_source and any(tok in reason_lower for tok in _SEED_SPECULATION_TOKENS):
            reason_text = (
                "Generic phonetic similarity at truncated ending; specific seed type cannot be established."
            )
            evidence = "uncertain"

        # Never silently resolve an uncertain quantity in corrected_text.
        qty_match = next(
            (q for q in uncertain_qty_tokens if q in corr.original_text),
            None,
        )
        if qty_match is not None and qty_match not in updated_text:
            # Restore only the uncertain quantity token if the correction replaced it,
            # while leaving non-quantity neighboring fixes intact where separate.
            if corr.original_text in updated_text:
                pass
            elif corr.corrected_text in updated_text:
                # Try preserving non-quantity suffix if both are two tokens (e.g., "दस्त काज" -> "दस काजू" => "दस्त काजू")
                orig_parts = corr.original_text.split()
                corr_parts = corr.corrected_text.split()
                if (
                    len(orig_parts) >= 2
                    and len(corr_parts) >= 2
                    and orig_parts[0] == qty_match
                ):
                    restored = " ".join([qty_match, *corr_parts[1:]])
                    updated_text = updated_text.replace(corr.corrected_text, restored, 1)
                    if restored != corr.original_text:
                        cleaned_corrections.append(
                            CorrectionItem(
                                original_text=" ".join(orig_parts[1:]),
                                corrected_text=" ".join(corr_parts[1:]),
                                reason="Clipped noun corrected while preserving uncertain original quantity.",
                                confidence=corr.confidence,
                                evidence_type=evidence,
                            )
                        )
                    continue
                updated_text = updated_text.replace(corr.corrected_text, corr.original_text, 1)
                continue

        # Never force a single corrected word for an uncertain/low-confidence term at truncated speech.
        if (
            corr.original_text in uncertain_raw_terms
            and (evidence == "uncertain" or corr.confidence == "low" or has_incomplete_speech)
        ):
            if corr.corrected_text in updated_text:
                updated_text = updated_text.replace(corr.corrected_text, corr.original_text, 1)
            continue

        cleaned_corrections.append(
            CorrectionItem(
                original_text=corr.original_text,
                corrected_text=corr.corrected_text,
                reason=reason_text,
                confidence=corr.confidence,
                evidence_type=evidence,
            )
        )

    cleaned_uncertain: list[UncertainTermItem] = []
    has_explicit_seed_source = any(
        tok in original_raw_text.lower() for tok in ("खरब", "तर्ब", "melon")
    )
    for term in uncertain_terms:
        filtered_interps = (
            list(term.possible_interpretations)
            if has_explicit_seed_source
            else _filter_seed_speculation(term.possible_interpretations)
        )
        if not filtered_interps:
            filtered_interps = [term.raw_term]
        reason_text = term.reason
        if not has_explicit_seed_source and any(tok in reason_text.lower() for tok in _SEED_SPECULATION_TOKENS):
            reason_text = (
                "Ambiguous word at truncated segment end; specific seed type cannot be established without more audio."
            )
        cleaned_uncertain.append(
            UncertainTermItem(
                raw_term=term.raw_term,
                possible_interpretations=filtered_interps,
                reason=reason_text,
                evidence_type=term.evidence_type,
                confidence=term.confidence,
            )
        )

    must_review, review_reasons = compute_manual_review_requirements(
        corrections=cleaned_corrections,
        uncertain_terms=cleaned_uncertain,
        quantity_changes=quantity_changes,
        has_incomplete_speech=has_incomplete_speech,
    )

    final_manual_review = bool(needs_manual_review or must_review)
    if final_manual_review and not review_reasons:
        review_reasons = ["flagged_by_model"]

    return (
        updated_text or original_raw_text,
        cleaned_corrections,
        cleaned_uncertain,
        quantity_changes,
        final_manual_review,
        review_reasons,
    )


def build_segment_prompt(
    *,
    metadata: dict[str, Any],
    segment_context: dict[str, Any],
    candidate_sentences: list[dict[str, Any]],
    general_cooking_vocabulary: dict[str, Any],
    recipe_title_terms: dict[str, Any],
    segment_warnings: list[dict[str, Any]],
    retry_feedback: str | None = None,
) -> str:
    """Build the single-segment context prompt for Gemini JSON output."""
    context_payload = {
        "metadata": {
            "recipe_title": metadata.get("recipe_title"),
            "primary_language": metadata.get("primary_language"),
            "secondary_language": metadata.get("secondary_language"),
            "domain": metadata.get("domain"),
            "detected_language": metadata.get("detected_language"),
        },
        "current_segment": {
            "segment_id": segment_context["segment_id"],
            "start": segment_context["start"],
            "end": segment_context["end"],
            "avg_logprob": segment_context.get("avg_logprob"),
            "original_raw_text": segment_context["raw_text"],
        },
        "previous_segment_raw_text": segment_context.get("previous_segment_raw_text"),
        "next_segment_raw_text": segment_context.get("next_segment_raw_text"),
        "candidate_sentences_in_segment": [
            {
                "sentence_id": s["sentence_id"],
                "raw_text": s["raw_text"],
                "is_incomplete": s.get("is_incomplete"),
                "boundary_ambiguous": s.get("boundary_ambiguous"),
            }
            for s in candidate_sentences
        ],
        "segment_correction_warnings": [
            {
                "category": w["category"],
                "sentence_id": w.get("sentence_id"),
                "raw_text": w["raw_text"],
                "detail": w["detail"],
            }
            for w in segment_warnings
        ],
        "recipe_title_terms": recipe_title_terms,
        "general_cooking_vocabulary": general_cooking_vocabulary,
        "required_json_schema": {
            "segment_id": segment_context["segment_id"],
            "original_raw_text": "exact copy of current_segment.original_raw_text",
            "corrected_text": "conservative corrected text preserving incomplete speech and uncertain quantities unchanged",
            "corrections": [
                {
                    "original_text": "string",
                    "corrected_text": "string",
                    "reason": "string",
                    "confidence": "high | medium | low",
                    "evidence_type": "linguistic_context | neighboring_context | cooking_context | recipe_title_context | uncertain",
                }
            ],
            "uncertain_terms": [
                {
                    "raw_term": "string",
                    "possible_interpretations": ["string"],
                    "reason": "string",
                    "evidence_type": "linguistic_context | neighboring_context | cooking_context | recipe_title_context | uncertain",
                    "confidence": "high | medium | low",
                }
            ],
            "quantity_changes": [
                {
                    "original_quantity": "string (leave quantity_changes=[] unless flagging an uncertain quantity)",
                    "flagged_as_uncertain": True,
                    "possible_interpretations": ["string"],
                    "reason": "string",
                    "evidence_type": "uncertain",
                    "confidence": "low",
                }
            ],
            "needs_manual_review": True,
        },
    }

    prompt = (
        "Correct clear ASR mistakes in `current_segment` ONLY, returning strict JSON matching `required_json_schema`.\n"
        "Remember: never infer ingredients or seed types from recipe popularity, never silently alter an uncertain quantity, "
        "use `recipe_title_context` when relying on recipe title, and set `needs_manual_review: true` whenever any uncertainty, "
        "incomplete speech, recipe-title inference, or low-confidence edit is present.\n"
        f"INPUT:\n{json.dumps(context_payload, indent=2, ensure_ascii=False)}"
    )
    if retry_feedback:
        prompt += (
            f"\n\nPREVIOUS RESPONSE WAS REJECTED FOR SCHEMA/INVARIANT ERROR:\n{retry_feedback}\n"
            "Fix the JSON structure and invariants strictly."
        )
    return prompt


def build_batch_transcript_prompt(
    *,
    metadata: dict[str, Any],
    batch_items: list[dict[str, Any]],
    general_cooking_vocabulary: dict[str, Any],
    recipe_title_terms: dict[str, Any],
    retry_feedback: str | None = None,
) -> str:
    """Build a batched multi-segment context prompt sharing metadata and vocabulary once."""
    payload = {
        "metadata": {
            "recipe_title": metadata.get("recipe_title"),
            "primary_language": metadata.get("primary_language"),
            "secondary_language": metadata.get("secondary_language"),
            "domain": metadata.get("domain"),
            "detected_language": metadata.get("detected_language"),
        },
        "recipe_title_terms": recipe_title_terms,
        "general_cooking_vocabulary": general_cooking_vocabulary,
        "segments_to_correct": [
            {
                "segment_id": item["segment_context"]["segment_id"],
                "start": item["segment_context"]["start"],
                "end": item["segment_context"]["end"],
                "avg_logprob": item["segment_context"].get("avg_logprob"),
                "original_raw_text": item["segment_context"]["raw_text"],
                "previous_segment_raw_text": item["segment_context"].get("previous_segment_raw_text"),
                "next_segment_raw_text": item["segment_context"].get("next_segment_raw_text"),
                "candidate_sentences_in_segment": [
                    {
                        "sentence_id": s["sentence_id"],
                        "raw_text": s["raw_text"],
                        "is_incomplete": s.get("is_incomplete"),
                        "boundary_ambiguous": s.get("boundary_ambiguous"),
                    }
                    for s in item["candidate_sentences"]
                ],
                "segment_correction_warnings": [
                    {
                        "category": w["category"],
                        "sentence_id": w.get("sentence_id"),
                        "raw_text": w["raw_text"],
                        "detail": w["detail"],
                    }
                    for w in item["segment_warnings"]
                ],
            }
            for item in batch_items
        ],
        "required_json_schema": {
            "segments": [
                {
                    "segment_id": "exact integer segment_id from segments_to_correct (one entry per input segment, no duplicates or omissions)",
                    "original_raw_text": "exact character-for-character copy of segment.original_raw_text",
                    "corrected_text": "conservative corrected text preserving incomplete speech and uncertain quantities unchanged",
                    "corrections": [
                        {
                            "original_text": "string",
                            "corrected_text": "string",
                            "reason": "string",
                            "confidence": "high | medium | low",
                            "evidence_type": "linguistic_context | neighboring_context | cooking_context | recipe_title_context | uncertain",
                        }
                    ],
                    "uncertain_terms": [
                        {
                            "raw_term": "string",
                            "possible_interpretations": ["string"],
                            "reason": "string",
                            "evidence_type": "linguistic_context | neighboring_context | cooking_context | recipe_title_context | uncertain",
                            "confidence": "high | medium | low",
                        }
                    ],
                    "quantity_changes": [
                        {
                            "original_quantity": "string (leave quantity_changes=[] unless flagging an uncertain quantity)",
                            "flagged_as_uncertain": True,
                            "possible_interpretations": ["string"],
                            "reason": "string",
                            "evidence_type": "uncertain",
                            "confidence": "low",
                        }
                    ],
                    "needs_manual_review": True,
                }
            ]
        },
    }

    prompt = (
        "Correct clear ASR mistakes for EACH segment in `segments_to_correct`, preserving every segment_id and "
        "character-for-character `original_raw_text`, and returning ONE top-level JSON object matching `required_json_schema`.\n"
        "Remember: never drop or duplicate segments, never infer ingredients or seed types from recipe popularity, "
        "never silently alter an uncertain quantity, use `recipe_title_context` when relying on recipe title, "
        "and set `needs_manual_review: true` whenever uncertainty, incomplete speech, recipe-title inference, or low-confidence edits exist.\n"
        f"INPUT:\n{json.dumps(payload, indent=2, ensure_ascii=False)}"
    )
    if retry_feedback:
        prompt += (
            f"\n\nPREVIOUS BATCH RESPONSE HAD ERRORS:\n{retry_feedback}\n"
            "Return valid JSON preserving every input segment_id and exact original_raw_text."
        )
    return prompt


_TRANSIENT_HTTP_STATUS_CODES = {429, 500, 502, 503, 504}
_TRANSIENT_RETRY_DELAYS = (5.0, 10.0, 20.0)


def call_gemini_generate_content(
    *,
    api_key: str,
    model_name: str,
    system_instruction: str,
    user_prompt: str,
    timeout_seconds: float = 180.0,
) -> str:
    """Invoke Gemini REST generateContent with JSON response mode and header auth."""
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:generateContent"
    )
    generation_config: dict[str, Any] = {
        "temperature": 0.1,
        "responseMimeType": "application/json",
    }
    if "gemini-3" in model_name.lower():
        generation_config["thinkingConfig"] = {"thinkingLevel": "low"}

    body = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": generation_config,
    }

    response: httpx.Response | None = None
    last_exc: Exception | None = None
    with httpx.Client(timeout=timeout_seconds) as client:
        for attempt in range(len(_TRANSIENT_RETRY_DELAYS) + 1):
            try:
                response = client.post(
                    url,
                    headers={
                        "Content-Type": "application/json",
                        "x-goog-api-key": api_key,
                    },
                    json=body,
                )
            except httpx.TimeoutException as exc:
                last_exc = exc
                if attempt < len(_TRANSIENT_RETRY_DELAYS):
                    time.sleep(_TRANSIENT_RETRY_DELAYS[attempt])
                    continue
                raise RuntimeError(f"Gemini API timed out after retries: {exc}") from exc

            if response.status_code == 200:
                break
            if response.status_code == 429 and (
                "PerDay" in response.text or "per day limit exceeded" in response.text.lower()
            ):
                break
            if (
                response.status_code in _TRANSIENT_HTTP_STATUS_CODES
                and attempt < len(_TRANSIENT_RETRY_DELAYS)
            ):
                time.sleep(_TRANSIENT_RETRY_DELAYS[attempt])
                continue
            break

    if response is None:
        raise RuntimeError(f"Gemini API request failed: {last_exc}")
    if response.status_code != 200:
        raise RuntimeError(
            f"Gemini API returned HTTP {response.status_code}: {response.text[:300]}"
        )

    payload = response.json()
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise RuntimeError("Gemini API returned no candidates.")

    parts = candidates[0].get("content", {}).get("parts", [])
    if not isinstance(parts, list) or not parts or "text" not in parts[0]:
        raise RuntimeError("Gemini API returned an unexpected candidate payload.")

    return str(parts[0]["text"])


def _strip_optional_markdown_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _validate_parsed_segment(
    parsed_segment: Any,
    *,
    expected_segment_id: int,
    expected_raw_text: str,
    has_incomplete_speech: bool = False,
) -> LlmSegmentCorrectionResponse:
    """Validate one parsed segment object against schema and conservative invariants."""
    validated = LlmSegmentCorrectionResponse.model_validate(parsed_segment)

    if validated.segment_id != expected_segment_id:
        raise ValueError(
            f"segment_id mismatch: expected {expected_segment_id}, got {validated.segment_id}."
        )
    if validated.original_raw_text != expected_raw_text:
        # Allow an LLM to drop/trim only broken U+FFFD replacement glyphs; stored record keeps exact expected_raw_text.
        if not (
            "\ufffd" in expected_raw_text
            and validated.original_raw_text.replace("\ufffd", "").strip()
            == expected_raw_text.replace("\ufffd", "").strip()
        ):
            raise ValueError(
                "original_raw_text was modified; it must exactly match the input segment raw_text."
            )

    for corr in validated.corrections:
        reason_lower = corr.reason.lower()
        if (
            ("recipe title" in reason_lower or "recipe_title" in reason_lower)
            and corr.evidence_type != "recipe_title_context"
        ):
            raise ValueError(
                "Recipe-title-based corrections must use evidence_type='recipe_title_context'."
            )

    must_review, _ = compute_manual_review_requirements(
        corrections=validated.corrections,
        uncertain_terms=validated.uncertain_terms,
        quantity_changes=validated.quantity_changes,
        has_incomplete_speech=has_incomplete_speech,
    )
    if must_review and not validated.needs_manual_review:
        raise ValueError(
            "needs_manual_review must be true when uncertainty, incomplete speech, or recipe_title_context exists."
        )

    return validated


def validate_segment_llm_response(
    raw_response_text: str,
    *,
    expected_segment_id: int,
    expected_raw_text: str,
    has_incomplete_speech: bool = False,
) -> LlmSegmentCorrectionResponse:
    """Parse and strictly validate Gemini JSON output against schema and conservative invariants."""
    cleaned_json = _strip_optional_markdown_fences(raw_response_text)
    parsed = json.loads(cleaned_json)
    return _validate_parsed_segment(
        parsed,
        expected_segment_id=expected_segment_id,
        expected_raw_text=expected_raw_text,
        has_incomplete_speech=has_incomplete_speech,
    )


def correct_single_segment_with_retries(
    *,
    system_instruction: str,
    prompt_builder: Callable[[str | None], str],
    expected_segment_id: int,
    expected_raw_text: str,
    has_incomplete_speech: bool = False,
    llm_caller: SegmentLlmCaller,
    max_retries: int = MAX_MALFORMED_RETRIES,
) -> LlmSegmentCorrectionResponse:
    """Call LLM for one segment and retry malformed responses up to max_retries times."""
    retry_feedback: str | None = None
    last_error: Exception | None = None

    for attempt in range(max_retries + 1):
        prompt = prompt_builder(retry_feedback)
        raw_reply = llm_caller(system_instruction, prompt)
        try:
            return validate_segment_llm_response(
                raw_reply,
                expected_segment_id=expected_segment_id,
                expected_raw_text=expected_raw_text,
                has_incomplete_speech=has_incomplete_speech,
            )
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            last_error = exc
            retry_feedback = str(exc)
            if attempt >= max_retries:
                break

    raise RuntimeError(
        f"Segment {expected_segment_id} failed validation after {max_retries + 1} attempts: {last_error}"
    )


def _segment_has_incomplete_speech(
    segment_sentences: list[dict[str, Any]],
    segment_warnings: list[dict[str, Any]],
) -> bool:
    # Missing terminal punctuation / truncated speech directly flags incomplete speech.
    if any(
        "missing_terminal_punctuation" in (s.get("incompleteness_reasons") or [])
        for s in segment_sentences
    ):
        return True
    if any(
        w.get("category") == "incomplete_speech" and "missing_terminal_punctuation" in str(w.get("detail", ""))
        for w in segment_warnings
    ):
        return True
    return False


def _build_output_document(
    *,
    job_id: str,
    recipe_title: str,
    model_used: str,
    segments: list[SegmentCorrectionOutput],
) -> CorrectedTranscriptOutput:
    summary = CorrectionSummary(
        total_segments=len(segments),
        segments_with_corrections=sum(1 for s in segments if s.corrections),
        total_corrections=sum(len(s.corrections) for s in segments),
        total_uncertain_terms=sum(len(s.uncertain_terms) for s in segments),
        total_quantity_flags=sum(len(s.quantity_changes) for s in segments),
        segments_needing_manual_review=sum(1 for s in segments if s.needs_manual_review),
        verification_disclaimer=(
            "Corrections are conservative LLM proposals using linguistic and cooking context only; "
            "they have not been verified against raw audio playback or video frames."
        ),
    )
    return CorrectedTranscriptOutput(
        job_id=job_id,
        recipe_title=recipe_title,
        model_used=model_used,
        correction_summary=summary,
        segments=segments,
    )


def _parse_batch_correction_reply(
    raw_reply: str,
    *,
    expected_records: dict[int, tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], str, bool]],
) -> tuple[dict[int, LlmSegmentCorrectionResponse], dict[int, str], list[str]]:
    """Validate each returned segment independently so partial batch errors isolate cleanly."""
    cleaned_json = _strip_optional_markdown_fences(raw_reply)
    parsed = json.loads(cleaned_json)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("segments"), list):
        raise ValueError("Batch transcript correction response must be a JSON object with a 'segments' list.")

    # Reject any unexpected top-level keys matching extra='forbid' on the batch container.
    extra_keys = set(parsed.keys()) - {"segments"}
    if extra_keys:
        raise ValueError(f"Batch response contains unexpected top-level keys: {sorted(extra_keys)}")

    raw_items: list[Any] = parsed["segments"]
    seen_counts: dict[int, int] = {}
    items_by_id: dict[int, Any] = {}
    batch_errors: list[str] = []

    for item in raw_items:
        if not isinstance(item, dict):
            batch_errors.append("Batch returned a non-object segment entry.")
            continue
        raw_sid = item.get("segment_id")
        if isinstance(raw_sid, bool) or not isinstance(raw_sid, int):
            batch_errors.append(f"Invalid or missing segment_id in batch entry: {raw_sid!r}")
            continue
        if raw_sid not in expected_records:
            batch_errors.append(f"Unexpected segment_id {raw_sid} not present in input batch.")
            continue
        seen_counts[raw_sid] = seen_counts.get(raw_sid, 0) + 1
        items_by_id[raw_sid] = item

    valid_by_id: dict[int, LlmSegmentCorrectionResponse] = {}
    invalid_reasons: dict[int, str] = {}

    for seg_id, (_ctx, _sents, _warns, expected_raw, has_incomplete) in expected_records.items():
        count = seen_counts.get(seg_id, 0)
        if count == 0:
            invalid_reasons[seg_id] = f"Segment {seg_id} was omitted from batch response."
            continue
        if count > 1:
            invalid_reasons[seg_id] = f"Duplicate segment_id {seg_id} returned in batch response."
            continue
        try:
            valid_by_id[seg_id] = _validate_parsed_segment(
                items_by_id[seg_id],
                expected_segment_id=seg_id,
                expected_raw_text=expected_raw,
                has_incomplete_speech=has_incomplete,
            )
        except (ValidationError, ValueError) as exc:
            invalid_reasons[seg_id] = str(exc)

    return valid_by_id, invalid_reasons, batch_errors


def run_transcript_correction(
    context_input: dict[str, Any],
    *,
    model_name: str,
    llm_caller: SegmentLlmCaller,
    checkpoint_path: Path | None = None,
    batch_size: int = DEFAULT_TRANSCRIPT_BATCH_SIZE,
) -> CorrectedTranscriptOutput:
    """Correct segments in batches of 6-8 using surrounding context, isolating failed segments."""
    if batch_size <= 0:
        raise ValueError("batch_size must be greater than 0.")

    metadata = context_input.get("metadata")
    segment_contexts = context_input.get("segment_contexts")
    sentences = context_input.get("sentences")
    warnings_list = context_input.get("correction_warnings", [])
    general_vocab = context_input.get("general_cooking_vocabulary", {})
    recipe_title_terms = context_input.get("recipe_title_terms", {})
    asr_model_name = (
        str(metadata.get("asr_model"))
        if isinstance(metadata, dict) and metadata.get("asr_model")
        else None
    )

    if not isinstance(metadata, dict) or not isinstance(segment_contexts, list) or not isinstance(sentences, list):
        raise ValueError("Input context JSON is missing required metadata, segment_contexts, or sentences.")

    cached_by_id: dict[int, SegmentCorrectionOutput] = {}
    if checkpoint_path is not None and checkpoint_path.exists():
        raw_ckpt = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        for raw_seg in raw_ckpt.get("segments", []):
            seg_obj = SegmentCorrectionOutput.model_validate(raw_seg)
            cached_by_id[seg_obj.segment_id] = seg_obj

    output_by_id: dict[int, SegmentCorrectionOutput] = {}
    pending_records: list[
        tuple[int, dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], str, bool]
    ] = []

    for seg_ctx in segment_contexts:
        seg_id = int(seg_ctx["segment_id"])
        expected_raw = str(seg_ctx["raw_text"])

        if seg_id in cached_by_id and cached_by_id[seg_id].original_raw_text == expected_raw:
            output_by_id[seg_id] = cached_by_id[seg_id]
            continue

        seg_sentences = [s for s in sentences if s.get("source_segment_id") == seg_id]
        seg_warnings = [w for w in warnings_list if w.get("segment_id") == seg_id]
        has_incomplete = _segment_has_incomplete_speech(seg_sentences, seg_warnings)
        pending_records.append(
            (seg_id, seg_ctx, seg_sentences, seg_warnings, expected_raw, has_incomplete)
        )

    def _finalize_segment_output(
        seg_ctx: dict[str, Any],
        validated: LlmSegmentCorrectionResponse,
        has_incomplete: bool,
    ) -> SegmentCorrectionOutput:
        seg_id = int(seg_ctx["segment_id"])
        expected_raw = str(seg_ctx["raw_text"])
        (
            final_text,
            final_corrections,
            final_uncertain,
            final_qty,
            final_review,
            review_reasons,
        ) = enforce_conservative_segment_rules(
            segment_id=seg_id,
            original_raw_text=expected_raw,
            corrected_text=validated.corrected_text,
            corrections=validated.corrections,
            uncertain_terms=validated.uncertain_terms,
            quantity_changes=validated.quantity_changes,
            needs_manual_review=validated.needs_manual_review,
            has_incomplete_speech=has_incomplete,
        )
        return SegmentCorrectionOutput(
            segment_id=seg_id,
            start=seg_ctx.get("start"),
            end=seg_ctx.get("end"),
            avg_logprob=seg_ctx.get("avg_logprob"),
            source_whisperx_segment_id=seg_ctx.get("source_whisperx_segment_id", seg_id),
            asr_model=asr_model_name,
            original_raw_text=expected_raw,
            corrected_text=final_text,
            corrections=final_corrections,
            uncertain_terms=final_uncertain,
            quantity_changes=final_qty,
            needs_manual_review=final_review,
            manual_review_reasons=review_reasons,
        )

    for start_idx in range(0, len(pending_records), batch_size):
        chunk = pending_records[start_idx : start_idx + batch_size]

        if len(chunk) == 1:
            seg_id, seg_ctx, seg_sentences, seg_warnings, expected_raw, has_incomplete = chunk[0]
            validated = correct_single_segment_with_retries(
                system_instruction=SYSTEM_INSTRUCTION,
                prompt_builder=lambda feedback, sc=seg_ctx, ss=seg_sentences, sw=seg_warnings: build_segment_prompt(
                    metadata=metadata,
                    segment_context=sc,
                    candidate_sentences=ss,
                    general_cooking_vocabulary=general_vocab,
                    recipe_title_terms=recipe_title_terms,
                    segment_warnings=sw,
                    retry_feedback=feedback,
                ),
                expected_segment_id=seg_id,
                expected_raw_text=expected_raw,
                has_incomplete_speech=has_incomplete,
                llm_caller=llm_caller,
                max_retries=MAX_MALFORMED_RETRIES,
            )
            seg_out = _finalize_segment_output(seg_ctx, validated, has_incomplete)
            output_by_id[seg_id] = seg_out
            print(f"  -> Corrected segment {seg_id} ({seg_out.start}s -> {seg_out.end}s)", flush=True)
        else:
            expected_map = {
                rec[0]: (rec[1], rec[2], rec[3], rec[4], rec[5]) for rec in chunk
            }
            validated_by_id: dict[int, LlmSegmentCorrectionResponse] = {}
            invalid_reasons: dict[int, str] = {}
            batch_items = [
                {
                    "segment_context": rec[1],
                    "candidate_sentences": rec[2],
                    "segment_warnings": rec[3],
                }
                for rec in chunk
            ]

            batch_feedback: str | None = None
            for batch_attempt in range(2):
                batch_prompt = build_batch_transcript_prompt(
                    metadata=metadata,
                    batch_items=batch_items,
                    general_cooking_vocabulary=general_vocab,
                    recipe_title_terms=recipe_title_terms,
                    retry_feedback=batch_feedback,
                )
                raw_batch_reply = llm_caller(SYSTEM_INSTRUCTION, batch_prompt)
                try:
                    parsed_valid, parsed_invalid, structural_errors = _parse_batch_correction_reply(
                        raw_batch_reply,
                        expected_records=expected_map,
                    )
                    validated_by_id.update(parsed_valid)
                    invalid_reasons = {
                        sid: msg
                        for sid, msg in parsed_invalid.items()
                        if sid not in validated_by_id
                    }
                    # Keep any valid segments already obtained; isolate remaining failures per segment.
                    if parsed_valid or batch_attempt >= 1:
                        break
                    summary_errs = [*structural_errors, *parsed_invalid.values()]
                    batch_feedback = "; ".join(summary_errs[:5]) or "Batch produced zero valid segments."
                except (json.JSONDecodeError, ValueError) as exc:
                    if batch_attempt >= 1:
                        invalid_reasons = {
                            sid: str(exc) for sid in expected_map if sid not in validated_by_id
                        }
                        break
                    batch_feedback = str(exc)

            # Retry ONLY missing/duplicate/invalid individual segments instead of re-sending valid ones.
            for rec in chunk:
                seg_id, seg_ctx, seg_sentences, seg_warnings, expected_raw, has_incomplete = rec
                if seg_id in validated_by_id:
                    continue
                prior_err = invalid_reasons.get(seg_id)
                validated_seg = correct_single_segment_with_retries(
                    system_instruction=SYSTEM_INSTRUCTION,
                    prompt_builder=lambda feedback, sc=seg_ctx, ss=seg_sentences, sw=seg_warnings, pe=prior_err: build_segment_prompt(
                        metadata=metadata,
                        segment_context=sc,
                        candidate_sentences=ss,
                        general_cooking_vocabulary=general_vocab,
                        recipe_title_terms=recipe_title_terms,
                        segment_warnings=sw,
                        retry_feedback=feedback or pe,
                    ),
                    expected_segment_id=seg_id,
                    expected_raw_text=expected_raw,
                    has_incomplete_speech=has_incomplete,
                    llm_caller=llm_caller,
                    max_retries=MAX_MALFORMED_RETRIES,
                )
                validated_by_id[seg_id] = validated_seg

            for rec in chunk:
                seg_id, seg_ctx, _ss, _sw, _raw, has_incomplete = rec
                seg_out = _finalize_segment_output(
                    seg_ctx,
                    validated_by_id[seg_id],
                    has_incomplete,
                )
                output_by_id[seg_id] = seg_out
                print(
                    f"  -> Corrected segment {seg_id} ({seg_out.start}s -> {seg_out.end}s)",
                    flush=True,
                )

        if checkpoint_path is not None:
            ordered_partial = [
                output_by_id[int(ctx["segment_id"])]
                for ctx in segment_contexts
                if int(ctx["segment_id"]) in output_by_id
            ]
            checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            partial_doc = _build_output_document(
                job_id=str(metadata.get("job_id", "")),
                recipe_title=str(metadata.get("recipe_title", "")),
                model_used=model_name,
                segments=ordered_partial,
            )
            checkpoint_path.write_text(partial_doc.model_dump_json(indent=2), encoding="utf-8")

    corrected_segments = [
        output_by_id[int(ctx["segment_id"])]
        for ctx in segment_contexts
        if int(ctx["segment_id"]) in output_by_id
    ]
    if len(corrected_segments) != len(segment_contexts):
        raise RuntimeError("Segment count mismatch after correction; segments must not be dropped.")

    return _build_output_document(
        job_id=str(metadata.get("job_id", "")),
        recipe_title=str(metadata.get("recipe_title", "")),
        model_used=model_name,
        segments=corrected_segments,
    )


def extend_corrected_transcript(
    *,
    existing_corrected_data: dict[str, Any],
    remaining_context_input: dict[str, Any],
    model_name: str,
    llm_caller: SegmentLlmCaller,
    existing_context_input: dict[str, Any] | None = None,
    checkpoint_path: Path | None = None,
) -> CorrectedTranscriptOutput:
    """Reuse already-corrected 0-90s segments verbatim and append corrected remaining segments."""
    existing_doc = CorrectedTranscriptOutput.model_validate(existing_corrected_data)

    existing_ctx_by_id: dict[int, dict[str, Any]] = {}
    existing_asr_model: str | None = None
    if existing_context_input is not None:
        meta = existing_context_input.get("metadata") or {}
        if isinstance(meta, dict) and meta.get("asr_model"):
            existing_asr_model = str(meta["asr_model"])
        for ctx in existing_context_input.get("segment_contexts", []):
            existing_ctx_by_id[int(ctx["segment_id"])] = ctx

    reused_segments: list[SegmentCorrectionOutput] = []
    seen_ids: set[int] = set()
    for seg in existing_doc.segments:
        ctx = existing_ctx_by_id.get(seg.segment_id, {})
        updated = seg.model_copy(
            update={
                "avg_logprob": seg.avg_logprob if seg.avg_logprob is not None else ctx.get("avg_logprob"),
                "source_whisperx_segment_id": (
                    seg.source_whisperx_segment_id if seg.source_whisperx_segment_id is not None else seg.segment_id
                ),
                "asr_model": seg.asr_model or existing_asr_model,
            }
        )
        reused_segments.append(updated)
        seen_ids.add(updated.segment_id)

    remaining_doc = run_transcript_correction(
        remaining_context_input,
        model_name=model_name,
        llm_caller=llm_caller,
        checkpoint_path=checkpoint_path,
    )

    if remaining_doc.job_id and existing_doc.job_id and remaining_doc.job_id != existing_doc.job_id:
        raise ValueError(
            f"Job ID mismatch when extending transcript: '{existing_doc.job_id}' != '{remaining_doc.job_id}'."
        )

    combined_segments: list[SegmentCorrectionOutput] = list(reused_segments)
    for seg in remaining_doc.segments:
        if seg.segment_id in seen_ids:
            raise ValueError(f"Duplicate segment_id '{seg.segment_id}' during transcript merge.")
        seen_ids.add(seg.segment_id)
        combined_segments.append(seg)

    combined_segments.sort(key=lambda s: s.segment_id)
    return _build_output_document(
        job_id=existing_doc.job_id,
        recipe_title=existing_doc.recipe_title,
        model_used=model_name,
        segments=combined_segments,
    )


def reevaluate_corrected_transcript(
    context_input: dict[str, Any],
    existing_output: dict[str, Any],
) -> CorrectedTranscriptOutput:
    """Re-evaluate an existing v1 correction JSON under strict v2 rules without calling Gemini."""
    metadata = context_input.get("metadata", {})
    segment_contexts = context_input.get("segment_contexts", [])
    sentences = context_input.get("sentences", [])
    warnings_list = context_input.get("correction_warnings", [])
    existing_segments = existing_output.get("segments", [])

    if len(existing_segments) != len(segment_contexts):
        raise ValueError("Existing output segment count does not match context_input segment_contexts.")

    existing_by_id = {int(s["segment_id"]): s for s in existing_segments}
    revised_segments: list[SegmentCorrectionOutput] = []

    for seg_ctx in segment_contexts:
        seg_id = int(seg_ctx["segment_id"])
        if seg_id not in existing_by_id:
            raise ValueError(f"Segment {seg_id} missing from existing correction output.")

        seg_data = existing_by_id[seg_id]
        expected_raw = str(seg_ctx["raw_text"])
        if str(seg_data.get("original_raw_text", "")) != expected_raw:
            raise ValueError(f"Segment {seg_id} original_raw_text does not match context_input.")

        seg_sentences = [s for s in sentences if s.get("source_segment_id") == seg_id]
        seg_warnings = [w for w in warnings_list if w.get("segment_id") == seg_id]
        has_incomplete = _segment_has_incomplete_speech(seg_sentences, seg_warnings)

        corrections = [CorrectionItem.model_validate(c) for c in seg_data.get("corrections", [])]
        uncertain_terms: list[UncertainTermItem] = []
        for raw_u in seg_data.get("uncertain_terms", []):
            normalized_u = dict(raw_u)
            normalized_u.setdefault("evidence_type", "uncertain")
            normalized_u.setdefault("confidence", "low")
            uncertain_terms.append(UncertainTermItem.model_validate(normalized_u))

        qty_flags: list[QuantityUncertaintyFlag] = []
        for raw_q in seg_data.get("quantity_changes", []):
            normalized_q = dict(raw_q)
            normalized_q.setdefault("evidence_type", "uncertain")
            normalized_q.setdefault("confidence", "low")
            qty_flags.append(QuantityUncertaintyFlag.model_validate(normalized_q))

        (
            final_text,
            final_corrections,
            final_uncertain,
            final_qty,
            final_review,
            review_reasons,
        ) = enforce_conservative_segment_rules(
            segment_id=seg_id,
            original_raw_text=expected_raw,
            corrected_text=str(seg_data["corrected_text"]),
            corrections=corrections,
            uncertain_terms=uncertain_terms,
            quantity_changes=qty_flags,
            needs_manual_review=bool(seg_data.get("needs_manual_review", False)),
            has_incomplete_speech=has_incomplete,
        )

        revised_segments.append(
            SegmentCorrectionOutput(
                segment_id=seg_id,
                start=seg_ctx.get("start"),
                end=seg_ctx.get("end"),
                original_raw_text=expected_raw,
                corrected_text=final_text,
                corrections=final_corrections,
                uncertain_terms=final_uncertain,
                quantity_changes=final_qty,
                needs_manual_review=final_review,
                manual_review_reasons=review_reasons,
            )
        )

    return _build_output_document(
        job_id=str(existing_output.get("job_id") or metadata.get("job_id", "")),
        recipe_title=str(existing_output.get("recipe_title") or metadata.get("recipe_title", "")),
        model_used=str(existing_output.get("model_used", DEFAULT_GEMINI_MODEL)),
        segments=revised_segments,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Gemini context-aware transcript correction or conservative v2 re-evaluation."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT_PATH,
        help=f"Input context JSON (default: {DEFAULT_INPUT_PATH}).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output corrected JSON path.",
    )
    parser.add_argument(
        "--reevaluate-from",
        type=Path,
        default=None,
        help="Re-evaluate an existing v1 correction JSON without calling the Gemini API.",
    )
    parser.add_argument(
        "--extend-from",
        type=Path,
        default=None,
        help="Existing 0-90s corrected transcript JSON (reused verbatim without re-calling Gemini).",
    )
    parser.add_argument(
        "--full-whisperx",
        type=Path,
        default=None,
        help="Full-duration WhisperX JSON used with --extend-from to build remaining context.",
    )
    parser.add_argument(
        "--min-whisperx-segment",
        type=int,
        default=3,
        help="First WhisperX segment index from --full-whisperx to correct (default: 3).",
    )
    parser.add_argument(
        "--existing-context",
        type=Path,
        default=DEFAULT_INPUT_PATH,
        help="Existing 0-90s context JSON used to carry over avg_logprob onto reused segments.",
    )
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=None,
        help="Optional incremental checkpoint JSON path for segment-by-segment resume.",
    )
    args = parser.parse_args(argv)

    if args.extend_from is not None:
        if not args.extend_from.exists():
            print(f"ERROR: Existing corrected JSON not found at {args.extend_from}", file=sys.stderr)
            return 1
        if args.full_whisperx is None or not args.full_whisperx.exists():
            print("ERROR: --full-whisperx path must exist when using --extend-from.", file=sys.stderr)
            return 1

        try:
            api_key, model_name = load_gemini_config()
        except RuntimeError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

        from prepare_transcript_correction import build_remaining_context_payload

        existing_corrected = json.loads(args.extend_from.read_text(encoding="utf-8"))
        existing_ctx_data = (
            json.loads(args.existing_context.read_text(encoding="utf-8"))
            if args.existing_context and args.existing_context.exists()
            else None
        )
        prev_context_override = None
        if len(existing_corrected.get("segments", [])) >= 3:
            prev_context_override = existing_corrected["segments"][2].get("original_raw_text")

        whisperx_data = json.loads(args.full_whisperx.read_text(encoding="utf-8"))
        remaining_context = build_remaining_context_payload(
            whisperx_data,
            min_segment_index=args.min_whisperx_segment,
            segment_id_offset=1,
            previous_context_override=prev_context_override,
            source_path=str(args.full_whisperx),
        )
        output_path = args.output or (SCRIPTS_DIR / "output" / "paneer_lababdar_corrected_transcript_full_v1.json")

        def gemini_caller(system_instruction: str, user_prompt: str) -> str:
            return call_gemini_generate_content(
                api_key=api_key,
                model_name=model_name,
                system_instruction=system_instruction,
                user_prompt=user_prompt,
            )

        print(
            f"[1/2] Reusing {len(existing_corrected.get('segments', []))} segments from {args.extend_from}; "
            f"correcting {len(remaining_context['segment_contexts'])} remaining segments via '{model_name}'..."
        )
        result = extend_corrected_transcript(
            existing_corrected_data=existing_corrected,
            remaining_context_input=remaining_context,
            model_name=model_name,
            llm_caller=gemini_caller,
            existing_context_input=existing_ctx_data,
            checkpoint_path=args.checkpoint,
        )
    elif args.reevaluate_from is not None:
        if not args.input.exists():
            print(f"ERROR: Input file not found at {args.input}", file=sys.stderr)
            return 1
        context_input = json.loads(args.input.read_text(encoding="utf-8"))
        if not args.reevaluate_from.exists():
            print(
                f"ERROR: Existing correction JSON not found at {args.reevaluate_from}",
                file=sys.stderr,
            )
            return 1
        existing_output = json.loads(args.reevaluate_from.read_text(encoding="utf-8"))
        output_path = args.output or DEFAULT_V2_OUTPUT_PATH
        print(f"[1/2] Re-evaluating {args.reevaluate_from} under conservative v2 rules (offline)...")
        result = reevaluate_corrected_transcript(context_input, existing_output)
    else:
        if not args.input.exists():
            print(f"ERROR: Input file not found at {args.input}", file=sys.stderr)
            return 1
        context_input = json.loads(args.input.read_text(encoding="utf-8"))
        try:
            api_key, model_name = load_gemini_config()
        except RuntimeError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

        output_path = args.output or DEFAULT_OUTPUT_PATH

        def gemini_caller(system_instruction: str, user_prompt: str) -> str:
            return call_gemini_generate_content(
                api_key=api_key,
                model_name=model_name,
                system_instruction=system_instruction,
                user_prompt=user_prompt,
            )

        print(f"[1/2] Running segment-by-segment correction using Gemini model '{model_name}'...")
        result = run_transcript_correction(
            context_input,
            model_name=model_name,
            llm_caller=gemini_caller,
            checkpoint_path=args.checkpoint,
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        result.model_dump_json(indent=2),
        encoding="utf-8",
    )

    print(f"[2/2] Saved corrected transcript to: {output_path}")
    for seg in result.segments:
        print(
            f"Segment {seg.segment_id} [{seg.start}s -> {seg.end}s] | "
            f"manual_review={seg.needs_manual_review} reasons={seg.manual_review_reasons}"
        )
        print(f"  Original : {seg.original_raw_text}")
        print(f"  Corrected: {seg.corrected_text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
