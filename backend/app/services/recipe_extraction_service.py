import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from dotenv import dotenv_values
from pydantic import ValidationError

from app.core.config import BACKEND_DIR, Settings, settings
from app.schemas.recipe import (
    RecipeDraft,
    UncertainInformationItem,
    VisualCheckpoint,
)

MAX_MALFORMED_RETRIES = 2
DEFAULT_ENV_PATH = BACKEND_DIR / ".env"
DEFAULT_PARTIAL_TRANSCRIPT_NOTE = (
    "Only approximately the first 90 seconds of the 366.8-second video transcript are available; "
    "the remaining video transcript, finishing steps, cooking durations, and serving yield are missing."
)

# Forbidden speculative inferences when not explicitly spoken in the transcript.
_FORBIDDEN_SPECULATIVE_TERMS = (
    "melon seed",
    "watermelon seed",
    "magaz",
    "मगज",
    "onion",
    "pyaz",
    "प्याज",
    "garlic",
    "lehsun",
    "लहसुन",
    "butter",
    "मक्खन",
    "cream",
    "क्रीम",
    "malai",
    "मलाई",
    "kasuri methi",
    "कसूरी मेथी",
    "turmeric",
    "हल्दी",
    "coriander",
    "धनिया",
    "salt",
    "नमक",
    "sugar",
    "चीनी",
)

# Bilingual evidence aliases used when validating Hindi/Hinglish transcripts.
_MELON_SEED_ALIASES = ("melon seed", "watermelon seed", "खरब", "तरब", "तर्ब", "मगज")
_CREAM_MALAI_ALIASES = ("cream", "क्रीम", "क्रीब", "मलाई", "malai")
_BUTTER_ALIASES = ("butter", "बटर", "मक्खन")
_KASURI_ALIASES = ("kasuri methi", "कसूरी", "मेठी", "मेथी")
_TURMERIC_ALIASES = ("turmeric", "हल्दी")
_CORIANDER_ALIASES = ("coriander", "धनिया", "दन्या")
_SALT_ALIASES = ("salt", "नमक", "नमग")
_SUGAR_ALIASES = ("sugar", "चीनी", "शुगर", "सुगर")
_ONION_ALIASES = ("onion", "pyaz", "प्याज")
_GARLIC_ALIASES = ("garlic", "lehsun", "लहसुन")

_BILINGUAL_EVIDENCE_ALIASES: dict[str, tuple[str, ...]] = {
    "melon seed": _MELON_SEED_ALIASES,
    "watermelon seed": ("watermelon seed", "तरब", "तर्ब"),
    "magaz": _MELON_SEED_ALIASES,
    "मगज": _MELON_SEED_ALIASES,
    "onion": _ONION_ALIASES,
    "pyaz": _ONION_ALIASES,
    "प्याज": _ONION_ALIASES,
    "garlic": _GARLIC_ALIASES,
    "lehsun": _GARLIC_ALIASES,
    "लहसुन": _GARLIC_ALIASES,
    "butter": _BUTTER_ALIASES,
    "मक्खन": _BUTTER_ALIASES,
    "cream": _CREAM_MALAI_ALIASES,
    "क्रीम": _CREAM_MALAI_ALIASES,
    "malai": _CREAM_MALAI_ALIASES,
    "मलाई": _CREAM_MALAI_ALIASES,
    "kasuri methi": _KASURI_ALIASES,
    "कसूरी मेथी": _KASURI_ALIASES,
    "turmeric": _TURMERIC_ALIASES,
    "हल्दी": _TURMERIC_ALIASES,
    "coriander": _CORIANDER_ALIASES,
    "धनिया": _CORIANDER_ALIASES,
    "salt": _SALT_ALIASES,
    "नमक": _SALT_ALIASES,
    "sugar": _SUGAR_ALIASES,
    "चीनी": _SUGAR_ALIASES,
}

_TRANSIENT_HTTP_STATUS_CODES = {429, 500, 502, 503, 504}
_TRANSIENT_RETRY_DELAYS = (5.0, 10.0, 20.0)

