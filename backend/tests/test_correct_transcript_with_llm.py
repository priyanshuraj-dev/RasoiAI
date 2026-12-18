import json
import sys
from pathlib import Path

from pydantic import ValidationError

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from correct_transcript_with_llm import (  # noqa: E402
    DEFAULT_TRANSCRIPT_BATCH_SIZE,
    CorrectionItem,
    QuantityUncertaintyFlag,
    UncertainTermItem,
    build_segment_prompt,
    correct_single_segment_with_retries,
    enforce_conservative_segment_rules,
    extend_corrected_transcript,
    load_gemini_config,
    reevaluate_corrected_transcript,
    run_transcript_correction,
    validate_segment_llm_response,
)


def make_valid_segment_json(
    *,
    segment_id: int = 0,
    original_raw_text: str = "पैन में ताल देंगे एक टेबली स्पून आय।",
    corrected_text: str = "पैन में डाल देंगे एक टेबलस्पून ऑयल।",
    evidence_type: str = "linguistic_context",
    confidence: str = "high",
    reason: str = "Common Hindi ASR consonant substitution.",
    uncertain_terms: list[dict[str, object]] | None = None,
    quantity_changes: list[dict[str, object]] | None = None,
    needs_manual_review: bool = False,
) -> str:
    return json.dumps(
        {
            "segment_id": segment_id,
            "original_raw_text": original_raw_text,
            "corrected_text": corrected_text,
            "corrections": [
                {
                    "original_text": "ताल",
                    "corrected_text": "डाल",
                    "reason": reason,
                    "confidence": confidence,
                    "evidence_type": evidence_type,
                }
            ],
            "uncertain_terms": uncertain_terms or [],
            "quantity_changes": quantity_changes or [],
            "needs_manual_review": needs_manual_review,
        },
        ensure_ascii=False,
    )


def test_validate_rejects_modified_original_raw_text_and_mismatched_segment_id() -> None:
    try:
        validate_segment_llm_response(
            make_valid_segment_json(original_raw_text="changed text"),
            expected_segment_id=0,
            expected_raw_text="पैन में ताल देंगे एक टेबली स्पून आय।",
        )
        raise AssertionError("Expected ValueError for modified original_raw_text")
    except ValueError as exc:
        assert "original_raw_text" in str(exc)

    try:
        validate_segment_llm_response(
            make_valid_segment_json(segment_id=2),
            expected_segment_id=0,
            expected_raw_text="पैन में ताल देंगे एक टेबली स्पून आय।",
        )
        raise AssertionError("Expected ValueError for mismatched segment_id")
    except ValueError as exc:
        assert "segment_id" in str(exc)


def test_validate_rejects_recipe_title_guess_mislabeled_as_linguistic_context() -> None:
    try:
        validate_segment_llm_response(
            make_valid_segment_json(
                evidence_type="linguistic_context",
                reason="Corrected based on the recipe title 'Paneer Lababdar'.",
                needs_manual_review=True,
            ),
            expected_segment_id=0,
            expected_raw_text="पैन में ताल देंगे एक टेबली स्पून आय।",
        )
        raise AssertionError("Expected ValueError when recipe title guess is labeled linguistic_context")
    except ValueError as exc:
        assert "recipe_title_context" in str(exc)


