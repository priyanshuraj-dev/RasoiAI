import json
from pathlib import Path

from pydantic import ValidationError

from app.schemas.fusion import EvidenceReference, FusedCookingEvent, FusedIngredient, FusionResult
from app.services.fusion_service import RecipeFusionService, normalize_ingredient_name

JOB_ID = "c8f8835e-3333-493b-91e1-fa51f8c28723"


def _make_transcript(segments: list[dict[str, object]]) -> dict[str, object]:
    return {
        "job_id": JOB_ID,
        "recipe_title": "Test Dish",
        "model_used": "gemini-3-flash-preview",
        "segments": segments,
    }


def _make_recipe_draft(
    *,
    ingredients: list[dict[str, object]],
    instructions: list[dict[str, object]],
    uncertain_information: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "recipe_title": "Test Dish",
        "description": "Audio draft.",
        "servings": None,
        "preparation_time_minutes": None,
        "cooking_time_minutes": None,
        "ingredients": ingredients,
        "instructions": instructions,
        "visual_checkpoints": [],
        "missing_information": ["Partial clip."],
        "uncertain_information": uncertain_information or [],
        "completeness_status": "partial",
        "verification_status": "unverified",
    }


def _make_visual(
    *,
    observations: list[dict[str, object]],
    unresolved: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "job_id": JOB_ID,
        "frames_prefix": f"processed/{JOB_ID}/frames/",
        "extraction_start_seconds": 0.0,
        "extraction_end_seconds": 90.0,
        "total_manifest_frames": 2,
        "analyzed_frame_count": 2,
        "skipped_redundant_frames": [],
        "observations": observations,
        "unresolved_observations": unresolved or [],
        "model_used": "gemini-3-flash-preview",
    }


def test_hindi_english_normalization() -> None:
    assert normalize_ingredient_name("अदरक") == "Ginger"
    assert normalize_ingredient_name("टमाटर") == "Tomato"
    assert normalize_ingredient_name("काजू") == "Cashews"
    assert normalize_ingredient_name("खरबूज बीज") == "Melon Seeds"
    assert normalize_ingredient_name("Small Cardamom") == "Small Cardamom"
    assert normalize_ingredient_name("छोटी इलायची") == "Small Cardamom"
    assert normalize_ingredient_name("Cumin (Jeera)") == "Cumin"