RECIPE_EXTRACTION_SYSTEM_INSTRUCTION = """You are a strict, evidence-first Indian culinary recipe extraction assistant.
Convert the provided corrected transcript JSON into a conservative structured recipe draft JSON.

CRITICAL EXTRACTION RULES:
1. Extract ONLY information explicitly supported by the provided transcript segments.
2. NEVER add ingredients simply because they are common in the named dish (e.g., do not add onion, garlic, butter, cream, kasuri methi, turmeric, salt, sugar, or melon seeds unless spoken in the provided segments).
3. NEVER invent quantities, units, cooking durations, temperatures, or serving sizes. Keep `servings`, `preparation_time_minutes`, and `cooking_time_minutes` as `null` when not stated in the transcript.
4. If a quantity is flagged as uncertain (such as 'दस्त' for cashews), preserve it as uncertain (`quantity: null`, `needs_verification: true`) and record it in `uncertain_information` rather than choosing a numeric value.
5. NEVER turn an ambiguous or truncated term such as 'बेच' into a confirmed ingredient (do NOT list seeds/beej/melon seeds/magaz in `ingredients`); record 'बेच' in `uncertain_information` instead.
6. NEVER use `recipe_title` alone as proof that paneer or other ingredients were added if only mentioned in the dish title or recipe_title_context. If paneer appears only as the dish name ('पनीर लवाबदार'), do NOT add paneer as a confirmed ingredient unless actually used/added in a cooking step (or mention it in `missing_information`).
7. NEVER invent missing preparation or finishing steps.
8. NEVER invent word-level timestamps; for instructions, use only the parent segment's `start` and `end` timestamps (or `null`).
9. Every ingredient and instruction MUST cite accurate `source_segment_ids` from the input segments. If the same ingredient is used across different stages or components with distinct quantities (e.g., 'to taste' in filling and '1 small spoon' in dough, or reserved portions), emit separate `ingredients` entries preserving each stage's `quantity`, `unit`, and `preparation` context rather than collapsing them.
10. Create `visual_checkpoints` ONLY for visible cooking actions/states explicitly described in the transcript (e.g., heating oil in pan, adding whole spices, adding chopped tomatoes/ginger/green chilli), set `needs_visual_verification: true` for ALL of them, and use only parent segment timestamps or `null`.
11. Because this transcript covers only the partial opening clip, set `completeness_status: "partial"`, `verification_status: "unverified"`, and clearly explain in `missing_information` that the remaining video transcript is unavailable.

Return ONLY valid JSON matching the exact schema, with no markdown fences."""


def load_gemini_credentials(app_settings: Settings | None = None) -> tuple[str, str]:
    """Resolve Gemini API key and model name from Settings, environment, or backend/.env."""
    resolved_settings = app_settings or settings
    file_values = dotenv_values(DEFAULT_ENV_PATH) if DEFAULT_ENV_PATH.exists() else {}

    api_key = (
        resolved_settings.gemini_api_key
        or os.environ.get("GEMINI_API_KEY")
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
        or resolved_settings.gemini_model
        or "gemini-3-flash-preview"
    ).strip()

    return api_key, model_name


LlmCaller = Callable[[str, str], str]


def call_gemini_recipe_api(
    *,
    api_key: str,
    model_name: str,
    system_instruction: str,
    user_prompt: str,
    timeout_seconds: float = 180.0,
) -> str:
    """Invoke Gemini REST generateContent in JSON mode using x-goog-api-key header auth."""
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

    with httpx.Client(timeout=timeout_seconds) as client:
        for attempt in range(len(_TRANSIENT_RETRY_DELAYS) + 1):
            response = client.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key,
                },
                json=body,
            )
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


