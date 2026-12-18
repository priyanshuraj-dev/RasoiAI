"""Prepare raw WhisperX segment output for context-aware LLM correction.

Standalone preprocessing step: reads an existing WhisperX JSON file without
rerunning WhisperX, calling any LLM, or modifying AWS/FastAPI state.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT_PATH = SCRIPTS_DIR / "output" / "medium_comparison_medium_90s.json"
DEFAULT_OUTPUT_PATH = SCRIPTS_DIR / "output" / "paneer_lababdar_context_input.json"

# Split after explicit sentence terminators followed by whitespace, avoiding decimal numbers (e.g. 1.5).
_SENTENCE_SPLIT_PATTERN = re.compile(r"(?<=[।॥?!]|(?<!\d)\.(?!\d))\s+")
_TERMINAL_PUNCTUATION = ("।", "॥", ".", "?", "!")
_LONG_UNPUNCTUATED_WORD_THRESHOLD = 28
_SEGMENT_GAP_WARNING_SECONDS = 1.5
_LOW_LOGPROB_THRESHOLD = -0.30

_STANDALONE_GREETINGS = {"नमस्कार", "नमस्ते", "हेलो", "प्रणाम"}

# Lightweight Hindi finite-verb / clause-ending markers for conservative fragment detection.
_FINITE_VERB_MARKERS = (
    "है",
    "हैं",
    "हूँ",
    "हूं",
    "था",
    "थे",
    "थी",
    "थीं",
    "बनाएंगे",
    "बनाएँगे",
    "बनायेंगे",
    "बनाते",
    "बनाएं",
    "डालेंगे",
    "डालें",
    "तालेंगे",
    "देंगे",
    "लेंगे",
    "रखेंगे",
    "करेंगे",
    "खाते",
    "आएगी",
    "जाएगी",
    "होगा",
    "होगी",
    "होंगे",
    "सकते",
    "सकती",
    "चाहिए",
    "लिए",
    "लिया",
    "दिया",
    "किया",
    "कीजिए",
    "दीजिए",
    "लीजिए",
    "काटना",
    "करना",
)

# Observable ASR phonetic/clipped tokens to flag for downstream LLM review without rewriting raw text.
_SUSPECT_ASR_TOKENS: dict[str, str] = {
    "रस्ट्वरंट": "Possible phonetic transliteration of English 'restaurant'.",
    "सब-सब": "Possible clipped/stuttered phrase ('खा सब-सब').",
    "आद्रग": "Possible ASR spelling variation for 'अदरक' (ginger).",
    "आउन": "Possible phonetic transliteration of English 'on' ('गैस ऑन').",
    "ताल": "Possible consonant substitution for 'डाल' (put/add).",
    "आय": "Possible clipped transliteration of English 'oil'.",
    "चमबच": "Possible spelling distortion of 'चम्मच' (spoon).",
    "चीरा": "Possible consonant substitution for 'जीरा' (cumin).",
    "चोटे": "Possible aspiration/spelling variation for 'छोटी/छोटे' (small).",
    "लोग": "Possible nasal/vowel distortion for 'लौंग' (cloves).",
    "कालि": "Possible vowel spelling variation for 'काली' (black).",
    "मेज": "Possible substitution for 'मिर्च' (chilli/pepper).",
    "बून": "Possible aspiration loss for 'भून' (roast/sauté).",
    "हारी": "Possible vowel distortion for 'हरी' (green).",
    "तमाटर": "Possible retroflex variation for 'टमाटर' (tomato).",
    "दस्त": "Possible distortion for 'दस' (ten).",
    "काज": "Possible clipped token for 'काजू' (cashew).",
    "पली": "Possible distortion for 'पनीर' (paneer).",
    "ज़री": "Possible clipped/distorted token for 'ज़रूरी' (important/necessary).",
    "स्पूल": "Possible phonetic transliteration variation for 'स्पून' (spoon).",
    "बेच": "Possible substitution for 'बीज' (seeds).",
}

# Patterns used strictly to detect whether the raw transcript contains evidence for an ingredient.
_TRANSCRIPT_INGREDIENT_EVIDENCE_RULES: list[dict[str, Any]] = [
    {
        "candidate_label": "paneer",
        "patterns": [r"पनीर", r"पली"],
        "note": "Exact or distorted mention in raw transcript.",
    },
    {
        "candidate_label": "ginger (adrak)",
        "patterns": [r"आद्रग", r"अद्रक", r"अदरक"],
        "note": "Exact or ASR-varied mention in raw transcript.",
    },
    {
        "candidate_label": "chilli / pepper (mirch)",
        "patterns": [r"मिर्च", r"कालि मेज", r"हारी मेज", r"मेज"],
        "note": "Exact or ASR-varied mention in raw transcript.",
    },
    {
        "candidate_label": "oil",
        "patterns": [r"\bआय\b", r"ऑयल", r"अयल", r"तेल"],
        "note": "Direct mention ('तेल') or possible clipped English term ('आय').",
    },
    {
        "candidate_label": "cumin (jeera)",
        "patterns": [r"जीरा", r"चीरा"],
        "note": "Exact or possible consonant-substituted mention ('चीरा').",
    },
    {
        "candidate_label": "green cardamom (elaichi)",
        "patterns": [r"इलाइची", r"इलायची"],
        "note": "Mentioned in raw transcript.",
    },
    {
        "candidate_label": "cloves (laung)",
        "patterns": [r"लौंग", r"तीन लोग", r"\bलोग\b"],
        "note": "Exact or possible ASR-distorted mention ('तीन लोग').",
    },
    {
        "candidate_label": "tomato (tamatar)",
        "patterns": [r"तमाटर", r"टमाटर"],
        "note": "Mentioned in raw transcript.",
    },
    {
        "candidate_label": "cashew (kaju)",
        "patterns": [r"काजू", r"काज"],
        "note": "Exact or clipped mention ('काज') in raw transcript.",
    },
    {
        "candidate_label": "seeds (beej)",
        "patterns": [r"बीज", r"भीज", r"बेच"],
        "note": "Exact or possible ASR-substituted mention ('बेच') in raw transcript.",
    },
    {
        "candidate_label": "butter",
        "patterns": [r"बटर"],
        "note": "Mentioned in raw transcript.",
    },
    {
        "candidate_label": "kasuri methi",
        "patterns": [r"कसूरी", r"मेठी", r"मेथी"],
        "note": "Mentioned in raw transcript.",
    },
    {
        "candidate_label": "turmeric (haldi)",
        "patterns": [r"हल्दी"],
        "note": "Mentioned in raw transcript.",
    },
    {
        "candidate_label": "coriander (dhaniya)",
        "patterns": [r"धनिया", r"दन्या"],
        "note": "Mentioned in raw transcript.",
    },
    {
        "candidate_label": "red chilli powder",
        "patterns": [r"कशमीरी", r"कश्मीरी", r"लाल मेच", r"लाल मिर्च"],
        "note": "Mentioned in raw transcript.",
    },
    {
        "candidate_label": "cream / malai",
        "patterns": [r"मलाई", r"क्रीम", r"क्रीब"],
        "note": "Mentioned in raw transcript (including alternative suggestions).",
    },
    {
        "candidate_label": "salt (namak)",
        "patterns": [r"नमक", r"नमग"],
        "note": "Mentioned in raw transcript.",
    },
    {
        "candidate_label": "sugar (cheeni)",
        "patterns": [r"शुगर", r"सुगर", r"चीनी"],
        "note": "Mentioned in raw transcript (stated optional).",
    },
    {
        "candidate_label": "water (paani)",
        "patterns": [r"पानी"],
        "note": "Mentioned in raw transcript.",
    },
]

GENERAL_COOKING_VOCABULARY: dict[str, Any] = {
    "contextual_assistance_only": True,
    "disclaimer": (
        "General Indian cooking reference vocabulary for LLM context only; "
        "presence here does not imply an item was spoken in this audio."
    ),
    "ingredients": [
        "paneer",
        "tomato (tamatar)",
        "onion (pyaz)",
        "ginger (adrak)",
        "garlic (lehsun)",
        "green chilli (hari mirch)",
        "cashew (kaju)",
        "melon seeds (magaz / kharbooze ke beej)",
        "watermelon seeds (tarbooz ke beej)",
        "butter",
        "oil (tel)",
        "ghee",
        "cream",
        "malai",
        "water (paani)",
        "sugar (cheeni)",
        "salt (namak)",
        "fresh coriander (hara dhaniya)",
    ],
    "spices": [
        "cumin (jeera)",
        "green cardamom (chhoti elaichi)",
        "cloves (laung)",
        "black peppercorn (kali mirch)",
        "bay leaf (tej patta)",
        "cinnamon (dalchini)",
        "turmeric powder (haldi)",
        "Kashmiri red chilli powder (Kashmiri lal mirch)",
        "coriander powder (dhaniya powder)",
        "garam masala",
        "kasuri methi (dried fenugreek leaves)",
    ],
    "utensils": [
        "pan",
        "kadhai",
        "mixer jar",
        "lid (dhakkan)",
        "spoon (chammach)",
        "spatula",
        "knife",
        "grater",
    ],
    "measurements": [
        "teaspoon (chhoti chammach)",
        "tablespoon (badi chammach)",
        "cup",
        "inch",
        "gram",
        "pinch (chutki)",
        "to taste (swadanusar)",
    ],
    "cooking_actions": [
        "turn on gas",
        "heat",
        "chop roughly (bada-bada kaatna)",
        "chop finely (bareek kaatna)",
        "grate",
        "sauté / roast (bhunna)",
        "simmer",
        "cover and cook (dhak kar pakana)",
        "crush",
        "grind",
        "mix",
        "garnish",
        "serve",
    ],
}

RECIPE_TITLE_TERMS: dict[str, Any] = {
    "contextual_assistance_only": True,
    "disclaimer": (
        "Terms derived from static recipe metadata only; not proof of spoken wording."
    ),
    "recipe_title": "Paneer Lababdar",
    "terms": [
        "Paneer Lababdar",
        "paneer",
        "lababdar",
        "पनीर",
        "लबाबदार",
    ],
}


def _has_finite_verb_or_greeting(sentence_text: str) -> bool:
    stripped = sentence_text.rstrip("।॥.?! ").strip()
    if not stripped:
        return False
    if stripped in _STANDALONE_GREETINGS:
        return True
    tokens = [tok.strip("।॥.,?!\"'()[]{}") for tok in stripped.split()]
    return any(tok in _FINITE_VERB_MARKERS for tok in tokens)


def split_segment_into_sentences(raw_text: str) -> list[dict[str, Any]]:
    """Split segment text tentatively on punctuation while preserving exact wording."""
    cleaned = raw_text.strip()
    if not cleaned:
        return []

    parts = [part.strip() for part in _SENTENCE_SPLIT_PATTERN.split(cleaned) if part.strip()]
    if not parts:
        return [
            {
                "raw_text": cleaned,
                "boundary_is_tentative": True,
                "boundary_ambiguous": True,
                "ambiguity_reason": "empty_after_split",
                "is_incomplete": True,
                "incompleteness_reasons": ["empty_after_split"],
            }
        ]

    results: list[dict[str, Any]] = []
    for part in parts:
        has_terminal = part.endswith(_TERMINAL_PUNCTUATION)
        word_count = len(part.split())
        incompleteness_reasons: list[str] = []

        if not has_terminal:
            incompleteness_reasons.append("missing_terminal_punctuation")

        if not _has_finite_verb_or_greeting(part):
            incompleteness_reasons.append("fragment_without_finite_verb")

        if not has_terminal:
            ambiguous = True
            ambiguity_reason: str | None = "missing_terminal_punctuation"
        elif word_count > _LONG_UNPUNCTUATED_WORD_THRESHOLD:
            ambiguous = True
            ambiguity_reason = "long_clause_without_internal_break"
        elif "fragment_without_finite_verb" in incompleteness_reasons:
            ambiguous = True
            ambiguity_reason = "tentative_punctuation_on_incomplete_fragment"
        else:
            ambiguous = False
            ambiguity_reason = None

        results.append(
            {
                "raw_text": part,
                "boundary_is_tentative": True,
                "boundary_ambiguous": ambiguous,
                "ambiguity_reason": ambiguity_reason,
                "is_incomplete": len(incompleteness_reasons) > 0,
                "incompleteness_reasons": incompleteness_reasons,
            }
        )

    return results


def extract_candidate_ingredients_from_transcript(
    sentences: list[dict[str, Any]],
) -> dict[str, Any]:
    """Extract only ingredients evidenced in raw transcript text, preserving raw wording."""
    mentions: list[dict[str, Any]] = []

    for sentence in sentences:
        raw_text = sentence["raw_text"]
        for rule in _TRANSCRIPT_INGREDIENT_EVIDENCE_RULES:
            matched_spans: list[str] = []
            for pattern in rule["patterns"]:
                for match in re.finditer(pattern, raw_text):
                    span = match.group(0)
                    if span not in matched_spans:
                        matched_spans.append(span)

            if matched_spans:
                mentions.append(
                    {
                        "raw_evidence_text": matched_spans[0] if len(matched_spans) == 1 else matched_spans,
                        "candidate_ingredient_hint": rule["candidate_label"],
                        "sentence_id": sentence["sentence_id"],
                        "source_segment_id": sentence["source_segment_id"],
                        "source_sentence_raw_text": raw_text,
                        "evidence_note": rule["note"],
                    }
                )

    return {
        "contextual_assistance_only": True,
        "disclaimer": (
            "Candidate ingredients extracted strictly from raw transcript evidence; "
            "phonetic ASR matches are tentative hints and not confirmed ground truth."
        ),
        "items": mentions,
    }


def _build_correction_warnings(
    segment_contexts: list[dict[str, Any]],
    sentences: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Collect structured warnings for incomplete speech, boundaries, ASR corruption, and gaps."""
    warnings_list: list[dict[str, Any]] = []

    def add_warning(
        *,
        category: str,
        scope: str,
        segment_id: int,
        sentence_id: str | None,
        raw_text: str,
        detail: str,
    ) -> None:
        warnings_list.append(
            {
                "warning_id": f"w{len(warnings_list) + 1:03d}",
                "category": category,
                "scope": scope,
                "segment_id": segment_id,
                "sentence_id": sentence_id,
                "raw_text": raw_text,
                "detail": detail,
            }
        )

    for seg in segment_contexts:
        seg_id = seg["segment_id"]
        gap_prev = seg["gap_from_previous_seconds"]
        if gap_prev is not None and gap_prev > _SEGMENT_GAP_WARNING_SECONDS:
            add_warning(
                category="missing_context_due_to_segment_gaps",
                scope="segment",
                segment_id=seg_id,
                sentence_id=None,
                raw_text=seg["raw_text"],
                detail=(
                    f"Gap of {gap_prev}s between segment {seg_id - 1} (end={seg['previous_segment_end']}) "
                    f"and segment {seg_id} (start={seg['start']}) may omit spoken words."
                ),
            )

        avg_lp = seg.get("avg_logprob")
        if isinstance(avg_lp, (int, float)) and avg_lp < _LOW_LOGPROB_THRESHOLD:
            add_warning(
                category="possible_asr_corruption",
                scope="segment",
                segment_id=seg_id,
                sentence_id=None,
                raw_text=seg["raw_text"],
                detail=(
                    f"Segment {seg_id} has lower ASR confidence (avg_logprob={round(avg_lp, 4)} < {_LOW_LOGPROB_THRESHOLD})."
                ),
            )

    for sent in sentences:
        sent_id = sent["sentence_id"]
        seg_id = sent["source_segment_id"]
        raw_text = sent["raw_text"]

        if sent["is_incomplete"]:
            add_warning(
                category="incomplete_speech",
                scope="sentence",
                segment_id=seg_id,
                sentence_id=sent_id,
                raw_text=raw_text,
                detail=f"Sentence flagged as incomplete ({', '.join(sent['incompleteness_reasons'])}).",
            )

        if sent["boundary_ambiguous"]:
            add_warning(
                category="ambiguous_sentence_boundaries",
                scope="sentence",
                segment_id=seg_id,
                sentence_id=sent_id,
                raw_text=raw_text,
                detail=f"Tentative sentence boundary is ambiguous ({sent['ambiguity_reason']}).",
            )

        found_suspects: list[str] = []
        if "\ufffd" in raw_text:
            found_suspects.append("Unicode replacement character (\\ufffd)")
        for token, note in _SUSPECT_ASR_TOKENS.items():
            if token in raw_text:
                found_suspects.append(f"'{token}': {note}")

        if found_suspects:
            add_warning(
                category="possible_asr_corruption",
                scope="sentence",
                segment_id=seg_id,
                sentence_id=sent_id,
                raw_text=raw_text,
                detail="; ".join(found_suspects),
            )

    return warnings_list


