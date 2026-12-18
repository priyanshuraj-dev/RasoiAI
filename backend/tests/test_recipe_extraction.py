import json
from pathlib import Path

from app.services.recipe_extraction_service import (
    DEFAULT_PARTIAL_TRANSCRIPT_NOTE,
    RecipeExtractionService,
    validate_and_enforce_recipe_safeguards,
)


def make_sample_transcript_v2() -> dict[str, object]:
    return {
        "job_id": "c8f8835e-3333-493b-91e1-fa51f8c28723",
        "recipe_title": "Paneer Lababdar",
        "model_used": "gemini-3-flash-preview",
        "segments": [
            {
                "segment_id": 0,
                "start": 0.031,
                "end": 29.073,
                "original_raw_text": "नमस्कार। आज हम बनाएंगे पनीर लवाबदार।",
                "corrected_text": "नमस्कार। आज हम बनाएंगे पनीर लवाबदार।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": True,
            },
            {
                "segment_id": 1,
                "start": 33.19,
                "end": 56.343,
                "original_raw_text": "पैन में ताल देंगे एक टेबली स्पून आय। गरम तेल में हम एक छोटी चमबच चीरा डालेंगे।",
                "corrected_text": "पैन में डाल देंगे एक टेबलस्पून ऑयल। गरम तेल में हम एक छोटी चम्मच जीरा डालेंगे।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            },
            {
                "segment_id": 2,
                "start": 56.68,
                "end": 86.6,
                "original_raw_text": "दो चोटे इलाइची और तीन लोग। और हम इसमें डाल रहे हैं दस्त काज।",
                "corrected_text": "दो छोटी इलायची और तीन लौंग। और हम इसमें डाल रहे हैं दस्त काजू।",
                "corrections": [],
                "uncertain_terms": [
                    {
                        "raw_term": "दस्त",
                        "possible_interpretations": ["दस"],
                        "reason": "Phonetic distortion.",
                        "evidence_type": "uncertain",
                        "confidence": "low",
                    }
                ],
                "quantity_changes": [
                    {
                        "original_quantity": "दस्त",
                        "flagged_as_uncertain": True,
                        "possible_interpretations": ["दस"],
                        "reason": "Uncertain quantity.",
                    }
                ],
                "needs_manual_review": True,
            },
            {
                "segment_id": 3,
                "start": 86.718,
                "end": 89.249,
                "original_raw_text": "और ये दो टेबल स्पूल बेच",
                "corrected_text": "और ये दो टेबल स्पून बेच",
                "corrections": [],
                "uncertain_terms": [
                    {
                        "raw_term": "बेच",
                        "possible_interpretations": ["बीज"],
                        "reason": "Truncated ending.",
                        "evidence_type": "uncertain",
                        "confidence": "low",
                    }
                ],
                "quantity_changes": [],
                "needs_manual_review": True,
            },
        ],
    }


def make_valid_recipe_json() -> str:
    return json.dumps(
        {
            "recipe_title": "Paneer Lababdar",
            "description": "Partial draft covering the opening preparation and tempering steps.",
            "servings": None,
            "preparation_time_minutes": None,
            "cooking_time_minutes": None,
            "ingredients": [
                {
                    "name": "Oil",
                    "quantity": 1,
                    "unit": "tablespoon",
                    "preparation": None,
                    "confidence": "high",
                    "source_segment_ids": [1],
                    "needs_verification": False,
                },
                {
                    "name": "Cumin (Jeera)",
                    "quantity": 1,
                    "unit": "teaspoon",
                    "preparation": None,
                    "confidence": "high",
                    "source_segment_ids": [1],
                    "needs_verification": False,
                },
                {
                    "name": "Cashews (Kaju)",
                    "quantity": None,
                    "unit": None,
                    "preparation": None,
                    "confidence": "low",
                    "source_segment_ids": [2],
                    "needs_verification": True,
                },
            ],
            "instructions": [
                {
                    "step_number": 1,
                    "instruction": "Heat 1 tablespoon of oil in a pan and add 1 teaspoon of cumin.",
                    "start_timestamp": 33.19,
                    "end_timestamp": 56.343,
                    "ingredients_used": ["Oil", "Cumin (Jeera)"],
                    "confidence": "high",
                    "source_segment_ids": [1],
                    "needs_verification": False,
                }
            ],
            "visual_checkpoints": [
                {
                    "description": "Adding cumin to hot oil in the pan.",
                    "timestamp": 33.19,
                    "needs_visual_verification": False,
                }
            ],
            "missing_information": ["Remaining video after 90 seconds is not transcribed."],
            "uncertain_information": [],
            "completeness_status": "complete",
            "verification_status": "verified",
        },
        ensure_ascii=False,
    )


def test_valid_recipe_enforces_partial_unverified_and_visual_verification() -> None:
    transcript = make_sample_transcript_v2()
    draft = validate_and_enforce_recipe_safeguards(make_valid_recipe_json(), transcript)

    assert draft.completeness_status == "partial"
    assert draft.verification_status == "unverified"
    assert draft.visual_checkpoints[0].needs_visual_verification is True
    assert len(draft.uncertain_information) >= 2  # surfaces 'बेच' and 'दस्त'


def test_rejects_unsupported_ingredients_and_confirmed_ambiguous_seeds() -> None:
    transcript = make_sample_transcript_v2()

    # 1. Unsupported common ingredient (e.g. butter)
    bad_butter = json.loads(make_valid_recipe_json())
    bad_butter["ingredients"].append(
        {
            "name": "Butter",
            "quantity": 2,
            "unit": "tablespoon",
            "preparation": None,
            "confidence": "high",
            "source_segment_ids": [1],
            "needs_verification": False,
        }
    )
    try:
        validate_and_enforce_recipe_safeguards(json.dumps(bad_butter), transcript)
        raise AssertionError("Expected ValueError for unsupported Butter")
    except ValueError as exc:
        assert "unsupported" in str(exc).lower()

    # 2. Ambiguous 'बेच' / 'seeds' confirmed in ingredients
    bad_seeds = json.loads(make_valid_recipe_json())
    bad_seeds["ingredients"].append(
        {
            "name": "Melon seeds (Magaz)",
            "quantity": 2,
            "unit": "tablespoon",
            "preparation": None,
            "confidence": "medium",
            "source_segment_ids": [3],
            "needs_verification": True,
        }
    )
    try:
        validate_and_enforce_recipe_safeguards(json.dumps(bad_seeds), transcript)
        raise AssertionError("Expected ValueError for speculative melon seeds")
    except ValueError:
        pass


def test_rejects_silent_uncertain_quantity_and_unknown_segment_ids() -> None:
    transcript = make_sample_transcript_v2()

    # 1. Cashew quantity resolved silently to 10
    bad_qty = json.loads(make_valid_recipe_json())
    bad_qty["ingredients"][2]["quantity"] = 10
    try:
        validate_and_enforce_recipe_safeguards(json.dumps(bad_qty), transcript)
        raise AssertionError("Expected ValueError when uncertain cashew quantity is silently resolved")
    except ValueError as exc:
        assert "uncertain quantity" in str(exc).lower()

    # 2. Unknown source_segment_ids
    bad_seg = json.loads(make_valid_recipe_json())
    bad_seg["instructions"][0]["source_segment_ids"] = [99]
    try:
        validate_and_enforce_recipe_safeguards(json.dumps(bad_seg), transcript)
        raise AssertionError("Expected ValueError for unknown segment ID")
    except ValueError as exc:
        assert "unknown segment" in str(exc).lower()

    # 3. Fabricated timestamp outside referenced segment bounds
    bad_ts = json.loads(make_valid_recipe_json())
    bad_ts["instructions"][0]["end_timestamp"] = 250.0
    try:
        validate_and_enforce_recipe_safeguards(json.dumps(bad_ts), transcript)
        raise AssertionError("Expected ValueError for out-of-range timestamp")
    except ValueError as exc:
        assert "outside source segments" in str(exc).lower()


def test_service_retries_malformed_responses_up_to_two_times(tmp_path: Path) -> None:
    transcript = make_sample_transcript_v2()
    input_path = tmp_path / "input.json"
    output_path = tmp_path / "output.json"
    input_path.write_text(json.dumps(transcript), encoding="utf-8")

    attempts = 0

    def flaky_llm(_: str, __: str) -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return "{broken json"
        if attempts == 2:
            # Missing required fields
            return json.dumps({"recipe_title": "Paneer Lababdar"})
        return make_valid_recipe_json()

    service = RecipeExtractionService(llm_caller=flaky_llm)
    draft = service.extract_recipe_from_file(input_path, output_path)

    assert attempts == 3
    assert output_path.exists()
    assert draft.recipe_title == "Paneer Lababdar"
    assert draft.completeness_status == "partial"

    # Exhausting all 3 attempts raises RuntimeError
    failing_service = RecipeExtractionService(llm_caller=lambda _, __: "not json")
    try:
        failing_service.extract_recipe(transcript, max_retries=2)
        raise AssertionError("Expected RuntimeError after 3 failed attempts")
    except RuntimeError as exc:
        assert "3 attempts" in str(exc)


def test_full_duration_extraction_combines_90s_draft_preserves_spoken_distinction_and_allows_hindi_terms() -> None:
    full_transcript = make_sample_transcript_v2()
    full_transcript["segments"].extend(  # type: ignore[union-attr]
        [
            {
                "segment_id": 4,
                "start": 86.718,
                "end": 111.794,
                "original_raw_text": "अर ये 2 तेबल स्पूल बीज खरबुजे के या तर्बुजे के ले सकते हैं।",
                "corrected_text": "और ये 2 टेबलस्पून बीज खरबूजे के या तरबूजे के ले सकते हैं।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": True,
            },
            {
                "segment_id": 6,
                "start": 144.869,
                "end": 171.194,
                "original_raw_text": "इस में हम 2 टेबली स्मून बटर डाल देंगे",
                "corrected_text": "इसमें हम 2 टेबलस्पून बटर डाल देंगे।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": True,
            },
        ]
    )

    existing_90s = {
        "recipe_title": "Paneer Lababdar",
        "description": "Opening 90s prep.",
        "servings": None,
        "preparation_time_minutes": None,
        "cooking_time_minutes": None,
        "ingredients": [
            {
                "name": "Oil",
                "quantity": 1,
                "unit": "tablespoon",
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            }
        ],
        "instructions": [
            {
                "step_number": 1,
                "instruction": "Heat 1 tablespoon of oil in a pan.",
                "start_timestamp": 33.19,
                "end_timestamp": 56.343,
                "ingredients_used": ["Oil"],
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            }
        ],
        "visual_checkpoints": [],
        "missing_information": ["Remaining audio missing."],
        "uncertain_information": [],
        "completeness_status": "partial",
        "verification_status": "unverified",
    }

    combined_llm_response = json.dumps(
        {
            "recipe_title": "Paneer Lababdar",
            "description": "Full audio draft.",
            "servings": None,
            "preparation_time_minutes": None,
            "cooking_time_minutes": None,
            "ingredients": [
                {
                    "name": "Oil",
                    "quantity": 1,
                    "unit": "tablespoon",
                    "preparation": None,
                    "confidence": "high",
                    "source_segment_ids": [1],
                    "needs_verification": False,
                    "attestation_type": "spoken_and_added",
                },
                {
                    "name": "Melon Seeds (or Watermelon Seeds alternative)",
                    "quantity": 2,
                    "unit": "tablespoon",
                    "preparation": None,
                    "confidence": "medium",
                    "source_segment_ids": [4],
                    "needs_verification": True,
                    "attestation_type": "spoken_optional_or_alternative",
                },
                {
                    "name": "Butter",
                    "quantity": 2,
                    "unit": "tablespoon",
                    "preparation": None,
                    "confidence": "high",
                    "source_segment_ids": [6],
                    "needs_verification": True,
                    "attestation_type": "spoken_and_added",
                },
            ],
            "instructions": [
                {
                    "step_number": 1,
                    "instruction": "Heat 1 tablespoon of oil in a pan.",
                    "start_timestamp": 33.19,
                    "end_timestamp": 56.343,
                    "ingredients_used": ["Oil"],
                    "confidence": "high",
                    "source_segment_ids": [1],
                    "needs_verification": False,
                },
                {
                    "step_number": 2,
                    "instruction": "Add 2 tablespoons of melon seeds or watermelon seeds.",
                    "start_timestamp": 86.718,
                    "end_timestamp": 111.794,
                    "ingredients_used": ["Melon Seeds (or Watermelon Seeds alternative)"],
                    "confidence": "medium",
                    "source_segment_ids": [4],
                    "needs_verification": True,
                },
                {
                    "step_number": 3,
                    "instruction": "Add 2 tablespoons of butter to the reheated pan.",
                    "start_timestamp": 144.869,
                    "end_timestamp": 171.194,
                    "ingredients_used": ["Butter"],
                    "confidence": "high",
                    "source_segment_ids": [6],
                    "needs_verification": False,
                },
            ],
            "visual_checkpoints": [
                {
                    "description": "Butter melting in reheated pan.",
                    "timestamp": 144.869,
                    "needs_visual_verification": False,
                }
            ],
            "missing_information": ["Segment 1 cuts off before cinnamon."],
            "uncertain_information": [],
            "completeness_status": "partial",
            "verification_status": "verified",
            "spoken_only_not_added": ["Serving suggestions (chapati, paratha, naan, rice)"],
            "visually_displayed_only_notes": [],
        },
        ensure_ascii=False,
    )

    service = RecipeExtractionService(llm_caller=lambda _, __: combined_llm_response)
    draft = service.extract_full_recipe_draft(
        existing_draft_data=existing_90s,
        full_transcript_data=full_transcript,
    )
    assert draft.verification_status == "unverified"
    assert draft.visual_checkpoints[0].needs_visual_verification is True
    assert draft.ingredients[2].name == "Butter"
    assert draft.ingredients[1].attestation_type == "spoken_optional_or_alternative"
    assert draft.spoken_only_not_added == ["Serving suggestions (chapati, paratha, naan, rice)"]

    # Unspoken ingredient (onion) is still blocked even in full_duration_mode
    bad_onion = json.loads(combined_llm_response)
    bad_onion["ingredients"].append(
        {
            "name": "Onion",
            "quantity": 1,
            "unit": None,
            "preparation": "chopped",
            "confidence": "high",
            "source_segment_ids": [6],
            "needs_verification": False,
        }
    )
    try:
        RecipeExtractionService(llm_caller=lambda _, __: json.dumps(bad_onion)).extract_full_recipe_draft(
            existing_draft_data=existing_90s,
            full_transcript_data=full_transcript,
        )
        raise AssertionError("Expected RuntimeError for unspoken Onion")
    except RuntimeError as exc:
        assert "unsupported" in str(exc).lower()


def _make_hindi_full_transcript() -> dict[str, object]:
    return {
        "job_id": "full-hindi-job-1",
        "recipe_title": "Paneer Lababdar",
        "model_used": "gemini-3-flash-preview",
        "segments": [
            {
                "segment_id": 0,
                "start": 33.19,
                "end": 56.343,
                "original_raw_text": "पैन में 1 टेबलस्पून तेल डालें।",
                "corrected_text": "पैन में 1 टेबलस्पून तेल डालें।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            },
            {
                "segment_id": 1,
                "start": 86.718,
                "end": 111.794,
                "original_raw_text": "2 टेबलस्पून खरबूजे के या तरबूजे के बीज डालें।",
                "corrected_text": "2 टेबलस्पून खरबूजे के या तरबूजे के बीज डालें।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            },
            {
                "segment_id": 2,
                "start": 144.869,
                "end": 287.53,
                "original_raw_text": "2 टेबलस्पून बटर, कसूरी मेथी, हल्दी, मलाई, नमक, धनिया और शुगर डालें।",
                "corrected_text": "2 टेबलस्पून बटर, कसूरी मेथी, हल्दी, मलाई, नमक, धनिया और शुगर डालें।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            },
        ],
    }


def _make_hindi_backed_english_draft_json() -> dict[str, object]:
    return {
        "recipe_title": "Paneer Lababdar",
        "description": "Full-duration audio recipe extracted from Hindi speech.",
        "servings": None,
        "preparation_time_minutes": None,
        "cooking_time_minutes": None,
        "ingredients": [
            {"name": "Melon Seeds", "quantity": 2, "unit": "tbsp", "preparation": None, "confidence": "high", "source_segment_ids": [1], "needs_verification": True},
            {"name": "Butter", "quantity": 2, "unit": "tbsp", "preparation": None, "confidence": "high", "source_segment_ids": [2], "needs_verification": False},
            {"name": "Kasuri Methi", "quantity": None, "unit": None, "preparation": None, "confidence": "high", "source_segment_ids": [2], "needs_verification": False},
            {"name": "Turmeric Powder", "quantity": None, "unit": None, "preparation": None, "confidence": "high", "source_segment_ids": [2], "needs_verification": False},
            {"name": "Cream", "quantity": None, "unit": None, "preparation": None, "confidence": "high", "source_segment_ids": [2], "needs_verification": False},
            {"name": "Salt", "quantity": None, "unit": None, "preparation": None, "confidence": "high", "source_segment_ids": [2], "needs_verification": False},
            {"name": "Coriander", "quantity": None, "unit": None, "preparation": None, "confidence": "high", "source_segment_ids": [2], "needs_verification": False},
            {"name": "Sugar", "quantity": None, "unit": None, "preparation": None, "confidence": "high", "source_segment_ids": [2], "needs_verification": False},
        ],
        "instructions": [
            {
                "step_number": 1,
                "instruction": "Add butter, kasuri methi, turmeric, cream, salt, coriander, and sugar.",
                "start_timestamp": 144.869,
                "end_timestamp": 287.53,
                "ingredients_used": ["Butter", "Kasuri Methi", "Turmeric Powder", "Cream", "Salt", "Coriander", "Sugar"],
                "confidence": "high",
                "source_segment_ids": [2],
                "needs_verification": False,
            }
        ],
        "visual_checkpoints": [],
        "missing_information": ["Audio speech does not state exact total servings."],
        "uncertain_information": [],
        "completeness_status": "partial",
        "verification_status": "unverified",
    }


def test_hindi_evidence_allows_english_ingredients_and_blocks_unsupported() -> None:
    transcript = _make_hindi_full_transcript()
    draft_payload = _make_hindi_backed_english_draft_json()

    # Bilingual Devanagari evidence should allow corresponding English ingredient names even when full_duration_mode=False
    draft_default = validate_and_enforce_recipe_safeguards(
        json.dumps(draft_payload),
        transcript,
        full_duration_mode=False,
    )
    assert [i.name for i in draft_default.ingredients] == [
        "Melon Seeds",
        "Butter",
        "Kasuri Methi",
        "Turmeric Powder",
        "Cream",
        "Salt",
        "Coriander",
        "Sugar",
    ]

    # Unsupported onion and garlic must still be rejected in both modes
    for unspoken in ("Onion", "Garlic"):
        bad_payload = json.loads(json.dumps(draft_payload))
        bad_payload["ingredients"].append(
            {
                "name": unspoken,
                "quantity": 1,
                "unit": None,
                "preparation": "chopped",
                "confidence": "high",
                "source_segment_ids": [2],
                "needs_verification": False,
            }
        )
        try:
            validate_and_enforce_recipe_safeguards(
                json.dumps(bad_payload),
                transcript,
                full_duration_mode=True,
            )
            raise AssertionError(f"Expected ValueError for unsupported {unspoken}")
        except ValueError as exc:
            assert "unsupported" in str(exc).lower()


def test_extract_recipe_preserves_0_90s_note_and_omits_it_in_full_duration_mode() -> None:
    partial_transcript = make_sample_transcript_v2()
    no_note_reply = json.loads(make_valid_recipe_json())
    no_note_reply["missing_information"] = ["Servings not mentioned."]

    draft_0_90 = RecipeExtractionService(
        llm_caller=lambda _, __: json.dumps(no_note_reply)
    ).extract_recipe(partial_transcript)
    assert draft_0_90.completeness_status == "partial"
    assert DEFAULT_PARTIAL_TRANSCRIPT_NOTE in draft_0_90.missing_information

    full_transcript = _make_hindi_full_transcript()
    captured_prompts: list[str] = []

    def full_caller(_sys: str, user_prompt: str) -> str:
        captured_prompts.append(user_prompt)
        return json.dumps(_make_hindi_backed_english_draft_json())

    draft_full = RecipeExtractionService(llm_caller=full_caller).extract_recipe(
        full_transcript,
        full_duration_mode=True,
    )
    assert len(captured_prompts) == 1
    assert "full-duration audio" in captured_prompts[0].lower()
    assert draft_full.verification_status == "unverified"
    assert all("first 90 seconds" not in note.lower() for note in draft_full.missing_information)
    assert DEFAULT_PARTIAL_TRANSCRIPT_NOTE not in draft_full.missing_information

    # Unrelated seed spice ("Cumin Seeds") on a clean segment is never falsely blocked by 'बेच' elsewhere
    bech_transcript = make_sample_transcript_v2()
    bech_draft = json.loads(make_valid_recipe_json())
    bech_draft["ingredients"][1]["name"] = "Cumin Seeds"
    validated_cumin = validate_and_enforce_recipe_safeguards(json.dumps(bech_draft), bech_transcript)
    assert validated_cumin.ingredients[1].name == "Cumin Seeds"