def build_recipe_extraction_prompt(
    transcript_data: dict[str, Any],
    *,
    retry_feedback: str | None = None,
    full_duration_mode: bool = False,
) -> str:
    """Build the extraction prompt containing transcript segments and exact target schema."""
    schema_template = {
        "recipe_title": transcript_data.get("recipe_title", ""),
        "description": "Short factual summary of what is covered in the available transcript.",
        "servings": None,
        "preparation_time_minutes": None,
        "cooking_time_minutes": None,
        "ingredients": [
            {
                "name": "string",
                "quantity": "number | string | null",
                "unit": "string | null",
                "preparation": "string | null",
                "confidence": "high | medium | low",
                "source_segment_ids": [1],
                "needs_verification": False,
            }
        ],
        "instructions": [
            {
                "step_number": 1,
                "instruction": "string",
                "start_timestamp": 33.19,
                "end_timestamp": 56.343,
                "ingredients_used": ["string"],
                "confidence": "high | medium | low",
                "source_segment_ids": [1],
                "needs_verification": False,
            }
        ],
        "visual_checkpoints": [
            {
                "description": "string describing a visible cooking action or state mentioned in speech",
                "timestamp": 33.19,
                "needs_visual_verification": True,
            }
        ],
        "missing_information": ["string"],
        "uncertain_information": [
            {
                "field": "string",
                "raw_evidence": "string",
                "possible_interpretations": ["string"],
                "reason": "string",
            }
        ],
        "completeness_status": "partial | complete" if full_duration_mode else "partial",
        "verification_status": "unverified",
    }

    scope_guidance = (
        "This transcript covers the full-duration audio (still unverified against video frames); "
        "set `verification_status: \"unverified\"`, do NOT claim only the first 90 seconds were transcribed, "
        "and record any ASR gaps/uncertainties in `missing_information` / `uncertain_information`.\n"
        if full_duration_mode
        else ""
    )
    prompt = (
        "Extract a conservative, traceable structured recipe draft from the following corrected transcript JSON.\n"
        f"{scope_guidance}"
        f"TARGET JSON SCHEMA:\n{json.dumps(schema_template, indent=2, ensure_ascii=False)}\n\n"
        f"CORRECTED TRANSCRIPT INPUT:\n{json.dumps(transcript_data, indent=2, ensure_ascii=False)}"
    )
    if retry_feedback:
        prompt += (
            f"\n\nPREVIOUS RESPONSE WAS REJECTED FOR VALIDATION ERROR:\n{retry_feedback}\n"
            "Fix every issue strictly."
        )
    return prompt


def _collect_transcript_evidence_text(transcript_data: dict[str, Any]) -> str:
    segments = transcript_data.get("segments", [])
    chunks: list[str] = []
    for seg in segments:
        if isinstance(seg, dict):
            chunks.append(str(seg.get("original_raw_text", "")))
            chunks.append(str(seg.get("corrected_text", "")))
    return " ".join(chunks).lower()