def build_context_correction_payload(
    whisperx_data: dict[str, Any],
    *,
    source_path: str,
) -> dict[str, Any]:
    """Transform WhisperX segment JSON into a structured context-correction payload."""
    raw_segments = whisperx_data.get("segments")
    if not isinstance(raw_segments, list):
        raise ValueError("WhisperX JSON is missing a valid 'segments' list.")

    original_segments: list[dict[str, Any]] = []
    for seg in raw_segments:
        if isinstance(seg, dict):
            original_segments.append(dict(seg))

    segment_contexts: list[dict[str, Any]] = []
    draft_sentences: list[dict[str, Any]] = []

    for seg_idx, seg in enumerate(original_segments):
        start = seg.get("start")
        end = seg.get("end")
        exact_raw_text = str(seg.get("text", ""))
        avg_logprob = seg.get("avg_logprob")

        prev_seg = original_segments[seg_idx - 1] if seg_idx > 0 else None
        next_seg = original_segments[seg_idx + 1] if seg_idx + 1 < len(original_segments) else None

        gap_from_prev: float | None = None
        if (
            prev_seg is not None
            and isinstance(start, (int, float))
            and isinstance(prev_seg.get("end"), (int, float))
        ):
            gap_from_prev = round(float(start) - float(prev_seg["end"]), 3)

        gap_to_next: float | None = None
        if (
            next_seg is not None
            and isinstance(end, (int, float))
            and isinstance(next_seg.get("start"), (int, float))
        ):
            gap_to_next = round(float(next_seg["start"]) - float(end), 3)

        split_items = split_segment_into_sentences(exact_raw_text)

        segment_contexts.append(
            {
                "segment_id": seg_idx,
                "start": start,
                "end": end,
                "raw_text": exact_raw_text,
                "previous_segment_raw_text": str(prev_seg.get("text", "")) if prev_seg else None,
                "next_segment_raw_text": str(next_seg.get("text", "")) if next_seg else None,
                "previous_segment_end": prev_seg.get("end") if prev_seg else None,
                "gap_from_previous_seconds": gap_from_prev,
                "gap_to_next_seconds": gap_to_next,
                "avg_logprob": avg_logprob,
                "sentence_count": len(split_items),
            }
        )

        for item in split_items:
            draft_sentences.append(
                {
                    "sentence_id": f"s{len(draft_sentences) + 1:03d}",
                    "source_segment_id": seg_idx,
                    "start_time": start,
                    "end_time": end,
                    "timing_is_approximate": True,
                    "timing_note": (
                        "Inherited parent segment time range; word-level alignment has not been performed, "
                        "so all sentence timestamps are approximate."
                    ),
                    "raw_text": item["raw_text"],
                    "previous_sentence": None,
                    "next_sentence": None,
                    "boundary_is_tentative": item["boundary_is_tentative"],
                    "boundary_ambiguous": item["boundary_ambiguous"],
                    "ambiguity_reason": item["ambiguity_reason"],
                    "is_incomplete": item["is_incomplete"],
                    "incompleteness_reasons": item["incompleteness_reasons"],
                }
            )

    for idx, sentence in enumerate(draft_sentences):
        sentence["previous_sentence"] = (
            draft_sentences[idx - 1]["raw_text"] if idx > 0 else None
        )
        sentence["next_sentence"] = (
            draft_sentences[idx + 1]["raw_text"]
            if idx + 1 < len(draft_sentences)
            else None
        )

    ambiguous_ids = [s["sentence_id"] for s in draft_sentences if s["boundary_ambiguous"]]
    incomplete_ids = [s["sentence_id"] for s in draft_sentences if s["is_incomplete"]]

    candidate_ingredients = extract_candidate_ingredients_from_transcript(draft_sentences)
    correction_warnings = _build_correction_warnings(segment_contexts, draft_sentences)

    settings_block = whisperx_data.get("settings")
    asr_model = settings_block.get("model") if isinstance(settings_block, dict) else None
    audio_duration = whisperx_data.get("clip_duration_seconds")
    if audio_duration is None:
        audio_duration = whisperx_data.get("audio_duration_seconds")

    return {
        "metadata": {
            "job_id": whisperx_data.get("job_id"),
            "source_transcript_file": source_path,
            "asr_model": asr_model,
            "audio_sample_duration_seconds": audio_duration,
            "detected_language": whisperx_data.get("detected_language"),
            "recipe_title": "Paneer Lababdar",
            "primary_language": "Hindi",
            "secondary_language": "English",
            "domain": "Indian cooking",
            "sentence_boundary_policy": (
                "Punctuation-based candidate sentence splits are tentative; "
                "grammatical completeness is not assumed and incomplete speech is preserved unedited."
            ),
            "sentence_timing_disclaimer": (
                "All sentence start_time and end_time values are approximate parent-segment ranges "
                "because word-level alignment was not performed."
            ),
        },
        "general_cooking_vocabulary": GENERAL_COOKING_VOCABULARY,
        "recipe_title_terms": RECIPE_TITLE_TERMS,
        "candidate_ingredients_from_transcript": candidate_ingredients,
        "original_segments": original_segments,
        "segment_contexts": segment_contexts,
        "sentences": draft_sentences,
        "correction_warnings": correction_warnings,
        "summary": {
            "total_source_segments": len(segment_contexts),
            "total_extracted_sentences": len(draft_sentences),
            "ambiguous_boundary_count": len(ambiguous_ids),
            "ambiguous_sentence_ids": ambiguous_ids,
            "incomplete_sentence_count": len(incomplete_ids),
            "incomplete_sentence_ids": incomplete_ids,
            "correction_warning_count": len(correction_warnings),
        },
    }