def test_uncertain_quantity_triggers_manual_review_and_is_not_silently_resolved() -> None:
    (
        final_text,
        final_corrections,
        final_uncertain,
        final_qty,
        needs_review,
        review_reasons,
    ) = enforce_conservative_segment_rules(
        segment_id=2,
        original_raw_text="और हम इसमें डाल रहे हैं दस्त काज।",
        corrected_text="और हम इसमें डाल रहे हैं दस काजू।",
        corrections=[
            CorrectionItem(
                original_text="दस्त काज",
                corrected_text="दस काजू",
                reason="Phonetic correction for ten cashews.",
                confidence="high",
                evidence_type="cooking_context",
            )
        ],
        uncertain_terms=[
            UncertainTermItem(
                raw_term="दस्त",
                possible_interpretations=["दस"],
                reason="Possible phonetic distortion of 'दस'.",
                evidence_type="uncertain",
                confidence="low",
            )
        ],
        quantity_changes=[
            QuantityUncertaintyFlag(
                original_quantity="दस्त",
                flagged_as_uncertain=True,
                possible_interpretations=["दस"],
                reason="Uncertain ASR quantity.",
            )
        ],
        needs_manual_review=False,
        has_incomplete_speech=False,
    )

    assert needs_review is True
    assert "uncertain_quantity" in review_reasons
    # Uncertain quantity token 'दस्त' must remain preserved rather than silently rewritten to 'दस'.
    assert "दस्त" in final_text
    assert len(final_qty) == 1
    assert len(final_uncertain) == 1
    assert any(c.corrected_text == "काजू" for c in final_corrections)


def test_uncertain_ingredient_triggers_manual_review_and_removes_seed_speculation() -> None:
    (
        final_text,
        _,
        final_uncertain,
        _,
        needs_review,
        review_reasons,
    ) = enforce_conservative_segment_rules(
        segment_id=3,
        original_raw_text="और ये दो टेबल स्पूल बेच",
        corrected_text="और ये दो टेबल स्पून बीज",
        corrections=[
            CorrectionItem(
                original_text="बेच",
                corrected_text="बीज",
                reason="Likely referring to melon seeds (magaz) used in this recipe.",
                confidence="high",
                evidence_type="cooking_context",
            )
        ],
        uncertain_terms=[
            UncertainTermItem(
                raw_term="बेच",
                possible_interpretations=["बीज", "मगज"],
                reason="While 'बीज' is phonetic, 'मगज' (melon seeds) is common.",
                evidence_type="uncertain",
                confidence="low",
            )
        ],
        quantity_changes=[],
        needs_manual_review=False,
        has_incomplete_speech=True,
    )

    assert needs_review is True
    assert "uncertain_terms_present" in review_reasons
    assert "incomplete_or_truncated_speech" in review_reasons
    # Does not force 'बीज' over 'बेच' at truncated ending, and strips melon-seed speculation.
    assert final_text == "और ये दो टेबल स्पून बेच"
    assert final_uncertain[0].possible_interpretations == ["बीज"]
    assert "मगज" not in final_uncertain[0].reason


def test_recipe_title_correction_triggers_manual_review() -> None:
    (
        _,
        final_corrections,
        _,
        _,
        needs_review,
        review_reasons,
    ) = enforce_conservative_segment_rules(
        segment_id=2,
        original_raw_text="पली लवाबदार में।",
        corrected_text="पनीर लवाबदार में।",
        corrections=[
            CorrectionItem(
                original_text="पली लवाबदार",
                corrected_text="पनीर लवाबदार",
                reason="Corrected based on the recipe title 'Paneer Lababdar'.",
                confidence="high",
                evidence_type="neighboring_context",
            )
        ],
        uncertain_terms=[],
        quantity_changes=[],
        needs_manual_review=False,
        has_incomplete_speech=False,
    )

    assert final_corrections[0].evidence_type == "recipe_title_context"
    assert needs_review is True
    assert "recipe_title_context_inference" in review_reasons


def test_obvious_spelling_corrections_do_not_trigger_manual_review() -> None:
    (
        final_text,
        final_corrections,
        _,
        _,
        needs_review,
        review_reasons,
    ) = enforce_conservative_segment_rules(
        segment_id=1,
        original_raw_text="गैस आउन कर देते है। पैन में ताल देंगे एक टेबली स्पून आय।",
        corrected_text="गैस ऑन कर देते हैं। पैन में डाल देंगे एक टेबलस्पून ऑयल।",
        corrections=[
            CorrectionItem(
                original_text="आउन",
                corrected_text="ऑन",
                reason="Phonetic transliteration of English 'on'.",
                confidence="high",
                evidence_type="linguistic_context",
            ),
            CorrectionItem(
                original_text="ताल",
                corrected_text="डाल",
                reason="Hindi verb consonant slip.",
                confidence="high",
                evidence_type="cooking_context",
            ),
        ],
        uncertain_terms=[],
        quantity_changes=[],
        needs_manual_review=False,
        has_incomplete_speech=False,
    )

    assert needs_review is False
    assert review_reasons == []
    assert len(final_corrections) == 2
    assert "गैस ऑन" in final_text


