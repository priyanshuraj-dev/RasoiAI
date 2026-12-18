"""Regression tests for general-purpose recipe quality fixes across recipes, languages, and contexts."""

from __future__ import annotations

import json
from typing import Any

from app.core.config import Settings
from app.schemas.visual_analysis import VisualAnalysisResult, VisualObservation
from app.services.fusion_service import RecipeFusionService, _assess_quantity_comparison
from app.services.ingredient_normalization import (
    can_merge_cross_lingual_entities,
    choose_preferred_canonical_name,
    parse_ingredient_name,
)
from app.services.pipeline_service import _derive_recipe_title
from app.services.structured_recipe_service import StructuredRecipeService

JOB_ID = "99999999-aaaa-4bbb-8ccc-dddddddddddd"


def _settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[arg-type]
        aws_access_key_id="test-key",
        aws_secret_access_key="test-secret",
        aws_region="ap-south-1",
        s3_bucket_name="andaaz-se-test-bucket",
        gemini_api_key="test-gemini-key",
        gemini_model="gemini-3-flash-preview",
    )


def test_derive_recipe_title_strips_domains_resolutions_and_collapses_spaces() -> None:
    assert (
        _derive_recipe_title("vidssave.com सबसे आसान समोसे की रेसिपी   Samosa Recipe   480P.mp4")
        == "सबसे आसान समोसे की रेसिपी Samosa Recipe"
    )
    assert _derive_recipe_title("y2mate.com - Crispy_Masala_Dosa_1080p.mp4") == "Crispy Masala Dosa"
    assert _derive_recipe_title("vidssave_com_Tofu_Masala_480P.mp4") == "Tofu Masala"
    assert _derive_recipe_title("vidssave.com_480p.mp4") == "Untitled Cooking Recipe"
    assert _derive_recipe_title("video_clip.mp4", explicit_title="  Kadhi Pakora  ") == "Kadhi Pakora"


def test_dictionary_free_cross_script_resolution_and_false_merge_guards() -> None:
    # Unseen Hindi/Hinglish terms NOT in _GENERAL_CULINARY_EQUIVALENTS resolve via algorithmic transliteration.
    amchur_hi = parse_ingredient_name("अमचूर")
    amchur_en = parse_ingredient_name("Amchoor")
    assert amchur_hi.base_name == "अमचूर"  # Original Devanagari display preserved if used alone
    assert can_merge_cross_lingual_entities(amchur_hi, amchur_en) is True
    assert choose_preferred_canonical_name(amchur_hi, amchur_en) == "Amchoor"

    chaat_hi = parse_ingredient_name("चाट मसाला")
    chaat_en = parse_ingredient_name("Chaat Masala")
    assert can_merge_cross_lingual_entities(chaat_hi, chaat_en) is True

    soya_hi = parse_ingredient_name("सोया चंक्स")
    soya_en = parse_ingredient_name("Soya Chunks")
    assert can_merge_cross_lingual_entities(soya_hi, soya_en) is True

    # Bilingual slash transliteration resolves to single non-ambiguous identity
    slash_bi = parse_ingredient_name("Amchur / अमचूर")
    assert slash_bi.is_ambiguous is False

    # Bilingual culinary pair Maida <-> All Purpose Flour merges cleanly
    assert can_merge_cross_lingual_entities(
        parse_ingredient_name("Maida"), parse_ingredient_name("All Purpose Flour")
    )

    # Strict guards prevent false merges across distinct modifiers/forms
    assert not can_merge_cross_lingual_entities(
        parse_ingredient_name("Black Salt"), parse_ingredient_name("Salt")
    )
    assert not can_merge_cross_lingual_entities(
        parse_ingredient_name("काला नमक"), parse_ingredient_name("नमक")
    )
    assert not can_merge_cross_lingual_entities(
        parse_ingredient_name("Chili"), parse_ingredient_name("Chili Powder")
    )
    assert not can_merge_cross_lingual_entities(
        parse_ingredient_name("Sweet Potato"), parse_ingredient_name("Potato")
    )
    assert not can_merge_cross_lingual_entities(
        parse_ingredient_name("Paneer or Tofu"), parse_ingredient_name("Paneer")
    )