def validate_and_enforce_recipe_safeguards(
    raw_response_text: str,
    transcript_data: dict[str, Any],
    *,
    full_duration_mode: bool = False,
) -> RecipeDraft:
    """Validate JSON against RecipeDraft schema and enforce conservative grounding safeguards."""
    cleaned_json = _strip_optional_markdown_fences(raw_response_text)
    parsed = json.loads(cleaned_json)
    draft = RecipeDraft.model_validate(parsed)

    segments = transcript_data.get("segments", [])
    segment_by_id: dict[int, dict[str, Any]] = {
        int(seg["segment_id"]): seg for seg in segments if isinstance(seg, dict)
    }
    if not segment_by_id:
        raise ValueError("Input transcript contains no source segments.")

    valid_seg_ids = set(segment_by_id.keys())
    evidence_corpus = _collect_transcript_evidence_text(transcript_data)

    # 1. Verify ingredient traceability and block speculative/ungrounded ingredients.
    uncertain_raw_terms = {
        str(item.get("raw_term", "")).strip().lower()
        for seg in segments
        for item in seg.get("uncertain_terms", [])
        if isinstance(item, dict) and item.get("raw_term")
    }
    quantity_flag_terms = {
        str(item.get("original_quantity", "")).strip().lower()
        for seg in segments
        for item in seg.get("quantity_changes", [])
        if isinstance(item, dict) and item.get("original_quantity")
    }
    manual_review_seg_ids = {
        int(seg["segment_id"])
        for seg in segments
        if isinstance(seg, dict) and seg.get("needs_manual_review")
    }

    for ing in draft.ingredients:
        invalid_ids = [sid for sid in ing.source_segment_ids if sid not in valid_seg_ids]
        if invalid_ids:
            raise ValueError(f"Ingredient '{ing.name}' references unknown segment IDs: {invalid_ids}")

        ing_lower = ing.name.lower()

        # Block common recipe-popularity hallucinations not actually spoken in the segments.
        for forbidden in _FORBIDDEN_SPECULATIVE_TERMS:
            if forbidden in ing_lower:
                aliases = _BILINGUAL_EVIDENCE_ALIASES.get(forbidden, (forbidden,))
                if not any(alias in evidence_corpus for alias in aliases):
                    raise ValueError(
                        f"Ingredient '{ing.name}' appears unsupported by the provided transcript segments."
                    )

        # Ambiguous truncated term 'बेच' must not be confirmed as seeds unless the cited segment(s) explicitly establish it.
        if "बेच" in uncertain_raw_terms and any(
            tok in ing_lower for tok in ("बेच", "बीज", "beej", "melon", "magaz")
        ) or (
            "बेच" in uncertain_raw_terms
            and "seed" in ing_lower
            and any(sid in {s for s, seg in segment_by_id.items() if "बेच" in str(seg.get("original_raw_text", "")) or "बेच" in str(seg.get("corrected_text", ""))} for sid in ing.source_segment_ids)
        ):
            cites_truncated_bech_only = any(
                "बेच" in f"{segment_by_id[sid].get('original_raw_text', '')} {segment_by_id[sid].get('corrected_text', '')}"
                and not any(tok in str(segment_by_id[sid].get("corrected_text", "")) for tok in ("खरब", "तरब", "तर्ब", "बीज"))
                for sid in ing.source_segment_ids
            )
            has_explicit_later_seed = full_duration_mode and any(
                not cites_truncated_bech_only
                and any(tok in str(segment_by_id[sid].get("corrected_text", "")) for tok in ("खरब", "तरब", "तर्ब", "बीज"))
                for sid in ing.source_segment_ids
            )
            if not has_explicit_later_seed:
                raise ValueError(
                    f"Ambiguous term 'बेच' must stay in uncertain_information rather than confirmed ingredients ('{ing.name}')."
                )

        # Prevent silent resolution of uncertain quantities (e.g., 'दस्त' -> 10 for cashews).
        if quantity_flag_terms and any(
            tok in ing_lower for tok in ("cashew", "kaju", "काजू", "काज")
        ):
            if ing.quantity is not None and str(ing.quantity).strip().lower() not in {"", "uncertain"}:
                raise ValueError(
                    f"Uncertain quantity for '{ing.name}' must remain null/uncertain, not '{ing.quantity}'."
                )
            if not ing.needs_verification:
                raise ValueError(
                    f"Ingredient '{ing.name}' has an uncertain quantity and must set needs_verification=true."
                )

        # If all source segments require manual review (or confidence is low/medium), ensure verification flag.
        if (ing.confidence == "low" or any(sid in manual_review_seg_ids for sid in ing.source_segment_ids)) and (
            any(tok in ing_lower for tok in ("cashew", "kaju", "काजू", "paneer", "पनीर"))
        ):
            ing.needs_verification = True

    # 2. Verify instruction traceability, ordering, and segment-bound timestamps.
    min_all_start = min(
        float(s["start"]) for s in segment_by_id.values() if isinstance(s.get("start"), (int, float))
    )
    max_all_end = max(
        float(s["end"]) for s in segment_by_id.values() if isinstance(s.get("end"), (int, float))
    )

    for idx, step in enumerate(draft.instructions, start=1):
        if step.step_number != idx:
            raise ValueError(f"Instruction step_number sequence invalid: expected {idx}, got {step.step_number}.")

        invalid_ids = [sid for sid in step.source_segment_ids if sid not in valid_seg_ids]
        if invalid_ids:
            raise ValueError(
                f"Instruction step {step.step_number} references unknown segment IDs: {invalid_ids}"
            )

        step_lower = step.instruction.lower()
        for forbidden in ("melon seed", "watermelon seed", "magaz", "मगज"):
            if forbidden in step_lower:
                aliases = _BILINGUAL_EVIDENCE_ALIASES.get(forbidden, (forbidden,))
                has_later_seed_step = full_duration_mode and any(
                    (sid >= 4 or "बेच" not in uncertain_raw_terms)
                    and any(tok in str(segment_by_id[sid].get("corrected_text", "")) for tok in ("खरब", "तरब", "तर्ब"))
                    for sid in step.source_segment_ids
                )
                if not (any(alias in evidence_corpus for alias in aliases) and (not full_duration_mode or has_later_seed_step)):
                    raise ValueError(
                        f"Instruction step {step.step_number} contains unsupported speculation ('{forbidden}')."
                    )

        referenced_starts = [
            float(segment_by_id[sid]["start"])
            for sid in step.source_segment_ids
            if isinstance(segment_by_id[sid].get("start"), (int, float))
        ]
        referenced_ends = [
            float(segment_by_id[sid]["end"])
            for sid in step.source_segment_ids
            if isinstance(segment_by_id[sid].get("end"), (int, float))
        ]
        if step.start_timestamp is not None and referenced_starts:
            allowed_start = min(referenced_starts)
            allowed_end = max(referenced_ends)
            if step.start_timestamp < allowed_start or step.start_timestamp > allowed_end:
                raise ValueError(
                    f"Instruction step {step.step_number} start_timestamp {step.start_timestamp} falls outside source segments."
                )
        if step.end_timestamp is not None and referenced_ends:
            allowed_start = min(referenced_starts)
            allowed_end = max(referenced_ends)
            if step.end_timestamp < allowed_start or step.end_timestamp > allowed_end:
                raise ValueError(
                    f"Instruction step {step.step_number} end_timestamp {step.end_timestamp} falls outside source segments."
                )

    # 3. Ensure all visual checkpoints require visual verification and avoid fabricated timestamps.
    normalized_checkpoints: list[VisualCheckpoint] = []
    for cp in draft.visual_checkpoints:
        if isinstance(cp.timestamp, (int, float)):
            if cp.timestamp < min_all_start or cp.timestamp > max_all_end:
                raise ValueError(
                    f"Visual checkpoint timestamp {cp.timestamp} falls outside input transcript time range."
                )
        normalized_checkpoints.append(
            VisualCheckpoint(
                description=cp.description,
                timestamp=cp.timestamp,
                needs_visual_verification=True,
            )
        )
    draft.visual_checkpoints = normalized_checkpoints

    # 4. Enforce partial/unverified status and preserve uncertain/missing information.
    draft.verification_status = "unverified"
    if not full_duration_mode:
        draft.completeness_status = "partial"
        has_remaining_note = any(
            "remaining" in note.lower() or "90" in note or "incomplete" in note.lower() or "partial" in note.lower()
            for note in draft.missing_information
        )
        if not has_remaining_note:
            draft.missing_information.append(DEFAULT_PARTIAL_TRANSCRIPT_NOTE)
    else:
        if not draft.source_scope_note:
            draft.source_scope_note = (
                "Full-duration audio-derived recipe draft; unverified against video frames."
            )
        has_gap_note = any(
            "gap" in note.lower() or "cinnamon" in note.lower() or "asr" in note.lower() or "cutoff" in note.lower()
            for note in draft.missing_information
        )
        if not has_gap_note:
            draft.missing_information.append(
                "Audio-derived draft has not been verified against video frames; any ASR gaps or visual-only additions require visual verification."
            )

    # Ensure ambiguous 'बेच' and uncertain quantity 'दस्त' are surfaced in uncertain_information.
    existing_uncertain_evidence = " ".join(
        f"{u.field} {u.raw_evidence}" for u in draft.uncertain_information
    ).lower()

    if "बेच" in uncertain_raw_terms and "बेच" not in existing_uncertain_evidence:
        draft.uncertain_information.append(
            UncertainInformationItem(
                field="ingredient_or_addition_segment_3",
                raw_evidence="और ये दो टेबल स्पून बेच",
                possible_interpretations=["बीज (generic seeds)", "unclear truncated speech"],
                reason="Audio is truncated at ~90s and 'बेच' cannot be confirmed as a specific ingredient.",
            )
        )

    if "दस्त" in quantity_flag_terms and "दस्त" not in existing_uncertain_evidence:
        draft.uncertain_information.append(
            UncertainInformationItem(
                field="cashew_quantity",
                raw_evidence="दस्त काज",
                possible_interpretations=["दस (10)", "uncertain quantity"],
                reason="ASR output 'दस्त' is flagged as an uncertain quantity and cannot be confirmed without audio review.",
            )
        )

    return draft