def test_validate_rejects_invalid_enums_and_silent_quantity_changes() -> None:
    bad_confidence = json.loads(make_valid_segment_json())
    bad_confidence["corrections"][0]["confidence"] = "certain"
    try:
        validate_segment_llm_response(
            json.dumps(bad_confidence),
            expected_segment_id=0,
            expected_raw_text=bad_confidence["original_raw_text"],
        )
        raise AssertionError("Expected ValidationError for invalid confidence")
    except ValidationError:
        pass

    bad_qty = json.loads(make_valid_segment_json())
    bad_qty["quantity_changes"] = [
        {
            "original_quantity": "दस्त",
            "flagged_as_uncertain": False,
            "possible_interpretations": ["दस"],
            "reason": "Silent change",
        }
    ]
    try:
        validate_segment_llm_response(
            json.dumps(bad_qty),
            expected_segment_id=0,
            expected_raw_text=bad_qty["original_raw_text"],
        )
        raise AssertionError("Expected ValidationError for non-uncertain quantity_changes")
    except ValidationError:
        pass


def test_retry_logic_recovers_after_two_malformed_responses_and_fails_on_third() -> None:
    raw_text = "पैन में ताल देंगे एक टेबली स्पून आय।"
    attempts = 0

    def flaky_caller(_: str, __: str) -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return "{not valid json"
        if attempts == 2:
            return make_valid_segment_json(original_raw_text="mutated")
        return make_valid_segment_json(original_raw_text=raw_text)

    result = correct_single_segment_with_retries(
        system_instruction="sys",
        prompt_builder=lambda fb: f"prompt {fb or ''}",
        expected_segment_id=0,
        expected_raw_text=raw_text,
        llm_caller=flaky_caller,
        max_retries=2,
    )
    assert attempts == 3
    assert result.original_raw_text == raw_text

    def always_bad_caller(_: str, __: str) -> str:
        return "not json at all"

    try:
        correct_single_segment_with_retries(
            system_instruction="sys",
            prompt_builder=lambda _: "prompt",
            expected_segment_id=0,
            expected_raw_text=raw_text,
            llm_caller=always_bad_caller,
            max_retries=2,
        )
        raise AssertionError("Expected RuntimeError when retries exhausted")
    except RuntimeError as exc:
        assert "3 attempts" in str(exc)