def test_quantity_equivalence_vs_informal_uncertainty_vs_genuine_conflict() -> None:
    # Exact equivalents (including fractions, metric conversions, standard Hindi teaspoon)
    assert _assess_quantity_comparison("1/2", "cup", 0.5, "cups") == "exact_match"
    assert _assess_quantity_comparison(500, "g", 0.5, "kg") == "exact_match"
    assert _assess_quantity_comparison(1000, "ml", 1, "litre") == "exact_match"
    assert _assess_quantity_comparison(1, "छोटा चम्मच", 1, "tsp") == "exact_match"

    # Informal spoon/vessel vs standard unit with matching count -> uncertain equivalence, NOT silent exact match
    assert _assess_quantity_comparison(1, "small spoon", 1, "tsp") == "uncertain_unit_equivalence"
    assert _assess_quantity_comparison(1, "katori", 1, "cup") == "uncertain_unit_equivalence"

    # Genuine numeric or standard-unit disagreements remain conflicts
    assert _assess_quantity_comparison(1, "tsp", 1, "tbsp") == "conflict"
    assert _assess_quantity_comparison(2, "cups", 1, "cups") == "conflict"
    assert _assess_quantity_comparison(100, "g", 1, "cup") == "conflict"


def test_arbitrary_pastry_recipe_fixes_all_five_issues_end_to_end() -> None:
    """Test unrelated savory stuffed pastry pipeline covering intro previews, Maida/APF merge,
    informal spoon vs tsp uncertainty, multi-stage Salt quantities, and prepared mixture separation."""
    transcript_data = {
        "job_id": JOB_ID,
        "recipe_title": "Crispy Herb Kachori",
        "segments": [
            {
                "segment_id": 0,
                "start": 0.0,
                "end": 18.0,
                "original_raw_text": "आज हम बनाएंगे क्रिस्पी कचौरी।",
                "corrected_text": "आज हम बनाएंगे क्रिस्पी कचौरी।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            },
            {
                "segment_id": 1,
                "start": 20.0,
                "end": 55.0,
                "original_raw_text": "उबले आलू मैश करें और स्वाद अनुसार नमक व 1 छोटा चम्मच गरम मसाला डालें।",
                "corrected_text": "उबले आलू मैश करें और स्वाद अनुसार नमक व 1 छोटा चम्मच गरम मसाला डालें।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            },
            {
                "segment_id": 2,
                "start": 56.0,
                "end": 110.0,
                "original_raw_text": "मैदा में 1 छोटा चम्मच नमक डालकर आटा गूंथ लें।",
                "corrected_text": "मैदा में 1 छोटा चम्मच नमक डालकर आटा गूंथ लें।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            },
            {
                "segment_id": 3,
                "start": 112.0,
                "end": 150.0,
                "original_raw_text": "कचौरी भरकर सुनहरा तल लें।",
                "corrected_text": "कचौरी भरकर सुनहरा तल लें।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            },
        ],
    }

    draft_data = {
        "recipe_title": "Crispy Herb Kachori",
        "description": "Audio recipe draft.",
        "servings": None,
        "preparation_time_minutes": None,
        "cooking_time_minutes": None,
        "ingredients": [
            {
                "name": "Potato",
                "quantity": 4,
                "unit": None,
                "preparation": "boiled",
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            },
            {
                "name": "Garam Masala Powder",
                "quantity": 1,
                "unit": "small spoon",
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            },
            {
                "name": "Salt",
                "quantity": "to taste",
                "unit": None,
                "preparation": "for stuffing",
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            },
            {
                "name": "Salt",
                "quantity": 1,
                "unit": "small spoon",
                "preparation": "for dough",
                "confidence": "high",
                "source_segment_ids": [2],
                "needs_verification": False,
            },
            {
                "name": "Maida",
                "quantity": None,
                "unit": None,
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [2],
                "needs_verification": False,
            },
        ],
        "instructions": [
            {
                "step_number": 1,
                "instruction": "Mash boiled potatoes and add salt to taste with 1 small spoon garam masala powder.",
                "start_timestamp": 20.0,
                "end_timestamp": 55.0,
                "ingredients_used": ["Potato", "Salt", "Garam Masala Powder"],
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            },
            {
                "step_number": 2,
                "instruction": "Knead maida with 1 small spoon salt into a firm dough.",
                "start_timestamp": 56.0,
                "end_timestamp": 110.0,
                "ingredients_used": ["Maida", "Salt"],
                "confidence": "high",
                "source_segment_ids": [2],
                "needs_verification": False,
            },
            {
                "step_number": 3,
                "instruction": "Fill the dough with potato mixture and fry until golden brown.",
                "start_timestamp": 112.0,
                "end_timestamp": 150.0,
                "ingredients_used": [],
                "confidence": "high",
                "source_segment_ids": [3],
                "needs_verification": False,
            },
        ],
        "visual_checkpoints": [],
        "missing_information": [],
        "uncertain_information": [],
        "completeness_status": "partial",
        "verification_status": "partially_verified",
    }

    visual = VisualAnalysisResult(
        job_id=JOB_ID,
        frames_prefix=f"processed/{JOB_ID}/frames/",
        extraction_start_seconds=0.0,
        extraction_end_seconds=180.0,
        total_manifest_frames=6,
        analyzed_frame_count=6,
        observations=[
            # Intro teaser folding dough BEFORE first spoken cooking instruction at 20.0s
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000000",
                    "timestamp_seconds": 0.0,
                    "observation_type": "action",
                    "description": "Folding dough into a triangular shape.",
                    "confidence": "high",
                    "evidence_source": "visual_object",
                    "needs_verification": False,
                }
            ),
            # Intro finished-dish preview shot
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000010",
                    "timestamp_seconds": 10.0,
                    "observation_type": "cooking_state",
                    "description": "Final presentation of golden-brown kachoris served with green chutney.",
                    "confidence": "high",
                    "evidence_source": "visual_object",
                    "needs_verification": False,
                }
            ),
            # Visual text overlay for All Purpose Flour (must merge with audio Maida!)
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000060",
                    "timestamp_seconds": 60.0,
                    "observation_type": "ingredient",
                    "description": "Text overlay reading 'All Purpose Flour - 1.5 cups'.",
                    "ingredient_name": "All Purpose Flour",
                    "quantity": 1.5,
                    "unit": "cups",
                    "visible_text": "All Purpose Flour - 1.5 cups",
                    "confidence": "high",
                    "evidence_source": "text_overlay",
                    "needs_verification": False,
                }
            ),
            # Visual text overlay 1 tsp vs audio 1 small spoon -> uncertain equivalence, NOT destructive conflict
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000045",
                    "timestamp_seconds": 45.0,
                    "observation_type": "ingredient",
                    "description": "Text overlay reading 'Garam Masala Powder - 1 tsp'.",
                    "ingredient_name": "Garam Masala Powder",
                    "quantity": 1,
                    "unit": "tsp",
                    "visible_text": "Garam Masala Powder - 1 tsp",
                    "confidence": "high",
                    "evidence_source": "text_overlay",
                    "needs_verification": False,
                }
            ),
            # Prepared mixture / dough visual states with qualitative vessel notes (must NOT pollute raw ingredients)
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000050",
                    "timestamp_seconds": 50.0,
                    "observation_type": "ingredient",
                    "description": "Mashed potato aloo masala stuffing in a glass bowl.",
                    "ingredient_name": "Aloo Masala",
                    "quantity": "a bowl full",
                    "confidence": "high",
                    "evidence_source": "visual_object",
                    "needs_verification": False,
                }
            ),
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000105",
                    "timestamp_seconds": 105.0,
                    "observation_type": "ingredient",
                    "description": "Kneaded smooth dough ball.",
                    "ingredient_name": "Dough",
                    "quantity": "a small ball",
                    "confidence": "high",
                    "evidence_source": "visual_object",
                    "needs_verification": False,
                }
            ),
            # Uncorroborated single-frame closing plating shot (not spoken in audio)
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000170",
                    "timestamp_seconds": 170.0,
                    "observation_type": "cooking_state",
                    "description": "Serve the hot kachoris on a plate with chutney.",
                    "confidence": "high",
                    "evidence_source": "visual_object",
                    "needs_verification": False,
                }
            ),
        ],
        unresolved_observations=[],
        model_used="gemini-3-flash-preview",
    )

    fusion = RecipeFusionService().fuse_data(
        transcript_data=transcript_data,
        recipe_draft_data=draft_data,
        visual_observations_data=visual.model_dump(mode="json"),
    )

    # 1. Maida & All Purpose Flour resolved into one entity with 1.5 cups + both original names
    flour_matches = [
        i
        for i in fusion.ingredients
        if any(n.lower() in {"maida", "all purpose flour"} for n in [i.canonical_name, *i.original_names])
    ]
    assert len(flour_matches) == 1
    flour = flour_matches[0]
    assert flour.quantity == 1.5
    assert flour.unit == "cups"
    assert "Maida" in flour.original_names and "All Purpose Flour" in flour.original_names

    # 2. Garam Masala 1 small spoon vs 1 tsp preserved with uncertainty (NOT hard conflict!)
    assert fusion.conflicts == []
    garam = next(i for i in fusion.ingredients if i.canonical_name == "Garam Masala Powder")
    assert garam.evidence_status != "conflicting"
    assert garam.quantity is None
    assert garam.quantity_note is not None
    assert "1 small spoon" in garam.quantity_note and "1 tsp" in garam.quantity_note
    assert garam.needs_manual_review is True

    # 3. Run deterministic preparation & single mocked recipe synthesis
    def fake_llm(_sys: str, user_prompt: str) -> str:
        payload = json.loads(user_prompt.split("PREPARED_EVIDENCE:\n", 1)[1])
        anchors = payload["event_anchors_chronological"]
        return json.dumps(
            {
                "recipe_title": "Crispy Herb Kachori",
                "description": "Crispy stuffed pastries with spiced potato filling.",
                "numbered_instructions": [
                    {
                        "anchor_id": anchor["anchor_id"],
                        "step_number": idx,
                        "instruction": f"Step {idx}: {anchor['raw_summary']}",
                        "stage": anchor["stage"],
                        "ingredients_used": anchor["ingredients_used"],
                        "intermediate_mixtures_used": anchor["intermediate_mixtures_used"],
                    }
                    for idx, anchor in enumerate(anchors, start=1)
                ],
                "visual_checkpoints": [],
                "missing_information": [],
                "additional_uncertainty_notes": [],
            }
        )

    service = StructuredRecipeService(app_settings=_settings(), llm_caller=fake_llm)
    prepared = service.prepare_evidence(fusion, recipe_title="Crispy Herb Kachori")
    recipe = service.generate_recipe(fusion, recipe_title="Crispy Herb Kachori")

    # 4. Instruction classification: intro frames (0s, 10s) and uncorroborated single serving frame (170s) excluded!
    assert len(recipe.numbered_instructions) == 3
    assert recipe.numbered_instructions[0].timestamp_start == 20.0
    assert len(prepared.excluded_event_ids) == 3

    # 5. Salt preserves BOTH distinct stage quantities/notes cleanly!
    salt = next(i for i in recipe.ingredients if i.name == "Salt")
    assert len(salt.forms) == 2
    stuffing_form = next(f for f in salt.forms if "stuffing" in (f.form or ""))
    dough_form = next(f for f in salt.forms if "dough" in (f.form or ""))
    assert stuffing_form.quantity is None and stuffing_form.quantity_note == "to taste"
    assert dough_form.quantity == 1 and dough_form.unit == "small spoon"

    # 6. Intermediate mixtures separated cleanly with constituents resolved across Hindi/English
    raw_ing_names = {i.name for i in recipe.ingredients}
    mixture_names = {m.name for m in recipe.intermediate_mixtures}
    assert "Aloo Masala" not in raw_ing_names and "Aloo Masala" in mixture_names
    assert "Dough" not in raw_ing_names and "Dough" in mixture_names
    aloo_mix = next(m for m in recipe.intermediate_mixtures if m.name == "Aloo Masala")
    assert "Potato" in aloo_mix.constituent_ingredients
    assert "a bowl full" in aloo_mix.preparation_stage