class RecipeExtractionService:
    """Service converting a corrected transcript JSON into a validated RecipeDraft."""

    def __init__(
        self,
        *,
        app_settings: Settings | None = None,
        llm_caller: LlmCaller | None = None,
    ) -> None:
        self._settings = app_settings or settings
        self._llm_caller = llm_caller

    def _invoke_llm(self, system_instruction: str, user_prompt: str) -> str:
        if self._llm_caller is not None:
            return self._llm_caller(system_instruction, user_prompt)

        api_key, model_name = load_gemini_credentials(self._settings)
        return call_gemini_recipe_api(
            api_key=api_key,
            model_name=model_name,
            system_instruction=system_instruction,
            user_prompt=user_prompt,
        )

    def extract_recipe(
        self,
        transcript_data: dict[str, Any],
        *,
        max_retries: int = MAX_MALFORMED_RETRIES,
        full_duration_mode: bool = False,
    ) -> RecipeDraft:
        """Call Gemini and validate/retry up to max_retries times before returning RecipeDraft."""
        retry_feedback: str | None = None
        last_error: Exception | None = None

        for attempt in range(max_retries + 1):
            prompt = build_recipe_extraction_prompt(
                transcript_data,
                retry_feedback=retry_feedback,
                full_duration_mode=full_duration_mode,
            )
            raw_reply = self._invoke_llm(RECIPE_EXTRACTION_SYSTEM_INSTRUCTION, prompt)
            try:
                return validate_and_enforce_recipe_safeguards(
                    raw_reply,
                    transcript_data,
                    full_duration_mode=full_duration_mode,
                )
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                last_error = exc
                retry_feedback = str(exc)
                if attempt >= max_retries:
                    break

        raise RuntimeError(
            f"Recipe extraction failed validation after {max_retries + 1} attempts: {last_error}"
        )

    def extract_recipe_from_file(
        self,
        input_path: Path,
        output_path: Path,
        *,
        full_duration_mode: bool = False,
    ) -> RecipeDraft:
        """Read corrected transcript JSON, extract RecipeDraft, and persist validated JSON."""
        if not input_path.exists():
            raise FileNotFoundError(f"Input transcript JSON not found: {input_path}")

        transcript_data = json.loads(input_path.read_text(encoding="utf-8"))
        draft = self.extract_recipe(
            transcript_data,
            full_duration_mode=full_duration_mode,
        )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(draft.model_dump_json(indent=2), encoding="utf-8")
        return draft

    def extract_full_recipe_draft(
        self,
        *,
        existing_draft_data: dict[str, Any],
        full_transcript_data: dict[str, Any],
        max_retries: int = MAX_MALFORMED_RETRIES,
    ) -> RecipeDraft:
        """Combine existing 0-90s audio draft with newly corrected remaining audio segments."""
        existing_draft = RecipeDraft.model_validate(existing_draft_data)
        remaining_segments = [
            seg
            for seg in full_transcript_data.get("segments", [])
            if isinstance(seg, dict) and int(seg["segment_id"]) >= 4
        ]
        if not remaining_segments:
            raise ValueError("Full transcript JSON contains no remaining segments (segment_id >= 4).")

        schema_template = {
            "recipe_title": existing_draft.recipe_title,
            "description": "Concise factual summary covering full-duration audio evidence.",
            "servings": None,
            "preparation_time_minutes": None,
            "cooking_time_minutes": None,
            "ingredients": [
                {
                    "name": "string",
                    "quantity": "number | string | null",
                    "unit": "string | null",
                    "preparation": "string | null",
                    "confidence": "high | medium | low",
                    "source_segment_ids": [1],
                    "needs_verification": False,
                    "attestation_type": "spoken_and_added | spoken_optional_or_alternative | spoken_preparation_only",
                }
            ],
            "instructions": [
                {
                    "step_number": 1,
                    "instruction": "string",
                    "start_timestamp": 33.19,
                    "end_timestamp": 56.343,
                    "ingredients_used": ["string"],
                    "confidence": "high | medium | low",
                    "source_segment_ids": [1],
                    "needs_verification": False,
                }
            ],
            "visual_checkpoints": [
                {
                    "description": "Visible cooking action/state described in audio",
                    "timestamp": 33.19,
                    "needs_visual_verification": True,
                }
            ],
            "missing_information": ["string"],
            "uncertain_information": [
                {
                    "field": "string",
                    "raw_evidence": "string",
                    "possible_interpretations": ["string"],
                    "reason": "string",
                }
            ],
            "completeness_status": "partial",
            "verification_status": "unverified",
            "source_scope_note": "Full-duration audio draft combining 0-90s draft with segments 4-14.",
            "spoken_only_not_added": ["Serving suggestions (chapati, paratha, naan, rice) - not ingredients"],
            "visually_displayed_only_notes": [],
        }

        full_system = (
            RECIPE_EXTRACTION_SYSTEM_INSTRUCTION
            + "\nADDITIONAL FULL-DURATION COMBINATION RULES:\n"
            "A. Preserve ALL ingredients and steps 1-6 from `existing_first_90s_draft` verbatim/traceably to segments 1-2.\n"
            "B. Do NOT repeat truncated step 7 ('बेच' at 86.718-89.249s) as confirmed if segment 4 (86.718-111.794s) expands that instruction cleanly; cite source_segment_ids=[4] for the 86.718-111.794s seeds & water step.\n"
            "C. Extract ONLY ingredients, quantities, instructions, and checkpoints actually spoken in `remaining_corrected_segments` (segments 4-14).\n"
            "D. Preserve distinction between spoken-and-added ingredients (`attestation_type='spoken_and_added'`), "
            "spoken options/alternatives (`attestation_type='spoken_optional_or_alternative'`, e.g., watermelon seeds alternative, cream alternative for malai, optional sugar), "
            "and non-ingredient spoken serving suggestions (`spoken_only_not_added`, e.g. chapati/paratha/naan/rice). Never list serving accompaniments or unspoken visual items (like cinnamon) in `ingredients`.\n"
            "E. Never invent timestamps outside the referenced `source_segment_ids`' start/end bounds."
        )

        retry_feedback: str | None = None
        last_error: Exception | None = None
        for attempt in range(max_retries + 1):
            prompt = (
                "Combine `existing_first_90s_draft` with `remaining_corrected_segments` into ONE traceable audio-derived RecipeDraft JSON.\n"
                f"TARGET SCHEMA:\n{json.dumps(schema_template, indent=2, ensure_ascii=False)}\n\n"
                f"EXISTING FIRST-90S DRAFT (segments 0-3):\n{existing_draft.model_dump_json(indent=2)}\n\n"
                f"REMAINING CORRECTED SEGMENTS (segments 4-14):\n{json.dumps(remaining_segments, indent=2, ensure_ascii=False)}"
            )
            if retry_feedback:
                prompt += f"\n\nPREVIOUS RESPONSE INVALID:\n{retry_feedback}\nFix strictly."

            raw_reply = self._invoke_llm(full_system, prompt)
            try:
                return validate_and_enforce_recipe_safeguards(
                    raw_reply,
                    full_transcript_data,
                    full_duration_mode=True,
                )
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                last_error = exc
                retry_feedback = str(exc)
                if attempt >= max_retries:
                    break

        raise RuntimeError(
            f"Full-duration recipe extraction failed validation after {max_retries + 1} attempts: {last_error}"
        )

    def extract_full_recipe_from_files(
        self,
        *,
        existing_draft_path: Path,
        full_transcript_path: Path,
        output_path: Path,
    ) -> RecipeDraft:
        """Load 90s draft + full corrected transcript, build full draft, and write JSON."""
        if not existing_draft_path.exists():
            raise FileNotFoundError(f"Existing 90s recipe draft not found: {existing_draft_path}")
        if not full_transcript_path.exists():
            raise FileNotFoundError(f"Full corrected transcript not found: {full_transcript_path}")

        existing_draft_data = json.loads(existing_draft_path.read_text(encoding="utf-8"))
        full_transcript_data = json.loads(full_transcript_path.read_text(encoding="utf-8"))
        draft = self.extract_full_recipe_draft(
            existing_draft_data=existing_draft_data,
            full_transcript_data=full_transcript_data,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(draft.model_dump_json(indent=2), encoding="utf-8")
        return draft