def test_run_transcript_correction_preserves_all_segments_and_timestamps() -> None:
    sample_input = {
        "metadata": {
            "job_id": "c8f8835e-3333-493b-91e1-fa51f8c28723",
            "recipe_title": "Paneer Lababdar",
            "primary_language": "Hindi",
            "secondary_language": "English",
            "domain": "Indian cooking",
            "detected_language": "hi",
        },
        "general_cooking_vocabulary": {"contextual_assistance_only": True, "ingredients": ["oil"]},
        "recipe_title_terms": {"contextual_assistance_only": True, "terms": ["Paneer Lababdar"]},
        "segment_contexts": [
            {
                "segment_id": 0,
                "start": 0.031,
                "end": 29.073,
                "raw_text": "नमस्कार।",
                "previous_segment_raw_text": None,
                "next_segment_raw_text": "पैन में ताल देंगे एक टेबली स्पून आय।",
                "avg_logprob": -0.18,
            },
            {
                "segment_id": 1,
                "start": 33.19,
                "end": 56.343,
                "raw_text": "पैन में ताल देंगे एक टेबली स्पून आय।",
                "previous_segment_raw_text": "नमस्कार।",
                "next_segment_raw_text": None,
                "avg_logprob": -0.23,
            },
        ],
        "sentences": [
            {"sentence_id": "s001", "source_segment_id": 0, "raw_text": "नमस्कार।", "incompleteness_reasons": []},
            {
                "sentence_id": "s002",
                "source_segment_id": 1,
                "raw_text": "पैन में ताल देंगे एक टेबली स्पून आय।",
                "incompleteness_reasons": [],
            },
        ],
        "correction_warnings": [],
    }

    captured_prompts: list[str] = []

    def mock_llm(_: str, user_prompt: str) -> str:
        captured_prompts.append(user_prompt)
        return json.dumps(
            {
                "segments": [
                    json.loads(
                        make_valid_segment_json(
                            segment_id=int(seg["segment_id"]),
                            original_raw_text=str(seg["raw_text"]),
                            corrected_text=str(seg["raw_text"]),
                        )
                    )
                    for seg in sample_input["segment_contexts"]
                ]
            },
            ensure_ascii=False,
        )

    output = run_transcript_correction(
        sample_input,
        model_name="gemini-3-flash-preview",
        llm_caller=mock_llm,
    )

    assert len(output.segments) == 2
    assert [(s.segment_id, s.start, s.end) for s in output.segments] == [
        (0, 0.031, 29.073),
        (1, 33.19, 56.343),
    ]
    assert output.segments[0].original_raw_text == "नमस्कार।"
    assert output.segments[1].original_raw_text == "पैन में ताल देंगे एक टेबली स्पून आय।"


def test_reevaluate_v1_to_v2_preserves_segments_and_applies_conservative_rules() -> None:
    output_dir = Path(__file__).resolve().parents[1] / "scripts" / "output"
    context_input = json.loads(
        (output_dir / "paneer_lababdar_context_input.json").read_text(encoding="utf-8")
    )
    v1_output = json.loads(
        (output_dir / "paneer_lababdar_corrected_transcript.json").read_text(encoding="utf-8")
    )

    v2 = reevaluate_corrected_transcript(context_input, v1_output)

    assert len(v2.segments) == 4
    # Segment 0: incomplete speech -> manual review
    assert v2.segments[0].needs_manual_review is True
    assert v2.segments[0].original_raw_text == v1_output["segments"][0]["original_raw_text"]

    # Segment 1: obvious spelling/ASR edits only -> no manual review
    assert v2.segments[1].needs_manual_review is False
    assert v2.segments[1].original_raw_text == v1_output["segments"][1]["original_raw_text"]

    # Segment 2: recipe_title_context + uncertain quantity -> manual review & 'दस्त' not silently changed
    assert v2.segments[2].needs_manual_review is True
    assert "दस्त" in v2.segments[2].corrected_text
    assert any(c.evidence_type == "recipe_title_context" for c in v2.segments[2].corrections)

    # Segment 3: truncated + uncertain 'बेच' -> manual review, no melon-seed speculation
    assert v2.segments[3].needs_manual_review is True
    assert "बेच" in v2.segments[3].corrected_text
    assert "मगज" not in json.dumps(v2.segments[3].model_dump(), ensure_ascii=False)


def test_load_gemini_config_requires_key_and_supports_custom_model(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)

    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    try:
        load_gemini_config(empty_env)
        raise AssertionError("Expected RuntimeError when key missing")
    except RuntimeError as exc:
        assert "GEMINI_API_KEY" in str(exc)

    configured_env = tmp_path / ".env"
    configured_env.write_text(
        "GEMINI_API_KEY=dummy-test-key\nGEMINI_MODEL=gemini-3.1-pro-preview\n",
        encoding="utf-8",
    )
    api_key, model_name = load_gemini_config(configured_env)
    assert api_key == "dummy-test-key"
    assert model_name == "gemini-3.1-pro-preview"


