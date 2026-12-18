import json
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from prepare_transcript_correction import (  # noqa: E402
    build_context_correction_payload,
    build_remaining_context_payload,
    split_segment_into_sentences,
)


def test_split_preserves_decimal_numbers_and_flags_incomplete_fragments() -> None:
    text = "नमस्कार। इसमें 1.5 चम्मच नमक डालेंगे। और ये दो टेबल स्पूल बेच"
    sentences = split_segment_into_sentences(text)

    assert [s["raw_text"] for s in sentences] == [
        "नमस्कार।",
        "इसमें 1.5 चम्मच नमक डालेंगे।",
        "और ये दो टेबल स्पूल बेच",
    ]
    assert all(s["boundary_is_tentative"] is True for s in sentences)
    assert sentences[0]["is_incomplete"] is False
    assert sentences[1]["is_incomplete"] is False
    assert sentences[2]["is_incomplete"] is True
    assert "missing_terminal_punctuation" in sentences[2]["incompleteness_reasons"]
    assert sentences[2]["boundary_ambiguous"] is True


def test_payload_preserves_segments_adds_segment_context_and_marks_all_times_approximate() -> None:
    sample_whisperx = {
        "job_id": "c8f8835e-3333-493b-91e1-fa51f8c28723",
        "clip_duration_seconds": 90.048,
        "detected_language": "hi",
        "settings": {"model": "medium"},
        "segments": [
            {
                "start": 0.031,
                "end": 29.073,
                "text": "नमस्कार। आज हम बनाएंगे पनीर लवाबदार।",
                "avg_logprob": -0.184,
            },
            {
                "start": 33.19,
                "end": 56.343,
                "text": "आद्रग को भी इसी तरह का बड़ा-बड़ा काटना है।",
                "avg_logprob": -0.237,
            },
            {
                "start": 86.718,
                "end": 89.249,
                "text": "और ये दो टेबल स्पूल बेच",
                "avg_logprob": -0.38,
            },
        ],
    }

    payload = build_context_correction_payload(
        sample_whisperx,
        source_path="backend/scripts/output/medium_comparison_medium_90s.json",
    )

    # 1. Exact preservation of original WhisperX segments
    assert payload["original_segments"] == sample_whisperx["segments"]

    # 2. Segment-level context object with prev/next raw text & gap calculation
    seg_contexts = payload["segment_contexts"]
    assert len(seg_contexts) == 3
    assert seg_contexts[0]["previous_segment_raw_text"] is None
    assert seg_contexts[0]["next_segment_raw_text"] == sample_whisperx["segments"][1]["text"]
    assert seg_contexts[1]["previous_segment_raw_text"] == sample_whisperx["segments"][0]["text"]
    assert seg_contexts[1]["next_segment_raw_text"] == sample_whisperx["segments"][2]["text"]
    assert seg_contexts[1]["gap_from_previous_seconds"] == 4.117
    assert seg_contexts[2]["next_segment_raw_text"] is None

    # 3. Every candidate sentence references parent segment & ALL timestamps are approximate
    sentences = payload["sentences"]
    assert len(sentences) == 4
    assert all(s["timing_is_approximate"] is True for s in sentences)
    assert all(s["boundary_is_tentative"] is True for s in sentences)
    assert sentences[0]["source_segment_id"] == 0
    assert sentences[2]["source_segment_id"] == 1
    assert sentences[3]["source_segment_id"] == 2
    assert sentences[3]["is_incomplete"] is True

    # 4. Correction warnings cover gaps, incomplete speech, ambiguous boundaries, and ASR corruption
    categories = {w["category"] for w in payload["correction_warnings"]}
    assert "missing_context_due_to_segment_gaps" in categories
    assert "incomplete_speech" in categories
    assert "ambiguous_sentence_boundaries" in categories
    assert "possible_asr_corruption" in categories


def test_vocabulary_separation_and_transcript_evidence_only() -> None:
    sample_whisperx = {
        "job_id": "test-job",
        "clip_duration_seconds": 30.0,
        "detected_language": "hi",
        "settings": {"model": "medium"},
        "segments": [
            {
                "start": 0.0,
                "end": 10.0,
                "text": "पैन में एक टेबली स्पून आय डालेंगे और तमाटर भून लेंगे।",
                "avg_logprob": -0.2,
            }
        ],
    }

    payload = build_context_correction_payload(sample_whisperx, source_path="sample.json")

    # Separate vocabulary sections with disclaimers
    assert payload["general_cooking_vocabulary"]["contextual_assistance_only"] is True
    assert payload["recipe_title_terms"]["contextual_assistance_only"] is True
    assert payload["recipe_title_terms"]["recipe_title"] == "Paneer Lababdar"
    assert payload["candidate_ingredients_from_transcript"]["contextual_assistance_only"] is True

    # Only ingredients evidenced in raw transcript are emitted (using raw wording)
    items = payload["candidate_ingredients_from_transcript"]["items"]
    hints = {item["candidate_ingredient_hint"] for item in items}
    raw_evidences = {
        item["raw_evidence_text"]
        if isinstance(item["raw_evidence_text"], str)
        else tuple(item["raw_evidence_text"])
        for item in items
    }

    assert "tomato (tamatar)" in hints
    assert "oil" in hints
    assert "तमाटर" in raw_evidences
    assert "आय" in raw_evidences

    # Ingredients NOT in this transcript (even though in general vocabulary or recipe title) must NOT appear
    assert "garlic (lehsun)" not in hints
    assert "butter" not in hints
    assert "paneer" not in hints
    assert "onion (pyaz)" not in hints


def test_real_medium_json_is_preserved_and_produces_expected_summary() -> None:
    real_input = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "output"
        / "medium_comparison_medium_90s.json"
    )
    raw_data = json.loads(real_input.read_text(encoding="utf-8"))
    payload = build_context_correction_payload(raw_data, source_path=str(real_input))

    assert payload["original_segments"] == raw_data["segments"]
    assert payload["summary"]["total_source_segments"] == 4
    assert payload["summary"]["total_extracted_sentences"] == 19
    assert all(s["timing_is_approximate"] is True for s in payload["sentences"])
    assert "s007" in payload["summary"]["incomplete_sentence_ids"]
    assert "s019" in payload["summary"]["incomplete_sentence_ids"]


def test_build_remaining_context_payload_offsets_segments_and_overrides_prev() -> None:
    real_full = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "output"
        / "c8f8835e-3333-493b-91e1-fa51f8c28723_auto_language.json"
    )
    raw_full = json.loads(real_full.read_text(encoding="utf-8"))
    remaining = build_remaining_context_payload(
        raw_full,
        min_segment_index=3,
        segment_id_offset=1,
        previous_context_override="CLEAN_90S_SEG2_TEXT",
        source_path=str(real_full),
    )

    ctxs = remaining["segment_contexts"]
    assert len(ctxs) == 11
    assert [c["segment_id"] for c in ctxs] == list(range(4, 15))
    assert [c["source_whisperx_segment_id"] for c in ctxs] == list(range(3, 14))
    assert ctxs[0]["previous_segment_raw_text"] == "CLEAN_90S_SEG2_TEXT"
    assert ctxs[0]["start"] == 86.718
    assert ctxs[-1]["end"] == 356.009
    assert remaining["metadata"]["audio_sample_duration_seconds"] == raw_full["audio_duration_seconds"]
    assert all(s["source_segment_id"] >= 4 for s in remaining["sentences"])
