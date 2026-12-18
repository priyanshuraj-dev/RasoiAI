"""Unit tests for hybrid evidence-grounded structured recipe generation (zero external API calls)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from app.schemas.fusion import (
    EvidenceReference,
    FusedCookingEvent,
    FusedIngredient,
    FusionResult,
    FusionSummary,
    FusionUnresolvedItem,
    IngredientFormVariant,
)
from app.services.structured_recipe_service import StructuredRecipeService

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import generate_final_recipe  # noqa: E402


def _make_summary(
    *,
    ingredients: list[FusedIngredient],
    events: list[FusedCookingEvent],
    unresolved: list[FusionUnresolvedItem] | None = None,
) -> FusionSummary:
    return FusionSummary(
        total_ingredients=len(ingredients),
        corroborated_ingredients=sum(1 for i in ingredients if i.evidence_status == "corroborated"),
        multi_source_not_temporally_aligned_ingredients=sum(
            1 for i in ingredients if i.evidence_status == "multi_source_not_temporally_aligned"
        ),
        audio_only_ingredients=sum(1 for i in ingredients if i.evidence_status == "audio_only"),
        visual_only_ingredients=sum(1 for i in ingredients if i.evidence_status == "visual_only"),
        conflicting_ingredients=sum(1 for i in ingredients if i.evidence_status == "conflicting"),
        uncertain_ingredients=sum(1 for i in ingredients if i.evidence_status == "uncertain"),
        total_cooking_events=len(events),
        corroborated_events=sum(1 for e in events if e.evidence_status == "corroborated"),
        multi_source_not_temporally_aligned_events=sum(
            1 for e in events if e.evidence_status == "multi_source_not_temporally_aligned"
        ),
        audio_only_events=sum(1 for e in events if e.evidence_status == "audio_only"),
        visual_only_events=sum(1 for e in events if e.evidence_status == "visual_only"),
        conflicting_events=sum(1 for e in events if e.evidence_status == "conflicting"),
        uncertain_events=sum(1 for e in events if e.evidence_status == "uncertain"),
        ingredients_needing_manual_review=sum(1 for i in ingredients if i.needs_manual_review),
        events_needing_manual_review=sum(1 for e in events if e.needs_manual_review),
        total_conflicts=0,
        total_unresolved_items=len(unresolved or []),
        coverage_note="Synthetic partial video coverage for unit tests.",
    )


def _aud(eid: str, src: str, start: float, end: float, raw: str, *, interp: str | None = None) -> EvidenceReference:
    return EvidenceReference(
        evidence_id=eid,
        evidence_type="audio_segment",
        source_id=src,
        timestamp_start=start,
        timestamp_end=end,
        raw_evidence=raw,
        interpreted_text=interp or raw,
        confidence="high",
    )


def _vis(
    eid: str,
    src: str,
    ts: float,
    raw: str,
    *,
    ev_type: str = "visual_frame",
    conf: str = "medium",
) -> EvidenceReference:
    return EvidenceReference(
        evidence_id=eid,
        evidence_type=ev_type,  # type: ignore[arg-type]
        source_id=src,
        timestamp_start=ts,
        timestamp_end=ts,
        raw_evidence=raw,
        confidence=conf,  # type: ignore[arg-type]
    )


def _build_generic_chana_fusion() -> FusionResult:
    """Build an arbitrary non-Paneer cooking video fusion result exercising edge cases."""
    ingredients = [
        # Corroborated multi-form ingredient + duplicate unit spelling (gram vs gms) + separate cubed 200g
        FusedIngredient(
            ingredient_id="ing_tofu",
            canonical_name="Firm Tofu",
            original_name="Tofu",
            original_names=["Tofu", "Crumbled Tofu"],
            preparation="crumbled, cubed",
            preparation_forms=["crumbled", "cubed"],
            form_variants=[
                IngredientFormVariant(original_name="Crumbled Tofu", form="crumbled", role="garnish", quantity=50, unit="gram", source_modality="audio", evidence_ids=["a1"]),
                IngredientFormVariant(original_name="Crumbled Tofu", form="crumbled", role=None, quantity="50", unit="gms", source_modality="visual", evidence_ids=["v1"]),
                IngredientFormVariant(original_name="Tofu", form=None, role=None, quantity=200, unit="gms", source_modality="visual", evidence_ids=["v2"]),
                IngredientFormVariant(original_name="Cubed Tofu", form="cubed", role=None, quantity=None, unit=None, source_modality="visual", evidence_ids=["v2"]),
            ],
            quantity=None,
            unit=None,
            quantity_source="audio_and_video",
            quantity_confidence="high",
            audio_evidence=[_aud("a1", "segment_1", 10.0, 22.0, "Crumbled 50g tofu")],
            visual_evidence=[_vis("v1", "frame_000012.jpg", 12.0, "50 gms crumbled tofu", ev_type="text_overlay", conf="high"), _vis("v2", "frame_000060.jpg", 60.0, "200 gms cubed tofu", ev_type="text_overlay", conf="high")],
            temporal_relation="overlapping",
            temporal_corroborated=True,
            evidence_status="corroborated",
            confidence="high",
            needs_manual_review=False,
        ),
        # Approximate quantity ("a little than 1 tsp" + "to taste")
        FusedIngredient(
            ingredient_id="ing_salt",
            canonical_name="Salt",
            original_name="Salt",
            original_names=["Salt"],
            preparation="to taste",
            preparation_forms=["to taste"],
            form_variants=[
                IngredientFormVariant(original_name="Salt", form=None, role="to taste", quantity=None, unit="tsp", source_modality="audio", evidence_ids=["a_salt"]),
                IngredientFormVariant(original_name="Salt", form=None, role=None, quantity="a little than 1", unit="tsp", source_modality="visual", evidence_ids=["v_salt"]),
            ],
            quantity="a little than 1 tsp",
            unit=None,
            quantity_source="visual_text_overlay",
            quantity_confidence="high",
            audio_evidence=[_aud("a_salt", "segment_2", 24.0, 34.0, "Add salt to taste")],
            visual_evidence=[_vis("v_salt", "frame_000030.jpg", 30.0, "Salt - a little than 1 tsp", ev_type="text_overlay", conf="high")],
            temporal_relation="overlapping",
            temporal_corroborated=True,
            evidence_status="corroborated",
            confidence="high",
            needs_manual_review=False,
        ),
        # Ambiguous ingredient split across audio and visual (must reconcile + keep uncertain)
        FusedIngredient(
            ingredient_id="ing_sesame_ambig",
            canonical_name="Sesame Seeds (White/Black)",
            original_name="Sesame Seeds (White/Black)",
            original_names=["Sesame Seeds (White/Black)"],
            quantity=2,
            unit="tablespoon",
            quantity_source="audio_transcript",
            quantity_confidence="low",
            is_ambiguous_identity=True,
            ambiguity_reason="ASR ambiguous between white and black sesame seeds.",
            audio_evidence=[_aud("a_ses", "segment_2", 24.0, 34.0, "Use sesame seeds (or peanut paste if unavailable)")],
            visual_evidence=[],
            evidence_status="uncertain",
            confidence="low",
            needs_manual_review=True,
        ),
        FusedIngredient(
            ingredient_id="ing_sesame_vis",
            canonical_name="Sesame Seeds",
            original_name="Sesame Seeds",
            original_names=["Sesame Seeds"],
            quantity=2,
            unit="tbs",
            quantity_source="visual_text_overlay",
            quantity_confidence="medium",
            audio_evidence=[],
            visual_evidence=[_vis("v_ses", "frame_000027.jpg", 27.0, "Sesame Seeds - 2 tbs", ev_type="text_overlay", conf="high")],
            evidence_status="visual_only",
            confidence="medium",
            needs_manual_review=True,
        ),
        # Sub-token phantom ("Milk" emitted only inside "Milk Cream" without text overlay)
        FusedIngredient(
            ingredient_id="ing_milk_cream",
            canonical_name="Milk Cream",
            original_name="Milk Cream",
            original_names=["Milk Cream"],
            quantity="1/4",
            unit="cup",
            quantity_source="visual_text_overlay",
            quantity_confidence="high",
            audio_evidence=[],
            visual_evidence=[_vis("v_mc", "frame_000048.jpg", 48.0, "Fresh Milk Cream - 1/4 cup", ev_type="text_overlay", conf="high")],
            evidence_status="visual_only",
            confidence="medium",
            needs_manual_review=True,
        ),
        FusedIngredient(
            ingredient_id="ing_milk_phantom",
            canonical_name="Milk",
            original_name="Milk",
            original_names=["Milk"],
            quantity=None,
            unit=None,
            quantity_source="none",
            audio_evidence=[],
            visual_evidence=[_vis("v_m_ph", "frame_000048.jpg", 48.0, "White dairy liquid in bowl")],
            evidence_status="visual_only",
            confidence="low",
            needs_manual_review=True,
        ),
        # Intermediate mixture that should be separated from raw ingredients
        FusedIngredient(
            ingredient_id="ing_onion_paste",
            canonical_name="Roasted Onion Paste",
            original_name="Roasted Onion Paste",
            original_names=["Roasted Onion Paste"],
            quantity=None,
            unit=None,
            quantity_source="none",
            audio_evidence=[],
            visual_evidence=[_vis("v_paste", "frame_000042.jpg", 42.0, "Grinding roasted onions into smooth paste")],
            evidence_status="visual_only",
            confidence="medium",
            needs_manual_review=True,
        ),
    ]

    events = [
        # Preview & display events that MUST be excluded
        FusedCookingEvent(
            event_id="evt_prev",
            event_type="dish_preview",
            description="Finished tofu bowl shown at start of video.",
            timestamp_precision="frame_point",
            timestamp_start=3.0,
            timestamp_end=3.0,
            timestamp_note="Single preview frame",
            related_ingredients=[],
            preview_only_visual_elements=["Firm Tofu"],
            visual_evidence=[_vis("v_prev", "frame_000003.jpg", 3.0, "Finished bowl garnish")],
            evidence_status="visual_only",
            confidence="medium",
            needs_manual_review=True,
        ),
        FusedCookingEvent(
            event_id="evt_disp",
            event_type="ingredient_display",
            description="Whole spices displayed in small bowl without being added.",
            timestamp_precision="frame_point",
            timestamp_start=6.0,
            timestamp_end=6.0,
            timestamp_note="Hold/display frame",
            related_ingredients=["Salt"],
            visual_evidence=[_vis("v_disp", "frame_000006.jpg", 6.0, "Holding bowl")],
            evidence_status="visual_only",
            confidence="medium",
            needs_manual_review=True,
        ),
        FusedCookingEvent(
            event_id="evt_hold",
            event_type="cooking_action",
            description="Seasoning powder in a small bowl being held over the pan.",
            timestamp_precision="frame_point",
            timestamp_start=35.0,
            timestamp_end=35.0,
            timestamp_note="Held over pan without confirmed pouring",
            related_ingredients=["Salt"],
            visual_evidence=[_vis("v_hold", "frame_000035.jpg", 35.0, "Bowl held over pan")],
            evidence_status="visual_only",
            confidence="medium",
            needs_manual_review=True,
        ),
        # Audio chopping / roasting step
        FusedCookingEvent(
            event_id="evt_roast",
            event_type="cooking_action",
            description="Roast sesame seeds with onions and crumbled tofu.",
            timestamp_precision="segment_level",
            timestamp_start=10.0,
            timestamp_end=22.0,
            timestamp_note="Segment-level timing",
            related_ingredients=["Firm Tofu", "Sesame Seeds (White/Black)"],
            audio_evidence=[_aud("a1", "segment_1", 10.0, 22.0, "Roast sesame seeds with 50g crumbled tofu")],
            evidence_status="audio_only",
            confidence="high",
            needs_manual_review=False,
        ),
        # Redundant visual stirring covered by audio segment_1
        FusedCookingEvent(
            event_id="evt_stir",
            event_type="stirring",
            description="Stirring pan contents continuously.",
            timestamp_precision="frame_point",
            timestamp_start=15.0,
            timestamp_end=18.0,
            timestamp_note="Sampled frames",
            related_ingredients=[],
            visual_evidence=[_vis("v_stir", "frame_000015.jpg", 15.0, "Stirring pan")],
            evidence_status="visual_only",
            confidence="medium",
            needs_manual_review=True,
        ),
        # Grinding visual frames interleaved across an overlapping audio event at 40.5s
        FusedCookingEvent(
            event_id="evt_grind_1",
            event_type="cooking_action",
            description="Transferring roasted mixture into mixer grinder jar.",
            timestamp_precision="frame_point",
            timestamp_start=39.0,
            timestamp_end=39.0,
            timestamp_note="Frame at 39s",
            related_ingredients=["Sesame Seeds"],
            visual_evidence=[_vis("v_g1", "frame_000039.jpg", 39.0, "Mixture inside mixer jar")],
            evidence_status="visual_only",
            confidence="medium",
            needs_manual_review=True,
        ),
        FusedCookingEvent(
            event_id="evt_oil_pan",
            event_type="cooking_action",
            description="Heat a fresh pan with oil and add salt to taste.",
            timestamp_precision="segment_level",
            timestamp_start=40.5,
            timestamp_end=50.0,
            timestamp_note="Audio segment 3",
            related_ingredients=["Salt"],
            audio_evidence=[_aud("a_pan", "segment_3", 40.5, 50.0, "In a clean pan warm a little salt and oil.")],
            evidence_status="audio_only",
            confidence="high",
            needs_manual_review=False,
        ),
        FusedCookingEvent(
            event_id="evt_grind_2",
            event_type="cooking_action",
            description="Lid closed on mixer grinder and ground into smooth Roasted Onion Paste.",
            timestamp_precision="frame_point",
            timestamp_start=42.0,
            timestamp_end=42.0,
            timestamp_note="Frame at 42s",
            related_ingredients=["Roasted Onion Paste"],
            visual_evidence=[_vis("v_g2", "frame_000042.jpg", 42.0, "Smooth paste inside mixer jar")],
            evidence_status="visual_only",
            confidence="medium",
            needs_manual_review=True,
        ),
        # Final cubed tofu visual-only addition
        FusedCookingEvent(
            event_id="evt_add_cubes",
            event_type="adding_ingredient",
            description="Adding cubed Firm Tofu and Milk Cream.",
            timestamp_precision="frame_point",
            timestamp_start=60.0,
            timestamp_end=60.0,
            timestamp_note="Frame at 60s",
            related_ingredients=["Firm Tofu", "Milk Cream"],
            visual_evidence=[_vis("v_cubes", "frame_000060.jpg", 60.0, "Tofu cubes dropped in pan")],
            evidence_status="visual_only",
            confidence="medium",
            needs_manual_review=True,
        ),
    ]

    return FusionResult(
        job_id="generic-test-job-001",
        ingredients=ingredients,
        cooking_events=events,
        conflicts=[],
        unresolved_items=[],
        fusion_summary=_make_summary(ingredients=ingredients, events=events),
        verification_status="partially_verified",
    )


def _valid_mock_llm_response(prepared_anchors_count: int = 4) -> str:
    """Produce a valid grounded LlmFinalRecipeDraft JSON matching _build_generic_chana_fusion."""
    assert prepared_anchors_count == 4
    draft = {
        "recipe_title": "Sesame Tofu Masala",
        "description": "A sesame and roasted-onion style tofu curry prepared from the provided partial video evidence.",
        "numbered_instructions": [
            {
                "anchor_id": "step_anchor_1",
                "step_number": 1,
                "instruction": "Roast the sesame seeds along with 50 g of crumbled tofu while stirring.",
                "stage": "cooking",
                "ingredients_used": ["Sesame Seeds", "Firm Tofu"],
                "intermediate_mixtures_used": [],
            },
            {
                "anchor_id": "step_anchor_2",
                "step_number": 2,
                "instruction": "Transfer the roasted mixture to a mixer grinder jar and blend into a smooth paste (visual observation only).",
                "stage": "grinding",
                "ingredients_used": ["Sesame Seeds"],
                "intermediate_mixtures_used": ["Roasted Onion Paste"],
            },
            {
                "anchor_id": "step_anchor_3",
                "step_number": 3,
                "instruction": "Warm a clean pan and season with salt to taste (approx. a little under 1 tsp).",
                "stage": "tempering",
                "ingredients_used": ["Salt"],
                "intermediate_mixtures_used": [],
            },
            {
                "anchor_id": "step_anchor_4",
                "step_number": 4,
                "instruction": "Add the cubed firm tofu (200 g) and milk cream (1/4 cup) to the pan.",
                "stage": "cooking",
                "ingredients_used": ["Firm Tofu", "Milk Cream"],
                "intermediate_mixtures_used": [],
            },
        ],
        "visual_checkpoints": [
            {
                "anchor_id": "step_anchor_2",
                "step_number": 2,
                "description": "Roasted mixture is ground smoothly into Roasted Onion Paste in the mixer jar.",
                "timestamp": 42.0,
            },
            {
                "anchor_id": "step_anchor_4",
                "step_number": 4,
                "description": "Cubed tofu pieces and milk cream visible in the pan.",
                "timestamp": 60.0,
            },
        ],
        "missing_information": [
            "Total preparation time, cooking time, and servings are not specified.",
        ],
        "additional_uncertainty_notes": [],
    }
    return json.dumps(draft)


def test_deterministic_evidence_preparation_generic_recipe() -> None:
    fusion = _build_generic_chana_fusion()
    service = StructuredRecipeService()
    prepared = service.prepare_evidence(fusion, recipe_title="Sesame Tofu Masala")

    # Zero hardcoded Paneer assumptions; unsupported timings stay None
    assert prepared.recipe_title == "Sesame Tofu Masala"
    assert prepared.preparation_time is None
    assert prepared.cooking_time is None
    assert prepared.servings is None

    # Phantom "Milk" suppressed; intermediate mixture separated; ambiguous Sesame reconciled
    ing_names = [i.name for i in prepared.ingredients]
    assert "Milk" not in ing_names
    assert "Milk Cream" in ing_names
    assert "Roasted Onion Paste" not in ing_names
    assert ing_names.count("Sesame Seeds") == 1

    mix_names = [m.name for m in prepared.intermediate_mixtures]
    assert mix_names == ["Roasted Onion Paste"]

    # Forms & duplicate unit cleanup: 50g crumbled vs 200g unspecified/cubed preserved
    tofu = next(i for i in prepared.ingredients if i.name == "Firm Tofu")
    form_labels = [f.form for f in tofu.forms]
    assert "crumbled" in form_labels
    assert "cubed" in form_labels
    assert form_labels.count("crumbled") == 1
    assert any(f.form == "whole / unspecified form" and f.quantity == 200 for f in tofu.forms)
    assert tofu.quantity_status == "uncertain"
    assert not any(
        u.category == "missing_quantity" and u.subject == "Firm Tofu"
        for u in prepared.uncertainty_notes
    )

    # Approximate vs uncertain quantities preserved safely
    salt = next(i for i in prepared.ingredients if i.name == "Salt")
    assert salt.quantity_status == "approximate"
    sesame = next(i for i in prepared.ingredients if i.name == "Sesame Seeds")
    assert sesame.evidence_status == "uncertain"
    assert sesame.quantity_status == "uncertain"
    assert sesame.needs_verification is True

    # Substitution extracted from audio
    assert len(prepared.substitutions) == 1
    assert prepared.substitutions[0].primary_ingredient == "Sesame Seeds"
    assert "peanut paste" in prepared.substitutions[0].alternative.lower()

    # Chronological event consolidation: excluded preview/display/hold, merged stir, merged grinding across audio event
    assert prepared.excluded_event_ids == ["evt_prev", "evt_disp", "evt_hold"]
    assert len(prepared.event_anchors) == 4
    a1, a2, a3, a4 = prepared.event_anchors
    assert "evt_stir" in a1.source_event_ids
    assert a1.timestamp_precision == "mixed"
    assert a2.stage == "grinding"
    assert a2.source_event_ids == ["evt_grind_1", "evt_grind_2"]
    assert a2.timestamp_start == 39.0
    assert a2.timestamp_end == 42.0
    assert a2.timestamp_precision == "frame_point"
    assert a3.timestamp_start == 40.5
    assert a4.timestamp_start == 60.0


def test_single_llm_call_hybrid_recipe_generation() -> None:
    fusion = _build_generic_chana_fusion()
    calls: list[tuple[str, str]] = []

    def fake_llm(sys_prompt: str, user_prompt: str) -> str:
        calls.append((sys_prompt, user_prompt))
        return _valid_mock_llm_response(4)

    service = StructuredRecipeService(llm_caller=fake_llm)
    result = service.generate_recipe(fusion, recipe_title="Sesame Tofu Masala")

    assert len(calls) == 1  # Strictly single API request when valid
    assert result.recipe_title == "Sesame Tofu Masala"
    assert result.preparation_time is None
    assert result.cooking_time is None
    assert result.servings is None
    assert result.verification_status == "partially_verified"
    assert len(result.numbered_instructions) == 4
    assert [s.step_number for s in result.numbered_instructions] == [1, 2, 3, 4]
    assert result.numbered_instructions[1].stage == "grinding"
    assert result.numbered_instructions[1].timestamp_precision == "frame_point"
    assert all(cp.needs_visual_verification is True for cp in result.visual_checkpoints)


def test_rejects_hallucinated_ingredient_and_retries() -> None:
    fusion = _build_generic_chana_fusion()
    bad_payload = json.loads(_valid_mock_llm_response(4))
    bad_payload["numbered_instructions"][0]["ingredients_used"].append("Heavy Cream")

    call_count = 0

    def flaky_llm(_sys: str, user_prompt: str) -> str:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return json.dumps(bad_payload)
        assert "unsupported ingredient 'Heavy Cream'" in user_prompt
        return _valid_mock_llm_response(4)

    service = StructuredRecipeService(llm_caller=flaky_llm)
    result = service.generate_recipe(fusion, recipe_title="Sesame Tofu Masala")

    assert call_count == 2
    assert result.numbered_instructions[0].step_number == 1


def test_rejects_excluded_event_id_or_bad_checkpoint_timestamp() -> None:
    fusion = _build_generic_chana_fusion()
    service = StructuredRecipeService(llm_caller=lambda _s, _u: _valid_mock_llm_response(4))
    prepared = service.prepare_evidence(fusion, recipe_title="Sesame Tofu Masala")

    # 1. Referencing excluded dish_preview ID fails
    bad_preview = json.loads(_valid_mock_llm_response(4))
    bad_preview["numbered_instructions"][0]["anchor_id"] = "evt_prev"
    with pytest.raises(ValueError, match="excluded preview/display"):
        service.validate_and_ground_recipe(json.dumps(bad_preview), prepared, model_used="mock")

    # 2. Out-of-range checkpoint timestamp fails
    bad_ts = json.loads(_valid_mock_llm_response(4))
    bad_ts["visual_checkpoints"][0]["timestamp"] = 200.0
    with pytest.raises(ValueError, match="falls outside anchor"):
        service.validate_and_ground_recipe(json.dumps(bad_ts), prepared, model_used="mock")

    # 3. Visual checkpoint on audio-only anchor without visual frames fails
    bad_audio_cp = json.loads(_valid_mock_llm_response(4))
    bad_audio_cp["visual_checkpoints"].append(
        {"anchor_id": "step_anchor_3", "step_number": 3, "description": "Pan oil", "timestamp": 41.0}
    )
    with pytest.raises(ValueError, match="has no visual frame evidence"):
        service.validate_and_ground_recipe(json.dumps(bad_audio_cp), prepared, model_used="mock")

    # 4. Exhausted retries raises RuntimeError
    always_bad = json.loads(_valid_mock_llm_response(4))
    always_bad["numbered_instructions"] = always_bad["numbered_instructions"][:2]
    bad_service = StructuredRecipeService(
        llm_caller=lambda _s, _u: json.dumps(always_bad)
    )
    with pytest.raises(RuntimeError, match="failed validation after 3 attempts"):
        bad_service.generate_recipe(fusion, recipe_title="Sesame Tofu Masala")


def test_cli_prepare_only_roundtrip(tmp_path: Path) -> None:
    fusion = _build_generic_chana_fusion()
    in_path = tmp_path / "fusion.json"
    out_path = tmp_path / "prepared.json"
    in_path.write_text(fusion.model_dump_json(indent=2), encoding="utf-8")

    exit_code = generate_final_recipe.main(
        ["--input", str(in_path), "--title", "Sesame Tofu Masala", "--output", str(out_path), "--prepare-only"]
    )
    assert exit_code == 0
    assert out_path.exists()
    written = json.loads(out_path.read_text(encoding="utf-8"))
    assert written["recipe_title"] == "Sesame Tofu Masala"
    assert len(written["event_anchors"]) == 4