def build_remaining_context_payload(
    whisperx_data: dict[str, Any],
    *,
    min_segment_index: int = 3,
    segment_id_offset: int = 1,
    previous_context_override: str | None = None,
    source_path: str,
) -> dict[str, Any]:
    """Slice a full-duration WhisperX context payload cleanly to uncovered trailing segments."""
    full_payload = build_context_correction_payload(whisperx_data, source_path=source_path)
    filtered_contexts: list[dict[str, Any]] = []
    id_mapping: dict[int, int] = {}

    for ctx in full_payload["segment_contexts"]:
        raw_seg_id = int(ctx["segment_id"])
        if raw_seg_id < min_segment_index:
            continue
        new_seg_id = raw_seg_id + segment_id_offset
        id_mapping[raw_seg_id] = new_seg_id
        updated_ctx = dict(ctx)
        updated_ctx["source_whisperx_segment_id"] = raw_seg_id
        updated_ctx["segment_id"] = new_seg_id
        if raw_seg_id == min_segment_index and previous_context_override:
            updated_ctx["previous_segment_raw_text"] = previous_context_override
        filtered_contexts.append(updated_ctx)

    filtered_sentences: list[dict[str, Any]] = []
    for sent in full_payload["sentences"]:
        orig_seg_id = int(sent["source_segment_id"])
        if orig_seg_id not in id_mapping:
            continue
        updated_sent = dict(sent)
        updated_sent["source_segment_id"] = id_mapping[orig_seg_id]
        filtered_sentences.append(updated_sent)

    filtered_warnings: list[dict[str, Any]] = []
    for warn in full_payload["correction_warnings"]:
        orig_seg_id = int(warn["segment_id"])
        if orig_seg_id not in id_mapping:
            continue
        updated_warn = dict(warn)
        updated_warn["segment_id"] = id_mapping[orig_seg_id]
        filtered_warnings.append(updated_warn)

    ambiguous_ids = [s["sentence_id"] for s in filtered_sentences if s["boundary_ambiguous"]]
    incomplete_ids = [s["sentence_id"] for s in filtered_sentences if s["is_incomplete"]]

    updated_meta = dict(full_payload["metadata"])
    updated_meta["min_whisperx_segment_index"] = min_segment_index
    updated_meta["segment_id_offset"] = segment_id_offset

    return {
        **full_payload,
        "metadata": updated_meta,
        "candidate_ingredients_from_transcript": extract_candidate_ingredients_from_transcript(
            filtered_sentences
        ),
        "segment_contexts": filtered_contexts,
        "sentences": filtered_sentences,
        "correction_warnings": filtered_warnings,
        "summary": {
            "total_source_segments": len(filtered_contexts),
            "total_extracted_sentences": len(filtered_sentences),
            "ambiguous_boundary_count": len(ambiguous_ids),
            "ambiguous_sentence_ids": ambiguous_ids,
            "incomplete_sentence_count": len(incomplete_ids),
            "incomplete_sentence_ids": incomplete_ids,
            "correction_warning_count": len(filtered_warnings),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Prepare raw WhisperX transcript JSON for context-aware LLM correction."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT_PATH,
        help=f"Path to existing WhisperX JSON (default: {DEFAULT_INPUT_PATH}).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Path to write prepared context JSON (default: {DEFAULT_OUTPUT_PATH}).",
    )
    args = parser.parse_args(argv)

    if not args.input.exists():
        print(f"ERROR: Input transcript JSON not found at {args.input}", file=sys.stderr)
        return 1

    raw_data = json.loads(args.input.read_text(encoding="utf-8"))
    prepared = build_context_correction_payload(
        raw_data,
        source_path=str(args.input),
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(prepared, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    summary = prepared["summary"]
    print(f"Total source segments              : {summary['total_source_segments']}")
    print(f"Total extracted sentences          : {summary['total_extracted_sentences']}")
    print(
        f"Sentences with ambiguous boundaries: {summary['ambiguous_boundary_count']} "
        f"({summary['ambiguous_sentence_ids']})"
    )
    print(
        f"Incomplete sentences flagged       : {summary['incomplete_sentence_count']} "
        f"({summary['incomplete_sentence_ids']})"
    )
    print(f"Correction warnings                : {summary['correction_warning_count']}")
    print(f"Output file path                   : {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