def test_build_segment_prompt_includes_surrounding_context() -> None:
    prompt = build_segment_prompt(
        metadata={"recipe_title": "Paneer Lababdar", "primary_language": "Hindi"},
        segment_context={
            "segment_id": 1,
            "start": 10.0,
            "end": 20.0,
            "raw_text": "current raw",
            "previous_segment_raw_text": "prev raw",
            "next_segment_raw_text": "next raw",
        },
        candidate_sentences=[{"sentence_id": "s002", "raw_text": "current raw"}],
        general_cooking_vocabulary={"ingredients": ["paneer"]},
        recipe_title_terms={"terms": ["Paneer Lababdar"]},
        segment_warnings=[],
    )
    assert "prev raw" in prompt
    assert "next raw" in prompt
    assert "current raw" in prompt


def test_extend_corrected_transcript_reuses_v2_without_reprocessing_and_preserves_provenance(
    tmp_path: Path,
) -> None:
    existing_v2 = {
        "job_id": "job-1",
        "recipe_title": "Paneer Lababdar",
        "model_used": "gemini-3-flash-preview",
        "correction_summary": {
            "total_segments": 2,
            "segments_with_corrections": 1,
            "total_corrections": 1,
            "total_uncertain_terms": 0,
            "total_quantity_flags": 0,
            "segments_needing_manual_review": 0,
            "verification_disclaimer": "test",
        },
        "segments": [
            {
                "segment_id": 0,
                "start": 0.031,
                "end": 29.073,
                "original_raw_text": "नमस्कार।",
                "corrected_text": "नमस्कार।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
                "manual_review_reasons": [],
            },
            {
                "segment_id": 3,
                "start": 86.718,
                "end": 89.249,
                "original_raw_text": "और ये दो टेबल स्पूल बेच",
                "corrected_text": "और ये दो टेबल स्पून बेच",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": True,
                "manual_review_reasons": ["incomplete_or_truncated_speech"],
            },
        ],
    }
    remaining_ctx = {
        "metadata": {
            "job_id": "job-1",
            "recipe_title": "Paneer Lababdar",
            "asr_model": "small",
        },
        "segment_contexts": [
            {
                "segment_id": 4,
                "source_whisperx_segment_id": 3,
                "start": 86.718,
                "end": 111.794,
                "avg_logprob": -0.355,
                "raw_text": "अर ये 2 तेबल स्पूल बीज खरबुजे के या तर्बुजे के जो भी भीज हो ले सकते हैं।",
                "previous_segment_raw_text": "दो चोटे इलाइची",
                "next_segment_raw_text": "तमाटर के नरम होने तक",
            }
        ],
        "sentences": [
            {
                "sentence_id": "s010",
                "source_segment_id": 4,
                "raw_text": "अर ये 2 तेबल स्पूल बीज खरबुजे के या तर्बुजे के जो भी भीज हो ले सकते हैं।",
                "is_incomplete": False,
                "incompleteness_reasons": [],
            }
        ],
        "correction_warnings": [],
        "general_cooking_vocabulary": {},
        "recipe_title_terms": {},
    }

    called_prompts: list[str] = []

    def fake_caller(_: str, user_prompt: str) -> str:
        called_prompts.append(user_prompt)
        return json.dumps(
            {
                "segment_id": 4,
                "original_raw_text": remaining_ctx["segment_contexts"][0]["raw_text"],
                "corrected_text": "और ये 2 टेबलस्पून बीज खरबूजे के या तरबूजे के जो भी बीज हों ले सकते हैं।",
                "corrections": [
                    {
                        "original_text": "तेबल स्पूल",
                        "corrected_text": "टेबलस्पून",
                        "reason": "Phonetic ASR error for tablespoon; melon seeds vs watermelon seeds spoken explicitly.",
                        "confidence": "high",
                        "evidence_type": "cooking_context",
                    }
                ],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            },
            ensure_ascii=False,
        )

    merged = extend_corrected_transcript(
        existing_corrected_data=existing_v2,
        remaining_context_input=remaining_ctx,
        model_name="gemini-3-flash-preview",
        llm_caller=fake_caller,
        checkpoint_path=tmp_path / "ckpt.json",
    )

    assert len(called_prompts) == 1  # only segment 4 was sent to LLM; 0 and 3 were reused
    assert [s.segment_id for s in merged.segments] == [0, 3, 4]
    assert merged.segments[1].corrected_text == "और ये दो टेबल स्पून बेच"
    assert merged.segments[2].avg_logprob == -0.355
    assert merged.segments[2].source_whisperx_segment_id == 3
    assert merged.segments[2].asr_model == "small"
    # Explicit spoken 'खरबुजे के' must not be wrongly wiped by truncated-'बेच' speculation filter.
    assert "melon seeds" in merged.segments[2].corrections[0].reason.lower()