def test_audio_video_agreement_corroborates_with_preserved_provenance() -> None:
    transcript = _make_transcript(
        [
            {
                "segment_id": 1,
                "start": 33.19,
                "end": 56.343,
                "original_raw_text": "पैन में डालेंगे 1 टेबलस्पून आयल।",
                "corrected_text": "पैन में डालेंगे 1 टेबलस्पून ऑयल।",
                "uncertain_terms": [],
                "quantity_changes": [],
            }
        ]
    )
    draft = _make_recipe_draft(
        ingredients=[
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
        instructions=[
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
    )
    visual = _make_visual(
        observations=[
            {
                "frame_id": "frame_000042",
                "timestamp_seconds": 42.0,
                "observation_type": "text_overlay",
                "description": "Ingredient card for Oil",
                "ingredient_name": "oil",
                "quantity": 1,
                "unit": "tbsp",
                "visible_text": "आयल\nOil\n1 tbsp",
                "confidence": "high",
                "evidence_source": "text_overlay",
                "needs_verification": False,
            },
            {
                "frame_id": "frame_000045",
                "timestamp_seconds": 45.0,
                "observation_type": "action",
                "description": "Pouring oil into the pan using a measuring spoon",
                "ingredient_name": "oil",
                "confidence": "high",
                "evidence_source": "visual_object",
                "needs_verification": False,
            },
        ]
    )

    result = RecipeFusionService().fuse_data(
        transcript_data=transcript,
        recipe_draft_data=draft,
        visual_observations_data=visual,
    )

    assert result.conflicts == []
    assert len(result.ingredients) == 1
    oil = result.ingredients[0]
    assert oil.canonical_name == "Oil"
    assert oil.evidence_status == "corroborated"
    assert oil.quantity == 1
    assert oil.unit == "tbsp"
    assert oil.confidence == "high"
    assert oil.audio_evidence[0].source_id == "segment_1"
    assert oil.audio_evidence[0].timestamp_start == 33.19
    assert oil.audio_evidence[0].timestamp_end == 56.343
    assert oil.audio_evidence[0].original_raw_text == "पैन में डालेंगे 1 टेबलस्पून आयल।"
    assert oil.audio_evidence[0].raw_evidence == "पैन में डालेंगे 1 टेबलस्पून आयल।"
    assert oil.quantity_source == "audio_and_video"
    assert oil.quantity_confidence == "high"
    # Broad 23s segment without word timestamps must not claim exact temporal alignment.
    assert oil.temporal_relation == "unknown"
    assert oil.temporal_corroborated is False
    assert oil.visual_evidence[0].source_id == "frame_000042"
    assert oil.visual_evidence[0].timestamp_start == 42.0
    evt = result.cooking_events[0]
    assert evt.evidence_status == "corroborated"
    assert evt.audio_evidence[0].raw_evidence == "पैन में डालेंगे 1 टेबलस्पून आयल।"
    assert evt.audio_evidence[0].interpreted_text == "Heat 1 tablespoon of oil in a pan."
    assert evt.timestamp_precision == "frame_point"
    assert evt.timestamp_start == 45.0
    assert evt.timestamp_end == 45.0


def test_audio_only_and_visual_only_ingredients() -> None:
    transcript = _make_transcript(
        [
            {
                "segment_id": 1,
                "start": 33.19,
                "end": 56.343,
                "corrected_text": "एक छोटी चम्मच जीरा डालेंगे।",
                "uncertain_terms": [],
                "quantity_changes": [],
            }
        ]
    )
    draft = _make_recipe_draft(
        ingredients=[
            {
                "name": "Cumin",
                "quantity": 1,
                "unit": "teaspoon",
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            }
        ],
        instructions=[],
    )
    visual = _make_visual(
        observations=[
            {
                "frame_id": "frame_000054",
                "timestamp_seconds": 54.0,
                "observation_type": "ingredient",
                "description": "A cinnamon stick being added to the pan.",
                "ingredient_name": "Cinnamon",
                "quantity": "1",
                "unit": "inch stick",
                "visible_text": "दालचीनी\nCinnamon\n1 inch stick",
                "confidence": "high",
                "evidence_source": "text_overlay",
                "needs_verification": False,
            }
        ],
        unresolved=[
            {
                "frame_id": "frame_000048",
                "timestamp_seconds": 48.0,
                "description": "Small brown seeds being added to oil.",
                "possible_interpretations": ["Cumin seeds", "Caraway seeds"],
                "reason": "Visually ambiguous small seeds without overlay.",
                "confidence": "low",
                "needs_verification": True,
            }
        ],
    )

    result = RecipeFusionService().fuse_data(
        transcript_data=transcript,
        recipe_draft_data=draft,
        visual_observations_data=visual,
    )

    by_name = {i.canonical_name: i for i in result.ingredients}
    assert by_name["Cumin"].evidence_status == "audio_only"
    assert by_name["Cumin"].visual_evidence == []
    assert by_name["Cumin"].needs_manual_review is True  # ambiguous unresolved visual match kept separate
    assert by_name["Cinnamon"].evidence_status == "visual_only"
    assert by_name["Cinnamon"].audio_evidence == []
    assert by_name["Cinnamon"].quantity == "1"
    assert by_name["Cinnamon"].unit == "inch stick"
    assert result.fusion_summary.audio_only_ingredients == 1
    assert result.fusion_summary.visual_only_ingredients == 1


def test_conflicting_quantities_preserve_both_claims_without_silent_override() -> None:
    transcript = _make_transcript(
        [
            {
                "segment_id": 2,
                "start": 56.68,
                "end": 86.6,
                "corrected_text": "पांच लौंग डालेंगे।",
                "uncertain_terms": [],
                "quantity_changes": [],
            }
        ]
    )
    draft = _make_recipe_draft(
        ingredients=[
            {
                "name": "Cloves",
                "quantity": 5,
                "unit": None,
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [2],
                "needs_verification": False,
            }
        ],
        instructions=[],
    )
    visual = _make_visual(
        observations=[
            {
                "frame_id": "frame_000060",
                "timestamp_seconds": 60.0,
                "observation_type": "text_overlay",
                "description": "Cloves card showing 3",
                "ingredient_name": "Cloves",
                "quantity": 3,
                "unit": None,
                "visible_text": "लौंग\nCloves\n3",
                "confidence": "high",
                "evidence_source": "text_overlay",
                "needs_verification": False,
            }
        ]
    )

    result = RecipeFusionService().fuse_data(
        transcript_data=transcript,
        recipe_draft_data=draft,
        visual_observations_data=visual,
    )

    assert len(result.ingredients) == 1
    cloves = result.ingredients[0]
    assert cloves.evidence_status == "conflicting"
    assert cloves.quantity is None
    assert cloves.needs_manual_review is True
    assert len(result.conflicts) == 1
    conflict = result.conflicts[0]
    assert conflict.audio_claim == "5"
    assert conflict.visual_claim == "3"
    assert conflict.resolution_status == "unresolved"
    assert conflict.audio_evidence and conflict.visual_evidence


def test_uncertain_identification_no_fabricated_events_and_provenance_guards() -> None:
    transcript = _make_transcript(
        [
            {
                "segment_id": 3,
                "start": 86.718,
                "end": 89.249,
                "corrected_text": "और ये दो टेबल स्पून बेच",
                "uncertain_terms": [
                    {
                        "raw_term": "बेच",
                        "possible_interpretations": ["बीज"],
                        "reason": "Truncated speech.",
                    }
                ],
                "quantity_changes": [],
            }
        ]
    )
    draft = _make_recipe_draft(
        ingredients=[],
        instructions=[],
        uncertain_information=[
            {
                "field": "Ingredient",
                "raw_evidence": "बेच",
                "possible_interpretations": ["seeds"],
                "reason": "Ambiguous term.",
            }
        ],
    )
    visual = _make_visual(
        observations=[
            {
                "frame_id": "frame_000084",
                "timestamp_seconds": 84.0,
                "observation_type": "ingredient",
                "description": "Unclear pale crushed substance.",
                "ingredient_name": "pale paste",
                "confidence": "low",
                "evidence_source": "visual_object",
                "needs_verification": True,
            }
        ],
        unresolved=[
            {
                "frame_id": "frame_000084",
                "timestamp_seconds": 84.0,
                "description": "Small brown seeds mixed with tomatoes.",
                "possible_interpretations": ["cumin seeds", "caraway seeds"],
                "reason": "Too small to identify visually.",
                "confidence": "low",
                "needs_verification": True,
            }
        ],
    )

    result = RecipeFusionService().fuse_data(
        transcript_data=transcript,
        recipe_draft_data=draft,
        visual_observations_data=visual,
    )

    # No instructions and no action/cooking_state observations -> 0 fabricated cooking events.
    assert result.cooking_events == []
    # Low-confidence unlabeled visual ingredient stays uncertain, never promoted to high confidence.
    assert result.ingredients[0].evidence_status == "uncertain"
    assert result.ingredients[0].confidence == "low"
    assert result.ingredients[0].needs_manual_review is True
    assert len(result.unresolved_items) == 2  # 'बेच' and ambiguous seeds

    # Provenance schema guards.
    try:
        FusedIngredient(
            ingredient_id="ing_test",
            canonical_name="Test",
            original_name="Test",
            audio_evidence=[],
            visual_evidence=[],
            evidence_status="audio_only",
            confidence="medium",
            needs_manual_review=False,
        )
        raise AssertionError("Expected ValidationError when provenance is empty")
    except ValidationError:
        pass

    try:
        EvidenceReference(
            evidence_id="aud_1",
            evidence_type="audio_segment",
            source_id="segment_1",
            timestamp_start=50.0,
            timestamp_end=30.0,
            raw_evidence="bad range",
            confidence="high",
        )
        raise AssertionError("Expected ValidationError when timestamp_end < timestamp_start")
    except ValidationError:
        pass


def test_missing_input_files_and_job_mismatch_raise_errors(tmp_path: Path) -> None:
    service = RecipeFusionService()
    missing = tmp_path / "missing.json"
    try:
        service.fuse_from_files(
            transcript_path=missing,
            recipe_draft_path=missing,
            visual_observations_path=missing,
        )
        raise AssertionError("Expected FileNotFoundError")
    except FileNotFoundError:
        pass

    transcript_path = tmp_path / "t.json"
    draft_path = tmp_path / "d.json"
    visual_path = tmp_path / "v.json"
    transcript_path.write_text(
        json.dumps({**_make_transcript([]), "job_id": "other-job"}),
        encoding="utf-8",
    )
    draft_path.write_text(
        json.dumps(_make_recipe_draft(ingredients=[], instructions=[])),
        encoding="utf-8",
    )
    visual_path.write_text(
        json.dumps(_make_visual(observations=[])),
        encoding="utf-8",
    )

    try:
        service.fuse_from_files(
            transcript_path=transcript_path,
            recipe_draft_path=draft_path,
            visual_observations_path=visual_path,
        )
        raise AssertionError("Expected ValueError on mismatched job_id")
    except ValueError as exc:
        assert "mismatch" in str(exc).lower()


def test_non_overlapping_temporal_alignment_and_hindi_provenance_preserved() -> None:
    transcript = _make_transcript(
        [
            {
                "segment_id": 1,
                "start": 33.19,
                "end": 56.343,
                "original_raw_text": "आद्रग को भी इसी तरह का बड़ा-बड़ा काटना है।",
                "corrected_text": "अदरक को भी इसी तरह का बड़ा-बड़ा काटना है।",
                "avg_logprob": -0.35,
                "uncertain_terms": [],
                "quantity_changes": [],
            }
        ]
    )
    draft = _make_recipe_draft(
        ingredients=[
            {
                "name": "Ginger",
                "quantity": None,
                "unit": None,
                "preparation": "cut into large pieces",
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            }
        ],
        instructions=[
            {
                "step_number": 1,
                "instruction": "Cut ginger into large pieces.",
                "start_timestamp": 33.19,
                "end_timestamp": 56.343,
                "ingredients_used": ["Ginger"],
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            }
        ],
    )
    visual = _make_visual(
        observations=[
            {
                "frame_id": "frame_000024",
                "timestamp_seconds": 24.0,
                "observation_type": "ingredient",
                "description": "A small piece of ginger being held over the plate",
                "ingredient_name": "ginger",
                "quantity": "1/2",
                "unit": "inch baton",
                "visible_text": "अदरक\nGinger\n1/2 inch baton",
                "confidence": "high",
                "evidence_source": "text_overlay",
                "needs_verification": False,
            }
        ]
    )

    result = RecipeFusionService().fuse_data(
        transcript_data=transcript,
        recipe_draft_data=draft,
        visual_observations_data=visual,
    )

    ginger = result.ingredients[0]
    assert ginger.evidence_status == "multi_source_not_temporally_aligned"
    assert ginger.temporal_relation == "non_overlapping"
    assert ginger.temporal_corroborated is False
    assert ginger.needs_manual_review is True
    assert ginger.quantity == "1/2"
    assert ginger.unit == "inch baton"
    assert ginger.quantity_source == "visual_text_overlay"
    assert ginger.quantity_confidence == "high"
    assert ginger.audio_evidence[0].raw_evidence == "आद्रग को भी इसी तरह का बड़ा-बड़ा काटना है।"
    assert ginger.audio_evidence[0].corrected_text == "अदरक को भी इसी तरह का बड़ा-बड़ा काटना है।"
    assert ginger.audio_evidence[0].asr_confidence == -0.35

    # Holding ginger over a plate must be categorized as ingredient_display, never adding_ingredient.
    display_evt = [e for e in result.cooking_events if e.visual_evidence][0]
    assert display_evt.event_type == "ingredient_display"
    assert display_evt.evidence_status == "visual_only"

    # Audio instruction at 33.19-56.343s must NOT claim frame at 24.0s as exact aligned proof.
    audio_evt = [e for e in result.cooking_events if e.audio_evidence][0]
    assert audio_evt.evidence_status == "audio_only"
    assert audio_evt.temporal_corroborated is False
    assert audio_evt.timestamp_precision == "segment_level"
    assert "unknown" in audio_evt.timestamp_note.lower()

    # Schema forbids calling non-overlapping evidence 'corroborated'.
    try:
        FusedIngredient(
            ingredient_id="ing_non_overlap",
            canonical_name="Ginger",
            original_name="Ginger",
            audio_evidence=ginger.audio_evidence,
            visual_evidence=ginger.visual_evidence,
            temporal_relation="non_overlapping",
            temporal_corroborated=False,
            evidence_status="corroborated",
            confidence="medium",
            needs_manual_review=True,
        )
        raise AssertionError("Expected ValidationError when non_overlapping claims corroborated")
    except ValidationError:
        pass


def test_melon_seeds_retains_both_sources_as_uncertain_and_blocks_high_confidence() -> None:
    transcript = _make_transcript(
        [
            {
                "segment_id": 3,
                "start": 86.718,
                "end": 89.249,
                "original_raw_text": "और ये दो टेबल स्पूल बेच",
                "corrected_text": "और ये दो टेबल स्पून बेच",
                "uncertain_terms": [
                    {
                        "raw_term": "बेच",
                        "possible_interpretations": ["बीज"],
                        "reason": "Truncated word.",
                    }
                ],
                "quantity_changes": [],
            }
        ]
    )
    draft = _make_recipe_draft(
        ingredients=[],
        instructions=[
            {
                "step_number": 1,
                "instruction": "Add 2 tablespoons of \"बेच\".",
                "start_timestamp": 86.718,
                "end_timestamp": 89.249,
                "ingredients_used": [],
                "confidence": "low",
                "source_segment_ids": [3],
                "needs_verification": True,
            }
        ],
    )
    visual = _make_visual(
        observations=[
            {
                "frame_id": "frame_000087",
                "timestamp_seconds": 87.0,
                "observation_type": "ingredient",
                "description": "Melon seeds in a small glass bowl being held over the pan",
                "ingredient_name": "melon seeds",
                "quantity": 2,
                "unit": "tbs",
                "visible_text": "खरबूज बीज\nMelon Seeds\n2 tbs",
                "confidence": "high",
                "evidence_source": "text_overlay",
                "needs_verification": False,
            }
        ]
    )

    result = RecipeFusionService().fuse_data(
        transcript_data=transcript,
        recipe_draft_data=draft,
        visual_observations_data=visual,
    )

    melon = result.ingredients[0]
    assert melon.canonical_name == "Melon Seeds"
    assert melon.evidence_status == "uncertain"
    assert melon.confidence != "high"
    assert melon.needs_manual_review is True
    assert len(melon.audio_evidence) == 1
    assert melon.audio_evidence[0].original_raw_text == "और ये दो टेबल स्पूल बेच"
    assert len(melon.visual_evidence) == 1
    assert melon.quantity == 2
    assert melon.unit == "tbs"
    assert melon.quantity_source == "visual_text_overlay"

    try:
        FusedIngredient(
            ingredient_id="ing_bad",
            canonical_name="Bad",
            original_name="Bad",
            audio_evidence=[melon.audio_evidence[0]],
            visual_evidence=[],
            evidence_status="uncertain",
            confidence="high",
            needs_manual_review=True,
        )
        raise AssertionError("Expected ValidationError for uncertain ingredient with high confidence")
    except ValidationError:
        pass


def test_tomato_chopping_consolidates_and_single_frame_never_implies_duration() -> None:
    transcript = _make_transcript([])
    draft = _make_recipe_draft(ingredients=[], instructions=[])
    visual = _make_visual(
        observations=[
            {
                "frame_id": "frame_000027",
                "timestamp_seconds": 27.0,
                "observation_type": "action",
                "description": "Slicing a tomato on the wooden cutting board",
                "ingredient_name": "tomato",
                "confidence": "high",
                "evidence_source": "visual_object",
                "needs_verification": False,
            },
            {
                "frame_id": "frame_000030",
                "timestamp_seconds": 30.0,
                "observation_type": "action",
                "description": "Chopping tomatoes into chunks",
                "confidence": "high",
                "evidence_source": "visual_object",
                "needs_verification": False,
            },
            {
                "frame_id": "frame_000033",
                "timestamp_seconds": 33.0,
                "observation_type": "cooking_state",
                "description": "Tomatoes are partially chopped into large chunks",
                "ingredient_name": "tomato",
                "confidence": "high",
                "evidence_source": "visual_object",
                "needs_verification": False,
            },
            {
                "frame_id": "frame_000036",
                "timestamp_seconds": 36.0,
                "observation_type": "action",
                "description": "Continuing to chop tomatoes on the cutting board",
                "confidence": "high",
                "evidence_source": "visual_object",
                "needs_verification": False,
            },
            {
                "frame_id": "frame_000075",
                "timestamp_seconds": 75.0,
                "observation_type": "action",
                "description": "Stirring chopped tomatoes in a pan",
                "confidence": "high",
                "evidence_source": "visual_object",
                "needs_verification": False,
            },
        ]
    )

    result = RecipeFusionService().fuse_data(
        transcript_data=transcript,
        recipe_draft_data=draft,
        visual_observations_data=visual,
    )

    assert len(result.cooking_events) == 2
    chop_evt, stir_evt = result.cooking_events
    assert chop_evt.event_type == "ingredient_preparation"
    assert chop_evt.timestamp_precision == "frame_point"
    assert chop_evt.timestamp_start == 27.0
    assert chop_evt.timestamp_end == 36.0
    assert len(chop_evt.visual_evidence) == 4

    assert stir_evt.event_type == "stirring"
    assert stir_evt.timestamp_precision == "frame_point"
    assert stir_evt.timestamp_start == 75.0
    assert stir_evt.timestamp_end == 75.0
    assert "does not prove" in stir_evt.timestamp_note.lower()


def test_cumin_ambiguity_mixed_spices_and_dish_preview_separation() -> None:
    transcript = _make_transcript(
        [
            {
                "segment_id": 1,
                "start": 33.19,
                "end": 56.343,
                "original_raw_text": "गरम तेल में एक छोटी चमबच चीरा डालेंगे।",
                "corrected_text": "गरम तेल में एक छोटी चम्मच जीरा डालेंगे।",
                "uncertain_terms": [],
                "quantity_changes": [],
            },
            {
                "segment_id": 2,
                "start": 56.68,
                "end": 86.6,
                "original_raw_text": "दो चोटे इलाइची और तीन लोग और 6-7 कालि मेज।",
                "corrected_text": "दो छोटी इलायची और तीन लौंग और 6-7 काली मिर्च।",
                "uncertain_terms": [],
                "quantity_changes": [],
            },
        ]
    )
    draft = _make_recipe_draft(
        ingredients=[
            {
                "name": "Cumin",
                "quantity": 1,
                "unit": "teaspoon",
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            },
            {
                "name": "Small Cardamom",
                "quantity": 2,
                "unit": None,
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [2],
                "needs_verification": False,
            },
            {
                "name": "Cloves",
                "quantity": 3,
                "unit": None,
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [2],
                "needs_verification": False,
            },
            {
                "name": "Black Peppercorns",
                "quantity": "6-7",
                "unit": None,
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [2],
                "needs_verification": False,
            },
        ],
        instructions=[
            {
                "step_number": 1,
                "instruction": "Add 1 teaspoon of cumin to the hot oil.",
                "start_timestamp": 33.19,
                "end_timestamp": 56.343,
                "ingredients_used": ["Cumin"],
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            },
            {
                "step_number": 2,
                "instruction": "Add 2 small cardamoms, 3 cloves, and 6-7 black peppercorns to the pan.",
                "start_timestamp": 56.68,
                "end_timestamp": 86.6,
                "ingredients_used": ["Small Cardamom", "Cloves", "Black Peppercorns"],
                "confidence": "high",
                "source_segment_ids": [2],
                "needs_verification": False,
            },
        ],
    )
    visual = _make_visual(
        observations=[
            {
                "frame_id": "frame_000003",
                "timestamp_seconds": 3.0,
                "observation_type": "cooking_state",
                "description": "Finished orange curry with visible paneer cubes, green coriander leaves, and white cream swirl.",
                "confidence": "high",
                "evidence_source": "visual_object",
                "needs_verification": False,
            },
            {
                "frame_id": "frame_000048",
                "timestamp_seconds": 48.0,
                "observation_type": "action",
                "description": "Pouring small brown seeds from a small glass bowl into oil.",
                "confidence": "high",
                "evidence_source": "visual_object",
                "needs_verification": False,
            },
            {
                "frame_id": "frame_000051",
                "timestamp_seconds": 51.0,
                "observation_type": "cooking_state",
                "description": "The seeds are sizzling and bubbling in hot oil.",
                "confidence": "high",
                "evidence_source": "visual_object",
                "needs_verification": False,
            },
            {
                "frame_id": "frame_000057",
                "timestamp_seconds": 57.0,
                "observation_type": "ingredient",
                "description": "Cardamom added to pan.",
                "ingredient_name": "Cardamom",
                "quantity": "2",
                "visible_text": "छोटी इलायची\nCardamom\n2",
                "confidence": "high",
                "evidence_source": "text_overlay",
                "needs_verification": False,
            },
            {
                "frame_id": "frame_000060",
                "timestamp_seconds": 60.0,
                "observation_type": "ingredient",
                "description": "Cloves added to pan.",
                "ingredient_name": "Cloves",
                "quantity": "3",
                "visible_text": "लौंग\nCloves\n3",
                "confidence": "high",
                "evidence_source": "text_overlay",
                "needs_verification": False,
            },
        ],
        unresolved=[
            {
                "frame_id": "frame_000048",
                "timestamp_seconds": 48.0,
                "description": "Small brown seeds being added to the oil.",
                "possible_interpretations": ["Cumin seeds", "Caraway seeds"],
                "reason": "Visually ambiguous small seeds without text overlay.",
                "confidence": "low",
                "needs_verification": True,
            }
        ],
    )

    result = RecipeFusionService().fuse_data(
        transcript_data=transcript,
        recipe_draft_data=draft,
        visual_observations_data=visual,
    )

    by_name = {i.canonical_name: i for i in result.ingredients}
    # Preview-only paneer/coriander/cream must never enter confirmed recipe ingredients.
    assert "Paneer" not in by_name
    assert "Coriander" not in by_name
    assert "Cream" not in by_name

    # Cumin remains audio_only with explicit visual ambiguity.
    cumin = by_name["Cumin"]
    assert cumin.evidence_status == "audio_only"
    assert cumin.visual_evidence == []
    assert len(cumin.ambiguous_visual_evidence) == 1
    assert "caraway" in (cumin.visual_ambiguity_note or "").lower()

    # Peppercorns keep low-confidence audio_only status unlike corroborated cardamom & cloves.
    assert by_name["Small Cardamom"].evidence_status == "corroborated"
    assert by_name["Small Cardamom"].confidence == "high"
    assert by_name["Cloves"].evidence_status == "corroborated"
    assert by_name["Cloves"].confidence == "high"
    assert by_name["Black Peppercorns"].evidence_status == "audio_only"
    assert by_name["Black Peppercorns"].confidence == "low"

    preview_evt = [e for e in result.cooking_events if e.event_type == "dish_preview"][0]
    assert preview_evt.related_ingredients == []
    assert set(preview_evt.preview_only_visual_elements) >= {"Paneer", "Coriander", "Cream"}

    cumin_evt = [e for e in result.cooking_events if "Cumin" in e.related_ingredients][0]
    assert cumin_evt.evidence_status == "uncertain"
    assert cumin_evt.needs_manual_review is True

    spice_evt = [e for e in result.cooking_events if "Small Cardamom" in e.related_ingredients][0]
    per_ing = {v.canonical_name: v for v in spice_evt.ingredient_verifications}
    assert per_ing["Small Cardamom"].visual_confirmed is True
    assert per_ing["Small Cardamom"].confidence == "high"
    assert per_ing["Cloves"].visual_confirmed is True
    assert per_ing["Cloves"].confidence == "high"
    assert per_ing["Black Peppercorns"].visual_confirmed is False
    assert per_ing["Black Peppercorns"].evidence_status == "audio_only"
    assert per_ing["Black Peppercorns"].confidence == "low"

    # Schema enforces summary counts match actual lists and dish_preview forbids related_ingredients.
    bad_dict = result.model_dump()
    bad_dict["fusion_summary"]["total_ingredients"] = 999
    try:
        FusionResult.model_validate(bad_dict)
        raise AssertionError("Expected ValidationError for mismatched fusion_summary")
    except ValidationError:
        pass

    try:
        FusedCookingEvent.model_validate(
            {**preview_evt.model_dump(), "related_ingredients": ["Paneer"]}
        )
        raise AssertionError("Expected ValidationError for dish_preview with related_ingredients")
    except ValidationError:
        pass


def test_refine_v2_to_v3_upgrades_legacy_v2_records_and_recomputes_summary():
    """Verify refine_v2_to_v3 cleanly parses v2 JSON with legacy schema issues and enforces v3 rules."""
    v2_payload = {
        "job_id": "job-v2-upgrade",
        "ingredients": [
            {
                "ingredient_id": "ing_ginger",
                "canonical_name": "Ginger",
                "original_name": "Ginger",
                "quantity": "1/2",
                "unit": "inch baton",
                "quantity_source": "visual_text_overlay",
                "quantity_confidence": "high",
                "preparation": "chopped",
                "audio_evidence": [
                    {
                        "evidence_id": "aud_1",
                        "evidence_type": "audio_segment",
                        "source_id": "segment_1",
                        "timestamp_start": 33.19,
                        "timestamp_end": 56.343,
                        "raw_evidence": "अदरक काटना है।",
                        "original_raw_text": "अदरक काटना है।",
                        "corrected_text": "अदरक काटना है।",
                        "interpreted_text": "Ginger",
                        "confidence": "high",
                    }
                ],
                "visual_evidence": [
                    {
                        "evidence_id": "vis_1",
                        "evidence_type": "text_overlay",
                        "source_id": "frame_000024",
                        "timestamp_start": 24.0,
                        "timestamp_end": 24.0,
                        "raw_evidence": "[अदरक / Ginger / 1/2 inch baton] Held over plate",
                        "confidence": "high",
                    }
                ],
                "temporal_relation": "non_overlapping",
                "temporal_corroborated": False,
                "evidence_status": "corroborated",
                "confidence": "high",
                "needs_manual_review": False,
            },
            {
                "ingredient_id": "ing_cumin",
                "canonical_name": "Cumin",
                "original_name": "Cumin",
                "quantity": 1,
                "unit": "teaspoon",
                "quantity_source": "audio_transcript",
                "quantity_confidence": "medium",
                "audio_evidence": [
                    {
                        "evidence_id": "aud_2",
                        "evidence_type": "audio_segment",
                        "source_id": "segment_1",
                        "timestamp_start": 33.19,
                        "timestamp_end": 56.343,
                        "raw_evidence": "जीरा डालेंगे।",
                        "original_raw_text": "जीरा डालेंगे।",
                        "corrected_text": "जीरा डालेंगे।",
                        "interpreted_text": "Cumin",
                        "confidence": "high",
                    }
                ],
                "visual_evidence": [],
                "temporal_relation": "unknown",
                "temporal_corroborated": False,
                "evidence_status": "audio_only",
                "confidence": "medium",
                "needs_manual_review": True,
            },
            {
                "ingredient_id": "ing_small_cardamom",
                "canonical_name": "Small Cardamom",
                "original_name": "Small Cardamom",
                "quantity": 2,
                "quantity_source": "audio_and_video",
                "quantity_confidence": "medium",
                "audio_evidence": [
                    {
                        "evidence_id": "aud_3",
                        "evidence_type": "audio_segment",
                        "source_id": "segment_2",
                        "timestamp_start": 56.68,
                        "timestamp_end": 86.6,
                        "raw_evidence": "दो छोटी इलायची और तीन लौंग और 6-7 काली मिर्च।",
                        "original_raw_text": "दो छोटी इलायची और तीन लौंग और 6-7 काली मिर्च।",
                        "corrected_text": "दो छोटी इलायची और तीन लौंग और 6-7 काली मिर्च।",
                        "interpreted_text": "Small Cardamom",
                        "confidence": "low",
                    }
                ],
                "visual_evidence": [
                    {
                        "evidence_id": "vis_2",
                        "evidence_type": "text_overlay",
                        "source_id": "frame_000057",
                        "timestamp_start": 57.0,
                        "timestamp_end": 57.0,
                        "raw_evidence": "[छोटी इलायची / Cardamom / 2] Cardamom added",
                        "confidence": "high",
                    }
                ],
                "temporal_relation": "unknown",
                "temporal_corroborated": False,
                "evidence_status": "corroborated",
                "confidence": "medium",
                "needs_manual_review": True,
            },
            {
                "ingredient_id": "ing_black_peppercorns",
                "canonical_name": "Black Peppercorns",
                "original_name": "Black Peppercorns",
                "quantity": "6-7",
                "quantity_source": "audio_transcript",
                "quantity_confidence": "low",
                "audio_evidence": [
                    {
                        "evidence_id": "aud_4",
                        "evidence_type": "audio_segment",
                        "source_id": "segment_2",
                        "timestamp_start": 56.68,
                        "timestamp_end": 86.6,
                        "raw_evidence": "6-7 कालि मेज।",
                        "original_raw_text": "6-7 कालि मेज।",
                        "corrected_text": "6-7 काली मिर्च।",
                        "interpreted_text": "Black Peppercorns",
                        "confidence": "low",
                    }
                ],
                "visual_evidence": [],
                "temporal_relation": "unknown",
                "temporal_corroborated": False,
                "evidence_status": "audio_only",
                "confidence": "low",
                "needs_manual_review": True,
            },
        ],
        "cooking_events": [
            {
                "event_id": "evt_8",
                "event_type": "dish_preview",
                "description": "Finished gravy with paneer chunks, coriander leaves, and white cream swirl.",
                "timestamp_precision": "frame_point",
                "timestamp_start": 3.0,
                "timestamp_end": 3.0,
                "timestamp_note": "Observed in single sampled frame at 3.0s.",
                "related_ingredients": ["Paneer", "Coriander", "Cream"],
                "audio_evidence": [],
                "visual_evidence": [
                    {
                        "evidence_id": "vis_8",
                        "evidence_type": "visual_frame",
                        "source_id": "frame_000003",
                        "timestamp_start": 3.0,
                        "timestamp_end": 3.0,
                        "raw_evidence": "Finished dish preview.",
                        "confidence": "high",
                    }
                ],
                "temporal_relation": "unknown",
                "temporal_corroborated": False,
                "evidence_status": "visual_only",
                "confidence": "medium",
                "needs_manual_review": False,
            },
            {
                "event_id": "evt_9",
                "event_type": "adding_ingredient",
                "description": "A small piece of ginger being held over the plate.",
                "timestamp_precision": "frame_point",
                "timestamp_start": 24.0,
                "timestamp_end": 24.0,
                "timestamp_note": "Observed in single sampled frame at 24.0s.",
                "related_ingredients": ["Ginger"],
                "audio_evidence": [],
                "visual_evidence": [
                    {
                        "evidence_id": "vis_9",
                        "evidence_type": "text_overlay",
                        "source_id": "frame_000024",
                        "timestamp_start": 24.0,
                        "timestamp_end": 24.0,
                        "raw_evidence": "[अदरक / Ginger / 1/2 inch baton] A small piece of ginger being held over the plate",
                        "confidence": "high",
                    }
                ],
                "temporal_relation": "unknown",
                "temporal_corroborated": False,
                "evidence_status": "visual_only",
                "confidence": "medium",
                "needs_manual_review": False,
            },
            {
                "event_id": "evt_3",
                "event_type": "adding_spices",
                "description": "Add 1 teaspoon of cumin to the hot oil.",
                "timestamp_precision": "frame_point",
                "timestamp_start": 48.0,
                "timestamp_end": 51.0,
                "timestamp_note": "Observed across 2 sampled frames.",
                "related_ingredients": ["Cumin"],
                "audio_evidence": [
                    {
                        "evidence_id": "aud_10",
                        "evidence_type": "audio_segment",
                        "source_id": "segment_1",
                        "timestamp_start": 33.19,
                        "timestamp_end": 56.343,
                        "raw_evidence": "जीरा डालेंगे।",
                        "original_raw_text": "जीरा डालेंगे।",
                        "corrected_text": "जीरा डालेंगे।",
                        "interpreted_text": "Add 1 teaspoon of cumin to the hot oil.",
                        "confidence": "high",
                    }
                ],
                "visual_evidence": [
                    {
                        "evidence_id": "vis_10",
                        "evidence_type": "visual_frame",
                        "source_id": "frame_000048",
                        "timestamp_start": 48.0,
                        "timestamp_end": 48.0,
                        "raw_evidence": "Pouring small brown seeds into oil.",
                        "confidence": "high",
                    }
                ],
                "temporal_relation": "unknown",
                "temporal_corroborated": False,
                "evidence_status": "corroborated",
                "confidence": "high",
                "needs_manual_review": False,
            },
            {
                "event_id": "evt_4",
                "event_type": "adding_spices",
                "description": "Add small cardamom and black peppercorns.",
                "timestamp_precision": "frame_point",
                "timestamp_start": 57.0,
                "timestamp_end": 57.0,
                "timestamp_note": "Observed at 57.0s.",
                "related_ingredients": ["Small Cardamom", "Black Peppercorns"],
                "audio_evidence": [
                    {
                        "evidence_id": "aud_11",
                        "evidence_type": "audio_segment",
                        "source_id": "segment_2",
                        "timestamp_start": 56.68,
                        "timestamp_end": 86.6,
                        "raw_evidence": "दो छोटी इलायची और 6-7 काली मिर्च।",
                        "original_raw_text": "दो छोटी इलायची और 6-7 काली मिर्च।",
                        "corrected_text": "दो छोटी इलायची और 6-7 काली मिर्च।",
                        "interpreted_text": "Add small cardamom and black peppercorns.",
                        "confidence": "high",
                    }
                ],
                "visual_evidence": [
                    {
                        "evidence_id": "vis_11",
                        "evidence_type": "text_overlay",
                        "source_id": "frame_000057",
                        "timestamp_start": 57.0,
                        "timestamp_end": 57.0,
                        "raw_evidence": "[छोटी इलायची / Cardamom / 2] Cardamom added",
                        "confidence": "high",
                    }
                ],
                "temporal_relation": "unknown",
                "temporal_corroborated": False,
                "evidence_status": "corroborated",
                "confidence": "high",
                "needs_manual_review": False,
            },
        ],
        "conflicts": [],
        "unresolved_items": [
            {
                "item_id": "unres_seed",
                "item_type": "ambiguous_spice",
                "raw_evidence": "Small brown seeds being added to the oil.",
                "possible_interpretations": ["Cumin seeds", "Caraway seeds"],
                "reason": "Visually ambiguous seeds.",
                "audio_evidence": [],
                "visual_evidence": [
                    {
                        "evidence_id": "vis_unres",
                        "evidence_type": "visual_frame",
                        "source_id": "frame_000048",
                        "timestamp_start": 48.0,
                        "timestamp_end": 48.0,
                        "raw_evidence": "Small brown seeds being added to the oil.",
                        "confidence": "low",
                    }
                ],
                "needs_manual_review": True,
            }
        ],
        "fusion_summary": {
            "total_ingredients": 4,
            "corroborated_ingredients": 2,
            "audio_only_ingredients": 2,
            "visual_only_ingredients": 0,
            "conflicting_ingredients": 0,
            "uncertain_ingredients": 0,
            "total_cooking_events": 4,
            "corroborated_events": 2,
            "audio_only_events": 0,
            "visual_only_events": 2,
            "conflicting_events": 0,
            "uncertain_events": 0,
            "total_conflicts": 0,
            "total_unresolved_items": 1,
            "ingredients_needing_manual_review": 3,
            "events_needing_manual_review": 0,
            "coverage_note": "v2 fixture",
        },
        "verification_status": "partially_verified",
    }

    upgraded = RecipeFusionService().refine_v2_to_v3(v2_payload)
    by_name = {i.canonical_name: i for i in upgraded.ingredients}
    assert by_name["Ginger"].evidence_status == "multi_source_not_temporally_aligned"
    assert by_name["Ginger"].temporal_corroborated is False
    assert by_name["Cumin"].evidence_status == "audio_only"
    assert len(by_name["Cumin"].ambiguous_visual_evidence) == 1
    assert by_name["Small Cardamom"].confidence == "high"
    assert by_name["Black Peppercorns"].confidence == "low"

    by_evt = {e.event_id: e for e in upgraded.cooking_events}
    assert by_evt["evt_8"].related_ingredients == []
    assert set(by_evt["evt_8"].preview_only_visual_elements) >= {"paneer-like pieces", "coriander leaves garnish", "white cream swirl"}
    assert by_evt["evt_9"].event_type == "ingredient_display"
    assert by_evt["evt_3"].evidence_status == "uncertain"
    assert by_evt["evt_4"].confidence == "medium"
    assert by_evt["evt_4"].needs_manual_review is True
    assert upgraded.fusion_summary.multi_source_not_temporally_aligned_ingredients == 1
    assert upgraded.fusion_summary.corroborated_ingredients == 1
    assert upgraded.fusion_summary.uncertain_events == 1


def test_fusion_supports_arbitrary_unknown_ingredients_separate_forms_and_ambiguous_identities() -> None:
    transcript = _make_transcript(
        [
            {
                "segment_id": 1,
                "start": 10.0,
                "end": 25.0,
                "original_raw_text": "We add 1 tbsp avocado oil, grated paneer 50g, paneer cubes 200g, and paneer or tofu.",
                "corrected_text": "We add 1 tbsp avocado oil, grated paneer 50g, paneer cubes 200g, and paneer or tofu.",
                "uncertain_terms": [],
                "quantity_changes": [],
            }
        ]
    )
    draft = _make_recipe_draft(
        ingredients=[
            {
                "name": "  avocado   oil ",
                "quantity": 1,
                "unit": "tbsp",
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            },
            {
                "name": "Paneer (for grating)",
                "quantity": 50,
                "unit": "gram",
                "preparation": "grated",
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            },
            {
                "name": "Paneer cubes",
                "quantity": 200,
                "unit": "gram",
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [1],
                "needs_verification": False,
            },
            {
                "name": "Paneer or Tofu",
                "quantity": None,
                "unit": None,
                "preparation": None,
                "confidence": "low",
                "source_segment_ids": [1],
                "needs_verification": True,
            },
        ],
        instructions=[],
    )
    visual = _make_visual(
        observations=[
            {
                "frame_id": "frame_000012",
                "timestamp_seconds": 12.0,
                "observation_type": "text_overlay",
                "description": "Avocado Oil 1 tbsp",
                "ingredient_name": "Avocado Oil",
                "quantity": 1,
                "unit": "tablespoon",
                "visible_text": "Avocado Oil\n1 tbsp",
                "confidence": "high",
                "evidence_source": "text_overlay",
                "needs_verification": False,
            },
            {
                "frame_id": "frame_000018",
                "timestamp_seconds": 18.0,
                "observation_type": "ingredient",
                "description": "Kokum petals in a bowl",
                "ingredient_name": "Kokum",
                "quantity": None,
                "unit": None,
                "visible_text": None,
                "confidence": "medium",
                "evidence_source": "visual_object",
                "needs_verification": False,
            },
        ]
    )

    fused = RecipeFusionService().fuse_data(
        transcript_data=transcript,
        recipe_draft_data=draft,
        visual_observations_data=visual,
    )
    by_name = {i.canonical_name: i for i in fused.ingredients}

    # Unknown ingredients work cleanly across audio+video and visual-only
    assert by_name["Avocado Oil"].evidence_status == "corroborated"
    assert by_name["Avocado Oil"].original_name == "  avocado   oil "
    assert by_name["Kokum"].evidence_status == "visual_only"

    # Grated paneer and paneer cubes share identity while keeping distinct forms/roles/quantities
    paneer = by_name["Paneer"]
    assert paneer.base_ingredient_name == "Paneer"
    assert set(paneer.preparation_forms) >= {"grated", "cubes"}
    assert "for grating" in paneer.ingredient_roles
    assert set(paneer.original_names) == {"Paneer (for grating)", "Paneer cubes"}
    assert len(paneer.form_variants) == 2

    # Ambiguous disjunction stays separate and flagged for manual review rather than merging into Paneer
    ambig = by_name["Paneer Or Tofu"]
    assert ambig.is_ambiguous_identity is True
    assert ambig.needs_manual_review is True
    assert ambig.evidence_status == "uncertain"