def test_audio_backed_serving_and_unseen_bilingual_stir_fry_preserved() -> None:
    """Ensure unrelated South-Indian/fusion recipe preserves genuine audio serving & dictionary-free Hindi<->Hinglish matching."""
    transcript_data = {
        "job_id": JOB_ID,
        "recipe_title": "Moong Stir Fry",
        "segments": [
            {
                "segment_id": 0,
                "start": 5.0,
                "end": 30.0,
                "original_raw_text": "कड़ी पत्ता और अमचूर डालें।",
                "corrected_text": "कड़ी पत्ता और अमचूर डालें।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            },
            {
                "segment_id": 1,
                "start": 32.0,
                "end": 48.0,
                "original_raw_text": "गरमा गरम सर्व करें।",
                "corrected_text": "गरमा गरम सर्व करें।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            },
        ],
    }
    draft_data = {
        "recipe_title": "Moong Stir Fry",
        "description": "Quick tempered stir fry.",
        "servings": None,
        "preparation_time_minutes": None,
        "cooking_time_minutes": None,
        "ingredients": [
            {
                "name": "अमचूर",
                "quantity": 0.5,
                "unit": "tsp",
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [0],
                "needs_verification": False,
            },
            {
                "name": "कड़ी पत्ता",
                "quantity": None,
                "unit": None,
                "preparation": "fresh",
                "confidence": "high",
                "source_segment_ids": [0],
                "needs_verification": False,
            },
        ],
        "instructions": [
            {
                "step_number": 1,
                "instruction": "Temper with curry leaves and dry mango powder.",
                "start_timestamp": 5.0,
                "end_timestamp": 30.0,
                "ingredients_used": ["कड़ी पत्ता", "अमचूर"],
                "confidence": "high",
                "source_segment_ids": [0],
                "needs_verification": False,
            },
            {
                "step_number": 2,
                "instruction": "Serve hot in a bowl.",
                "start_timestamp": 32.0,
                "end_timestamp": 48.0,
                "ingredients_used": [],
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            },
        ],
        "visual_checkpoints": [],
        "missing_information": [],
        "uncertain_information": [],
        "completeness_status": "partial",
        "verification_status": "partially_verified",
    }
    visual = VisualAnalysisResult(
        job_id=JOB_ID,
        frames_prefix=f"processed/{JOB_ID}/frames/",
        extraction_start_seconds=0.0,
        extraction_end_seconds=50.0,
        total_manifest_frames=2,
        analyzed_frame_count=2,
        observations=[
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000015",
                    "timestamp_seconds": 15.0,
                    "observation_type": "ingredient",
                    "description": "Overlay reading 'Amchoor - 1/2 tsp'.",
                    "ingredient_name": "Amchoor",
                    "quantity": "1/2",
                    "unit": "tsp",
                    "visible_text": "Amchoor - 1/2 tsp",
                    "confidence": "high",
                    "evidence_source": "text_overlay",
                    "needs_verification": False,
                }
            ),
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000020",
                    "timestamp_seconds": 20.0,
                    "observation_type": "ingredient",
                    "description": "Bowl of Kadi Patta leaves.",
                    "ingredient_name": "Kadi Patta",
                    "confidence": "high",
                    "evidence_source": "visual_object",
                    "needs_verification": False,
                }
            ),
        ],
        unresolved_observations=[],
        model_used="gemini-3-flash-preview",
    )

    fusion = RecipeFusionService().fuse_data(
        transcript_data=transcript_data,
        recipe_draft_data=draft_data,
        visual_observations_data=visual.model_dump(mode="json"),
    )

    # Unseen Hindi <-> Hinglish pairs merged cleanly & 0.5 vs 1/2 agreed!
    assert len(fusion.ingredients) == 2
    amchoor = next(i for i in fusion.ingredients if i.canonical_name == "Amchoor")
    assert amchoor.quantity == "1/2"
    assert amchoor.unit == "tsp"
    assert "अमचूर" in amchoor.original_names and "Amchoor" in amchoor.original_names
    assert fusion.conflicts == []

    # Audio-supported serving instruction preserved
    def fake_llm(_sys: str, user_prompt: str) -> str:
        payload = json.loads(user_prompt.split("PREPARED_EVIDENCE:\n", 1)[1])
        anchors = payload["event_anchors_chronological"]
        return json.dumps(
            {
                "recipe_title": "Moong Stir Fry",
                "description": "Tempered lentil stir fry.",
                "numbered_instructions": [
                    {
                        "anchor_id": a["anchor_id"],
                        "step_number": idx,
                        "instruction": a["raw_summary"],
                        "stage": a["stage"],
                        "ingredients_used": a["ingredients_used"],
                        "intermediate_mixtures_used": a["intermediate_mixtures_used"],
                    }
                    for idx, a in enumerate(anchors, start=1)
                ],
                "visual_checkpoints": [],
                "missing_information": [],
                "additional_uncertainty_notes": [],
            }
        )

    recipe = StructuredRecipeService(app_settings=_settings(), llm_caller=fake_llm).generate_recipe(
        fusion, recipe_title="Moong Stir Fry"
    )
    assert len(recipe.numbered_instructions) == 2
    assert recipe.numbered_instructions[1].stage == "serving"