def _make_multi_segment_context(num_segments: int) -> dict[str, object]:
    segment_contexts = []
    sentences = []
    warnings_list = []
    for idx in range(num_segments):
        raw_text = f"कदम {idx} की सामग्री पैन में डालें।"
        prev_text = f"कदम {idx - 1} की सामग्री पैन में डालें।" if idx > 0 else None
        next_text = f"कदम {idx + 1} की सामग्री पैन में डालें।" if idx + 1 < num_segments else None
        segment_contexts.append(
            {
                "segment_id": idx,
                "start": float(idx * 20),
                "end": float(idx * 20 + 18),
                "raw_text": raw_text,
                "previous_segment_raw_text": prev_text,
                "next_segment_raw_text": next_text,
                "avg_logprob": -0.2,
            }
        )
        sentences.append(
            {
                "sentence_id": f"s{idx + 1:03d}",
                "source_segment_id": idx,
                "raw_text": raw_text,
                "is_incomplete": False,
                "boundary_ambiguous": False,
                "incompleteness_reasons": [],
            }
        )
        if idx == 3:
            warnings_list.append(
                {
                    "category": "possible_asr_corruption",
                    "segment_id": idx,
                    "sentence_id": f"s{idx + 1:03d}",
                    "raw_text": raw_text,
                    "detail": "Check spice spelling.",
                }
            )
    return {
        "metadata": {
            "job_id": "batch-test-job",
            "recipe_title": "Mixed Vegetable",
            "primary_language": "Hindi",
            "secondary_language": "English",
            "domain": "Indian cooking",
            "detected_language": "hi",
            "asr_model": "medium",
        },
        "general_cooking_vocabulary": {"contextual_assistance_only": True, "ingredients": ["salt"]},
        "recipe_title_terms": {"contextual_assistance_only": True, "terms": []},
        "segment_contexts": segment_contexts,
        "sentences": sentences,
        "correction_warnings": warnings_list,
    }


def test_run_transcript_correction_batches_multiple_chunks_preserving_context() -> None:
    assert 6 <= DEFAULT_TRANSCRIPT_BATCH_SIZE <= 8
    context_input = _make_multi_segment_context(15)
    calls: list[str] = []

    def batch_mock_llm(_: str, user_prompt: str) -> str:
        calls.append(user_prompt)
        marker = "INPUT:\n"
        payload = json.loads(user_prompt.split(marker, 1)[1].split("\n\nPREVIOUS", 1)[0])
        if "segments_to_correct" in payload:
            segs = payload["segments_to_correct"]
            assert any(s.get("previous_segment_raw_text") is not None for s in segs if s["segment_id"] > 0)
            assert any(s.get("next_segment_raw_text") is not None for s in segs if s["segment_id"] < 14)
            if any(s["segment_id"] == 3 for s in segs):
                seg3 = next(s for s in segs if s["segment_id"] == 3)
                assert seg3["segment_correction_warnings"][0]["detail"] == "Check spice spelling."
            return json.dumps(
                {
                    "segments": [
                        json.loads(
                            make_valid_segment_json(
                                segment_id=int(s["segment_id"]),
                                original_raw_text=str(s["original_raw_text"]),
                                corrected_text=str(s["original_raw_text"]),
                            )
                        )
                        for s in segs
                    ]
                },
                ensure_ascii=False,
            )
        cur = payload["current_segment"]
        return make_valid_segment_json(
            segment_id=int(cur["segment_id"]),
            original_raw_text=str(cur["original_raw_text"]),
            corrected_text=str(cur["original_raw_text"]),
        )

    output = run_transcript_correction(
        context_input,
        model_name="gemini-3-flash-preview",
        llm_caller=batch_mock_llm,
    )

    # 15 segments with default batch_size=7 -> 3 calls total (chunks of 7, 7, 1)
    assert len(calls) == 3
    assert [s.segment_id for s in output.segments] == list(range(15))
    assert len({s.segment_id for s in output.segments}) == 15
    for idx, seg in enumerate(output.segments):
        assert seg.original_raw_text == f"कदम {idx} की सामग्री पैन में डालें।"
        assert seg.start == float(idx * 20)
        assert seg.end == float(idx * 20 + 18)


def test_batch_transcript_isolates_missing_duplicate_invalid_id_and_raw_mutation() -> None:
    context_input = _make_multi_segment_context(7)
    batch_calls = 0
    isolated_segment_ids: list[int] = []

    def flawed_batch_then_single_llm(_: str, user_prompt: str) -> str:
        nonlocal batch_calls
        payload = json.loads(user_prompt.split("INPUT:\n", 1)[1].split("\n\nPREVIOUS", 1)[0])
        if "segments_to_correct" in payload:
            batch_calls += 1
            segs = {int(s["segment_id"]): s for s in payload["segments_to_correct"]}
            # Return: 0 valid, 1 valid, 2 OMITTED, 3 valid, 4 DUPLICATED, 5 TAMPERED original_raw_text, 6 valid, plus invalid id 99
            returned = [
                json.loads(make_valid_segment_json(segment_id=0, original_raw_text=segs[0]["original_raw_text"], corrected_text=segs[0]["original_raw_text"])),
                json.loads(make_valid_segment_json(segment_id=1, original_raw_text=segs[1]["original_raw_text"], corrected_text=segs[1]["original_raw_text"])),
                json.loads(make_valid_segment_json(segment_id=3, original_raw_text=segs[3]["original_raw_text"], corrected_text=segs[3]["original_raw_text"])),
                json.loads(make_valid_segment_json(segment_id=4, original_raw_text=segs[4]["original_raw_text"], corrected_text=segs[4]["original_raw_text"])),
                json.loads(make_valid_segment_json(segment_id=4, original_raw_text=segs[4]["original_raw_text"], corrected_text="duplicate")),
                json.loads(make_valid_segment_json(segment_id=5, original_raw_text="TAMPERED TEXT", corrected_text="TAMPERED TEXT")),
                json.loads(make_valid_segment_json(segment_id=6, original_raw_text=segs[6]["original_raw_text"], corrected_text=segs[6]["original_raw_text"])),
                json.loads(make_valid_segment_json(segment_id=99, original_raw_text="ghost", corrected_text="ghost")),
            ]
            return json.dumps({"segments": returned}, ensure_ascii=False)

        cur = payload["current_segment"]
        sid = int(cur["segment_id"])
        isolated_segment_ids.append(sid)
        return make_valid_segment_json(
            segment_id=sid,
            original_raw_text=str(cur["original_raw_text"]),
            corrected_text=str(cur["original_raw_text"]),
        )

    output = run_transcript_correction(
        context_input,
        model_name="gemini-3-flash-preview",
        llm_caller=flawed_batch_then_single_llm,
        batch_size=7,
    )

    # Batch ran once (valid segments 0,1,3,6 preserved); only failing/missing/dup segments 2,4,5 retried individually
    assert batch_calls == 1
    assert isolated_segment_ids == [2, 4, 5]
    assert [s.segment_id for s in output.segments] == [0, 1, 2, 3, 4, 5, 6]
    for idx, seg in enumerate(output.segments):
        assert seg.original_raw_text == f"कदम {idx} की सामग्री पैन में डालें।"
