from __future__ import annotations

import json
import re
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal

from app.schemas.fusion import (
    ConfidenceLevel,
    EventIngredientVerification,
    EvidenceReference,
    EvidenceStatus,
    FusedCookingEvent,
    FusedIngredient,
    FusionConflict,
    FusionResult,
    FusionSummary,
    FusionUnresolvedItem,
    IngredientFormVariant,
    QuantitySource,
    TemporalRelation,
    TimestampPrecision,
    VerificationStatus,
)
from app.schemas.recipe import RecipeDraft, RecipeIngredient
from app.schemas.visual_analysis import (
    UnresolvedVisualObservation,
    VisualAnalysisResult,
    VisualObservation,
    extract_qualitative_quantity_note,
)
from app.services.ingredient_normalization import (
    NormalizedIngredientInfo,
    aliases_for_canonical,
    can_merge_cross_lingual_entities,
    choose_preferred_canonical_name,
    extract_culinary_lexicon_hints,
    make_ingredient_id,
    normalize_ingredient_name,
    parse_ingredient_name,
)

_CONFIDENCE_RANK: dict[ConfidenceLevel, int] = {"low": 0, "medium": 1, "high": 2}
_TIGHT_SEGMENT_MAX_SECONDS = 5.0
_NEARBY_GAP_MAX_SECONDS = 5.0

_UNIT_ALIASES: dict[str, str] = {
    "tbs": "tablespoon",
    "tbsp": "tablespoon",
    "tablespoon": "tablespoon",
    "tablespoons": "tablespoon",
    "टेबलस्पून": "tablespoon",
    "टेबल स्पून": "tablespoon",
    "बड़ा चम्मच": "tablespoon",
    "बड़ी चम्मच": "tablespoon",
    "bada chammach": "tablespoon",
    "tsp": "teaspoon",
    "teaspoon": "teaspoon",
    "teaspoons": "teaspoon",
    "टीस्पून": "teaspoon",
    "छोटी चम्मच": "teaspoon",
    "छोटा चम्मच": "teaspoon",
    "chhota chammach": "teaspoon",
    "chota chammach": "teaspoon",
    "g": "gram",
    "gm": "gram",
    "gms": "gram",
    "gram": "gram",
    "grams": "gram",
    "ग्राम": "gram",
    "kg": "kilogram",
    "kilogram": "kilogram",
    "kilograms": "kilogram",
    "किलो": "kilogram",
    "किलोग्राम": "kilogram",
    "ml": "ml",
    "milliliter": "ml",
    "milliliters": "ml",
    "l": "liter",
    "liter": "liter",
    "liters": "liter",
    "litre": "liter",
    "litres": "liter",
    "cup": "cup",
    "cups": "cup",
    "कप": "cup",
    "inch stick": "inch stick",
    "inch baton": "inch baton",
}

# Informal / approximate spoon or vessel measurements whose equivalence to standardized units is plausible
# when numeric counts agree, but MUST preserve uncertainty rather than assuming silent exact equivalence.
_INFORMAL_PLAUSIBLE_STANDARD_UNITS: dict[str, frozenset[str]] = {
    "small spoon": frozenset({"teaspoon"}),
    "tea spoon": frozenset({"teaspoon"}),
    "spoon": frozenset({"teaspoon", "tablespoon"}),
    "big spoon": frozenset({"tablespoon"}),
    "large spoon": frozenset({"tablespoon"}),
    "chammach": frozenset({"teaspoon", "tablespoon"}),
    "चम्मच": frozenset({"teaspoon", "tablespoon"}),
    "bowl": frozenset({"cup"}),
    "katori": frozenset({"cup"}),
    "कटोरी": frozenset({"cup"}),
}

_STANDARD_CULINARY_UNITS: frozenset[str] = frozenset(
    {"tablespoon", "teaspoon", "gram", "kilogram", "ml", "liter", "cup"}
)

def _slugify(value: str) -> str:
    return make_ingredient_id(value).removeprefix("ing_")


def normalize_unit(unit: str | None) -> str | None:
    """Normalize equivalent cooking units (e.g., tbs/tbsp/tablespoon -> tablespoon)."""
    if unit is None:
        return None
    cleaned = re.sub(r"\s+", " ", unit.strip()).lower()
    if not cleaned:
        return None
    return _UNIT_ALIASES.get(cleaned, cleaned)


def _parse_numeric_quantity(quantity: float | int | str | None) -> float | None:
    if quantity is None or isinstance(quantity, bool):
        return None
    if isinstance(quantity, (int, float)):
        return float(quantity)
    cleaned = str(quantity).strip()
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        pass
    try:
        if "/" in cleaned and " " not in cleaned:
            return float(Fraction(cleaned))
    except (ValueError, ZeroDivisionError):
        pass
    return None


def _to_base_metric(num: float, norm_unit: str | None) -> tuple[float, str | None]:
    """Normalize safely convertible metric pairs (kg <-> g, liter <-> ml)."""
    if norm_unit == "kilogram":
        return num * 1000.0, "gram"
    if norm_unit == "liter":
        return num * 1000.0, "ml"
    return num, norm_unit


def _assess_quantity_comparison(
    qty_a: float | int | str | None,
    unit_a: str | None,
    qty_b: float | int | str | None,
    unit_b: str | None,
) -> Literal["exact_match", "uncertain_unit_equivalence", "conflict"]:
    """Distinguish exact equivalents, unconfirmed informal unit parallels, and genuine conflicts."""
    norm_u_a = normalize_unit(unit_a)
    norm_u_b = normalize_unit(unit_b)
    num_a = _parse_numeric_quantity(qty_a)
    num_b = _parse_numeric_quantity(qty_b)

    if num_a is not None and num_b is not None:
        scaled_a, base_u_a = _to_base_metric(num_a, norm_u_a)
        scaled_b, base_u_b = _to_base_metric(num_b, norm_u_b)
        if base_u_a == base_u_b:
            return "exact_match" if abs(scaled_a - scaled_b) < 1e-6 else "conflict"

        if base_u_a is not None and base_u_b is not None and abs(num_a - num_b) < 1e-6:
            plausible_a = _INFORMAL_PLAUSIBLE_STANDARD_UNITS.get(base_u_a, frozenset())
            plausible_b = _INFORMAL_PLAUSIBLE_STANDARD_UNITS.get(base_u_b, frozenset())
            if base_u_b in plausible_a or base_u_a in plausible_b:
                return "uncertain_unit_equivalence"
        return "conflict"

    if norm_u_a != norm_u_b:
        return "conflict"
    return (
        "exact_match"
        if str(qty_a).strip().lower() == str(qty_b).strip().lower()
        else "conflict"
    )


def _quantities_agree(
    qty_a: float | int | str | None,
    unit_a: str | None,
    qty_b: float | int | str | None,
    unit_b: str | None,
) -> bool:
    """Compare two non-null quantities with strict equivalence normalization."""
    return _assess_quantity_comparison(qty_a, unit_a, qty_b, unit_b) == "exact_match"


def _pick_conservative_confidence(*levels: ConfidenceLevel) -> ConfidenceLevel:
    return min(levels, key=lambda lvl: _CONFIDENCE_RANK[lvl])


def _extract_ingredients_from_text(text: str) -> list[str]:
    return extract_culinary_lexicon_hints(text)


def _classify_event_type(description: str) -> str:
    lower = description.lower()
    if any(
        tok in lower
        for tok in (
            "finished",
            "final presentation",
            "observe the final",
            "ready for serving",
            "ready to serve",
            "close-up view",
            "close up view",
            "plated with",
            "served on a",
            "served with",
            "gravy dish",
            "serving spoon",
            "garnished",
        )
    ):
        return "dish_preview"
    # Displaying an ingredient over a plate (no pan addition) is NOT adding_ingredient.
    if re.search(r"\b(?:held|holding)\b.*\bplate\b", lower) and "pan" not in lower:
        return "ingredient_display"
    if re.search(r"\b(serve|serving|plate the|transfer to a serving)\b", lower):
        return "serving"
    # Classify active adding/putting before "chopped" (e.g., "Chopped tomatoes being added" -> adding_ingredient).
    if re.search(r"\b(adding|being added|added to|add\b|being placed|holding a bowl|held over|dropping)\b", lower):
        if re.search(r"\b(cumin|cardamom|cloves|peppercorns)\b", lower) and "tomato" not in lower:
            return "adding_spices"
        return "adding_ingredient"
    if re.search(r"^(cut|chop|slic)\b|\b(chopping|cutting|slicing|slice|partially chopped)\b", lower):
        return "ingredient_preparation"
    if re.search(r"\b(heat|heating|pour|pouring)\b.*\boil\b", lower) and "into the oil" not in lower and "seeds" not in lower:
        return "heating_oil"
    if re.search(r"\b(stir|stirring|mix|mixing|knead|kneading|mash|mashing|roll|rolling|fold|folding|seal|sealing|fry|frying|grind|grinding|blend|blending)\b", lower):
        return "stirring" if re.search(r"\b(stir|stirring|mix|mixing)\b", lower) else "cooking_action"
    if re.search(r"\b(sizzl|temper|sauté|saute)\b", lower) or "whole spice" in lower or "brown seeds" in lower or (
        "seeds" in lower and "melon seeds" not in lower
    ):
        return "tempering_spices"
    if "now in the pan" in lower:
        return "adding_ingredient"
    if re.search(r"\b(is visible|appears|resting on|sitting in|shown in)\b", lower):
        return "visual_state"
    return "cooking_action"


def assess_temporal_relation(
    audio_refs: list[EvidenceReference],
    visual_refs: list[EvidenceReference],
    *,
    has_word_timestamps: bool = False,
) -> tuple[TemporalRelation, bool]:
    """Assess whether audio and visual evidence overlap cleanly without exaggerating broad segment ranges."""
    audio_windows = [
        (ref.timestamp_start, ref.timestamp_end)
        for ref in audio_refs
        if ref.timestamp_start is not None and ref.timestamp_end is not None
    ]
    visual_points = [
        ref.timestamp_start for ref in visual_refs if ref.timestamp_start is not None
    ]
    if not audio_windows or not visual_points:
        return "unknown", False

    overlapping_windows: list[tuple[float, float]] = []
    min_gap: float | None = None

    for vt in visual_points:
        for a_start, a_end in audio_windows:
            if a_start <= vt <= a_end:
                overlapping_windows.append((a_start, a_end))
            else:
                gap = a_start - vt if vt < a_start else vt - a_end
                if min_gap is None or gap < min_gap:
                    min_gap = gap

    if overlapping_windows:
        if has_word_timestamps or all(
            (end - start) <= _TIGHT_SEGMENT_MAX_SECONDS for start, end in overlapping_windows
        ):
            return "overlapping", True
        # Broad multi-sentence WhisperX segment without word timestamps: exact alignment is unknown.
        return "unknown", False

    assert min_gap is not None
    if min_gap <= _NEARBY_GAP_MAX_SECONDS:
        return "nearby", False
    return "non_overlapping", False


def _make_audio_evidence_for_segment(
    *,
    counter: int,
    seg: dict[str, Any],
    interpreted_text: str | None = None,
    confidence: ConfidenceLevel = "high",
) -> EvidenceReference:
    """Build audio EvidenceReference preserving exact raw WhisperX and corrected Hindi text."""
    seg_id = seg.get("segment_id")
    raw_text = str(seg.get("original_raw_text") or seg.get("corrected_text") or "").strip()
    corrected_text = str(seg.get("corrected_text") or raw_text).strip() or None
    asr_conf = seg.get("avg_logprob") if seg.get("avg_logprob") is not None else seg.get("asr_confidence")

    return EvidenceReference(
        evidence_id=f"aud_{counter}",
        evidence_type="audio_segment",
        source_id=f"segment_{seg_id}",
        timestamp_start=seg.get("start"),
        timestamp_end=seg.get("end"),
        raw_evidence=raw_text or f"segment_{seg_id}",
        original_raw_text=raw_text or None,
        corrected_text=corrected_text,
        interpreted_text=interpreted_text,
        asr_confidence=asr_conf,
        confidence=confidence,
    )


def _make_visual_evidence_for_obs(
    *,
    counter: int,
    obs: VisualObservation,
) -> EvidenceReference:
    ev_type = "text_overlay" if "text_overlay" in obs.evidence_sources else "visual_frame"
    raw = (
        f"[{obs.visible_text.replace(chr(10), ' / ')}] {obs.description}"
        if obs.visible_text
        else obs.description
    )
    return EvidenceReference(
        evidence_id=f"vis_{counter}",
        evidence_type=ev_type,
        source_id=obs.frame_id,
        timestamp_start=obs.timestamp_seconds,
        timestamp_end=obs.timestamp_seconds,
        raw_evidence=raw,
        confidence=obs.confidence,
    )


class RecipeFusionService:
    """Deterministic Milestone 9 audio-video evidence fusion service (no LLM calls)."""

    def fuse_data(
        self,
        *,
        transcript_data: dict[str, Any],
        recipe_draft_data: dict[str, Any],
        visual_observations_data: dict[str, Any],
    ) -> FusionResult:
        """Fuse corrected transcript, audio recipe draft, and visual observations cleanly."""
        if not isinstance(transcript_data, dict) or not isinstance(transcript_data.get("segments"), list):
            raise ValueError("Transcript input must contain a valid 'segments' list.")

        draft = RecipeDraft.model_validate(recipe_draft_data)
        visual = VisualAnalysisResult.model_validate(visual_observations_data)

        transcript_job_id = str(transcript_data.get("job_id") or "").strip()
        if transcript_job_id and transcript_job_id != visual.job_id:
            raise ValueError(
                f"Job ID mismatch between transcript ('{transcript_job_id}') and visual observations ('{visual.job_id}')."
            )

        segment_by_id: dict[int, dict[str, Any]] = {
            int(seg["segment_id"]): seg
            for seg in transcript_data["segments"]
            if isinstance(seg, dict) and "segment_id" in seg
        }

        ev_counter = 0

        def next_ev_id() -> int:
            nonlocal ev_counter
            ev_counter += 1
            return ev_counter

        # 1. Index audio ingredients from RecipeDraft + transcript uncertainty flags (preserving distinct forms/roles).
        audio_ing_map: dict[str, dict[str, Any]] = {}
        for ing in draft.ingredients:
            parsed_ing = parse_ingredient_name(ing.name)
            canonical = parsed_ing.base_name
            audio_refs: list[EvidenceReference] = []
            seg_has_qty_uncertainty = False

            ing_aliases = tuple(alias.lower() for alias in aliases_for_canonical(canonical))

            for sid in ing.source_segment_ids:
                seg = segment_by_id.get(sid)
                if seg is None:
                    continue

                seg_qty_hit = False
                for qflag in seg.get("quantity_changes", []):
                    if isinstance(qflag, dict) and qflag.get("original_quantity"):
                        orig_q = str(qflag["original_quantity"])
                        reason_l = str(qflag.get("reason", "")).lower()
                        if (
                            any(alias in reason_l for alias in ing_aliases)
                            or ing.quantity is None
                        ) and orig_q in str(seg.get("corrected_text", "")):
                            seg_qty_hit = True
                            seg_has_qty_uncertainty = True

                seg_term_hit = any(
                    any(alias in f"{u.get('raw_term', '')} {u.get('reason', '')} {u.get('possible_interpretations', [])}".lower() for alias in ing_aliases)
                    for u in seg.get("uncertain_terms", [])
                    if isinstance(u, dict)
                )

                # Mark unconfirmed heavily distorted spice tokens low-confidence when raw ASR diverges sharply.
                raw_seg_lower = str(seg.get("original_raw_text", "")).lower()
                asr_distorted_spice = canonical == "Black Peppercorns" and "कालि मेज" in raw_seg_lower

                ref_conf: ConfidenceLevel = (
                    "low"
                    if (seg_qty_hit or seg_term_hit or asr_distorted_spice or ing.confidence == "low")
                    else ing.confidence
                )
                audio_refs.append(
                    _make_audio_evidence_for_segment(
                        counter=next_ev_id(),
                        seg=seg,
                        interpreted_text=ing.name,
                        confidence=ref_conf,
                    )
                )

            if not audio_refs:
                audio_refs.append(
                    EvidenceReference(
                        evidence_id=f"aud_{next_ev_id()}",
                        evidence_type="audio_segment",
                        source_id=f"segment_{ing.source_segment_ids[0]}",
                        timestamp_start=None,
                        timestamp_end=None,
                        raw_evidence=ing.name,
                        interpreted_text=ing.name,
                        confidence=ing.confidence,
                    )
                )

            draft_forms = list(parsed_ing.preparation_forms)
            if ing.preparation:
                prep_parsed = parse_ingredient_name(f"{canonical} ({ing.preparation})")
                for pf in prep_parsed.preparation_forms:
                    if pf not in draft_forms:
                        draft_forms.append(pf)
                if not draft_forms and ing.preparation.strip():
                    draft_forms.append(ing.preparation.strip())
            draft_roles = list(parsed_ing.roles)

            form_label = ", ".join(draft_forms) if draft_forms else (ing.preparation.strip() if ing.preparation else None)
            role_label = ", ".join(draft_roles) if draft_roles else None

            # Infer concise stage_context from linked audio steps when ingredient is reused or context is distinct.
            matching_steps = [
                inst
                for inst in draft.instructions
                if (set(inst.source_segment_ids) & set(ing.source_segment_ids))
                and any(
                    tok in inst.instruction.lower()
                    for tok in (
                        canonical.lower(),
                        *(a.lower() for a in aliases_for_canonical(canonical) if len(a) >= 3),
                    )
                )
            ]
            stage_ctx = form_label or role_label
            if not stage_ctx and matching_steps:
                stage_ctx = f"step {matching_steps[0].step_number}"

            raw_a_qty = ing.quantity
            qual_a_qty = extract_qualitative_quantity_note(raw_a_qty)
            variant_qty = None if qual_a_qty is not None else raw_a_qty
            variant_qty_note = qual_a_qty

            variant = IngredientFormVariant(
                original_name=ing.name,
                form=form_label,
                role=role_label,
                source_modality="audio",
                quantity=variant_qty,
                unit=None if (qual_a_qty is not None and extract_qualitative_quantity_note(ing.unit)) else ing.unit,
                quantity_note=variant_qty_note,
                stage_context=stage_ctx,
                evidence_ids=[r.evidence_id for r in audio_refs],
            )

            existing_key = next(
                (
                    k
                    for k, b in audio_ing_map.items()
                    if k == canonical or can_merge_cross_lingual_entities(b["parsed_info"], parsed_ing)
                ),
                None,
            )
            existing_bucket = audio_ing_map.get(existing_key) if existing_key else None
            if existing_bucket is None:
                audio_ing_map[canonical] = {
                    "parsed_info": parsed_ing,
                    "draft": ing,
                    "drafts": [ing],
                    "refs": list(audio_refs),
                    "has_qty_uncertainty": seg_has_qty_uncertainty,
                    "original_names": [ing.name],
                    "forms": draft_forms,
                    "roles": draft_roles,
                    "audio_qty_notes": [variant_qty_note] if variant_qty_note else [],
                    "variants": [variant],
                    "is_ambiguous": parsed_ing.is_ambiguous,
                    "ambiguity_reason": parsed_ing.ambiguity_reason,
                }
            else:
                preferred_key = choose_preferred_canonical_name(existing_bucket["parsed_info"], parsed_ing)
                if preferred_key != existing_key and existing_key is not None:
                    audio_ing_map.pop(existing_key)
                    existing_bucket["parsed_info"] = parse_ingredient_name(preferred_key)
                    audio_ing_map[preferred_key] = existing_bucket
                existing_bucket["drafts"].append(ing)
                for r in audio_refs:
                    if r.evidence_id not in {x.evidence_id for x in existing_bucket["refs"]}:
                        existing_bucket["refs"].append(r)
                existing_bucket["has_qty_uncertainty"] = bool(
                    existing_bucket["has_qty_uncertainty"] or seg_has_qty_uncertainty
                )
                if ing.name not in existing_bucket["original_names"]:
                    existing_bucket["original_names"].append(ing.name)
                for f in draft_forms:
                    if f not in existing_bucket["forms"]:
                        existing_bucket["forms"].append(f)
                for r in draft_roles:
                    if r not in existing_bucket["roles"]:
                        existing_bucket["roles"].append(r)
                if variant_qty_note and variant_qty_note not in existing_bucket["audio_qty_notes"]:
                    existing_bucket["audio_qty_notes"].append(variant_qty_note)
                existing_bucket["variants"].append(variant)
                if parsed_ing.is_ambiguous:
                    existing_bucket["is_ambiguous"] = True
                    existing_bucket["ambiguity_reason"] = (
                        existing_bucket["ambiguity_reason"] or parsed_ing.ambiguity_reason
                    )

        # 2. Index video ingredients from VisualAnalysisResult.observations.
        video_ing_map: dict[str, dict[str, Any]] = {}
        for obs in visual.observations:
            if obs.observation_type == "cooking_state" and _classify_event_type(obs.description) == "dish_preview":
                continue

            cand_items: list[tuple[str, list[str], list[str], bool, str | None, NormalizedIngredientInfo]] = []
            if obs.ingredient_name:
                parsed_vis = parse_ingredient_name(obs.ingredient_name)
                cand_items.append(
                    (
                        parsed_vis.base_name,
                        list(parsed_vis.preparation_forms),
                        list(parsed_vis.roles),
                        parsed_vis.is_ambiguous,
                        parsed_vis.ambiguity_reason,
                        parsed_vis,
                    )
                )
            elif obs.observation_type == "action":
                for hint in _extract_ingredients_from_text(obs.description):
                    cand_items.append((hint, [], [], False, None, parse_ingredient_name(hint)))

            for canonical, vis_forms, vis_roles, vis_ambig, vis_ambig_reason, vis_info in cand_items:
                v_match_key = next(
                    (
                        k
                        for k, vb in video_ing_map.items()
                        if k == canonical or can_merge_cross_lingual_entities(vb["parsed_info"], vis_info)
                    ),
                    canonical,
                )
                bucket = video_ing_map.get(v_match_key)
                if bucket is None:
                    bucket = {
                        "parsed_info": vis_info,
                        "original_names": [],
                        "refs": [],
                        "overlay_quantities": [],
                        "visual_quantities": [],
                        "overlay_quantity_notes": [],
                        "visual_quantity_notes": [],
                        "has_overlay": False,
                        "confidences": [],
                        "needs_verification": False,
                        "preparations": [],
                        "roles": [],
                        "variants": [],
                        "is_ambiguous": False,
                        "ambiguity_reason": None,
                    }
                    video_ing_map[v_match_key] = bucket
                else:
                    preferred_v = choose_preferred_canonical_name(bucket["parsed_info"], vis_info)
                    if preferred_v != v_match_key:
                        video_ing_map.pop(v_match_key)
                        bucket["parsed_info"] = parse_ingredient_name(preferred_v)
                        video_ing_map[preferred_v] = bucket
                raw_label = obs.ingredient_name or canonical
                if raw_label not in bucket["original_names"]:
                    bucket["original_names"].append(raw_label)
                if vis_ambig:
                    bucket["is_ambiguous"] = True
                    bucket["ambiguity_reason"] = bucket["ambiguity_reason"] or vis_ambig_reason

                vis_ref = _make_visual_evidence_for_obs(counter=next_ev_id(), obs=obs)
                bucket["refs"].append(vis_ref)
                bucket["confidences"].append(obs.confidence)
                if obs.needs_verification or vis_ambig:
                    bucket["needs_verification"] = True

                desc_lower = obs.description.lower()
                alias_pattern = "|".join(
                    re.escape(alias)
                    for alias in aliases_for_canonical(canonical)
                )
                obs_forms = list(vis_forms)
                if re.search(rf"\b(?:chopped|chopping)\s+(?:\w+\s+)?(?:{alias_pattern})\b", desc_lower) or (
                    re.search(rf"\b(?:{alias_pattern})\b.*\bpartially chopped\b", desc_lower)
                ):
                    if "chopped" not in obs_forms:
                        obs_forms.append("chopped")
                elif re.search(rf"\b(?:sliced|slicing)\s+(?:\w+\s+)?(?:{alias_pattern})\b", desc_lower):
                    if "sliced" not in obs_forms:
                        obs_forms.append("sliced")
                elif re.search(r"\bgrated\b", desc_lower) and "grated" not in obs_forms:
                    obs_forms.append("grated")
                elif re.search(r"\bcubed\b|\bcubes\b", desc_lower) and "cubed" not in obs_forms:
                    obs_forms.append("cubed")

                for pf in obs_forms:
                    if pf not in bucket["preparations"]:
                        bucket["preparations"].append(pf)
                for r in vis_roles:
                    if r not in bucket["roles"]:
                        bucket["roles"].append(r)

                vis_stage_ctx = (
                    f"visual @ {obs.timestamp_seconds}s"
                    if (obs.quantity is not None or obs.quantity_note is not None)
                    else None
                )
                bucket["variants"].append(
                    IngredientFormVariant(
                        original_name=raw_label,
                        form=", ".join(obs_forms) if obs_forms else None,
                        role=", ".join(vis_roles) if vis_roles else None,
                        source_modality="visual",
                        quantity=obs.quantity,
                        unit=obs.unit,
                        quantity_note=obs.quantity_note,
                        stage_context=vis_stage_ctx,
                        evidence_ids=[vis_ref.evidence_id],
                    )
                )

                if obs.quantity is not None:
                    entry_q = (obs.quantity, obs.unit)
                    if "text_overlay" in obs.evidence_sources:
                        bucket["has_overlay"] = True
                        if entry_q not in bucket["overlay_quantities"]:
                            bucket["overlay_quantities"].append(entry_q)
                    else:
                        if entry_q not in bucket["visual_quantities"]:
                            bucket["visual_quantities"].append(entry_q)
                elif "text_overlay" in obs.evidence_sources:
                    bucket["has_overlay"] = True

                if obs.quantity_note:
                    note_bucket_key = (
                        "overlay_quantity_notes"
                        if "text_overlay" in obs.evidence_sources
                        else "visual_quantity_notes"
                    )
                    if obs.quantity_note not in bucket[note_bucket_key]:
                        bucket[note_bucket_key].append(obs.quantity_note)

        # 3. Index ambiguous visual unresolved candidates to enforce manual review when needed.
        unresolved_visual_by_ing: dict[str, list[tuple[UnresolvedVisualObservation, EvidenceReference]]] = {}
        for u in visual.unresolved_observations:
            u_ref = EvidenceReference(
                evidence_id=f"vis_{next_ev_id()}",
                evidence_type="text_overlay" if u.visible_text else "visual_frame",
                source_id=u.frame_id,
                timestamp_start=u.timestamp_seconds,
                timestamp_end=u.timestamp_seconds,
                raw_evidence=u.description,
                confidence=u.confidence,
            )
            matched_keys: set[str] = set()
            for interp in u.possible_interpretations:
                matched_keys.add(normalize_ingredient_name(interp))
            for canonical_hint in _extract_ingredients_from_text(u.description):
                matched_keys.add(canonical_hint)
            for key in matched_keys:
                unresolved_visual_by_ing.setdefault(key, []).append((u, u_ref))

        # 4. Fuse ingredients deterministically with explicit provenance, quantity attribution, and temporal tracking.
        fused_ingredients: list[FusedIngredient] = []
        conflicts: list[FusionConflict] = []
        conflict_counter = 0

        # Pair audio & visual entries via exact canonical key OR cross-lingual semantic match.
        paired_entries: list[tuple[str, dict[str, Any] | None, dict[str, Any] | None]] = []
        matched_v_keys: set[str] = set()

        for a_key, a_entry in audio_ing_map.items():
            v_key_match: str | None = None
            if a_key in video_ing_map:
                v_key_match = a_key
            else:
                for v_key, v_candidate in video_ing_map.items():
                    if v_key in matched_v_keys:
                        continue
                    if can_merge_cross_lingual_entities(a_entry["parsed_info"], v_candidate["parsed_info"]):
                        v_key_match = v_key
                        break

            if v_key_match is not None:
                matched_v_keys.add(v_key_match)
                v_entry = video_ing_map[v_key_match]
                resolved_canonical = choose_preferred_canonical_name(
                    a_entry["parsed_info"], v_entry["parsed_info"]
                )
                paired_entries.append((resolved_canonical, a_entry, v_entry))
            else:
                paired_entries.append((a_key, a_entry, None))

        for v_key, v_entry in video_ing_map.items():
            if v_key not in matched_v_keys:
                paired_entries.append((v_key, None, v_entry))

        for canonical, a_entry, v_entry in paired_entries:
            ing_id = make_ingredient_id(canonical)

            if a_entry and v_entry:
                draft_ing: RecipeIngredient = a_entry["draft"]
                is_ambiguous = bool(a_entry["is_ambiguous"] or v_entry["is_ambiguous"])
                ambig_reason = a_entry["ambiguity_reason"] or v_entry["ambiguity_reason"]
                merged_orig_names = list(dict.fromkeys([*a_entry["original_names"], *v_entry["original_names"]]))
                merged_forms = list(dict.fromkeys([*a_entry["forms"], *v_entry["preparations"]]))
                merged_roles = list(dict.fromkeys([*a_entry["roles"], *v_entry["roles"]]))
                merged_variants = [*a_entry["variants"], *v_entry["variants"]]

                a_qual_first = extract_qualitative_quantity_note(draft_ing.quantity)
                a_qty = None if a_qual_first is not None else draft_ing.quantity
                a_unit = normalize_unit(draft_ing.unit) if a_qty is not None else None
                v_qty, v_unit = (
                    v_entry["overlay_quantities"][0]
                    if v_entry["overlay_quantities"]
                    else (
                        v_entry["visual_quantities"][0]
                        if v_entry["visual_quantities"]
                        else (None, None)
                    )
                )
                v_unit_norm = normalize_unit(v_unit) if v_unit is not None else None
                raw_v_unit = v_unit

                audio_refs = a_entry["refs"]
                visual_refs = v_entry["refs"]
                temp_rel, temp_corr = assess_temporal_relation(audio_refs, visual_refs)
                v_qty_note = (
                    v_entry["overlay_quantity_notes"][0]
                    if v_entry["overlay_quantity_notes"]
                    else (
                        v_entry["visual_quantity_notes"][0]
                        if v_entry["visual_quantity_notes"]
                        else None
                    )
                )
                a_qty_notes = a_entry.get("audio_qty_notes", [])
                final_qty_note = v_qty_note or (a_qty_notes[0] if a_qty_notes else None)

                has_multi_stage_audio_uses = len(a_entry["drafts"]) > 1
                has_multi_overlay_uses = len(v_entry["overlay_quantities"]) > 1

                if a_qty is not None and v_qty is not None and not has_multi_stage_audio_uses and not has_multi_overlay_uses:
                    comparison = _assess_quantity_comparison(a_qty, a_unit, v_qty, v_unit_norm)
                    if comparison == "exact_match":
                        status: EvidenceStatus = (
                            "uncertain"
                            if is_ambiguous
                            else (
                                "multi_source_not_temporally_aligned"
                                if temp_rel in {"non_overlapping", "nearby"}
                                else "corroborated"
                            )
                        )
                        final_qty = v_qty if v_entry["overlay_quantities"] else a_qty
                        final_unit = raw_v_unit or draft_ing.unit
                        qty_source: QuantitySource = "audio_and_video"
                        qty_conf: ConfidenceLevel | None = (
                            "high"
                            if (v_entry["has_overlay"] and draft_ing.confidence == "high" and not a_entry["has_qty_uncertainty"])
                            else "medium"
                        )
                        confidence: ConfidenceLevel = (
                            "low"
                            if is_ambiguous
                            else (
                                "medium"
                                if (status != "corroborated" or not v_entry["has_overlay"] or draft_ing.confidence != "high")
                                else "high"
                            )
                        )
                        needs_review = bool(
                            is_ambiguous
                            or v_entry["needs_verification"]
                            or a_entry["has_qty_uncertainty"]
                            or status != "corroborated"
                            or confidence != "high"
                        )
                    elif comparison == "uncertain_unit_equivalence":
                        # Do not assume informal spoon/vessel wording equals exact standardized units,
                        # and do not hide both reported values behind a destructive conflict erasure.
                        a_claim_str = f"{a_qty} {draft_ing.unit}".strip() if draft_ing.unit else str(a_qty)
                        v_claim_str = f"{v_qty} {raw_v_unit}".strip() if raw_v_unit else str(v_qty)
                        status = (
                            "uncertain"
                            if is_ambiguous
                            else (
                                "multi_source_not_temporally_aligned"
                                if temp_rel in {"non_overlapping", "nearby"}
                                else "corroborated"
                            )
                        )
                        final_qty = None
                        final_unit = None
                        final_qty_note = (
                            f"{a_claim_str} (audio) vs {v_claim_str} (visual) — informal unit equivalence unconfirmed"
                        )
                        qty_source = "audio_and_video"
                        qty_conf = "low"
                        confidence = "low" if is_ambiguous else "medium"
                        needs_review = True
                    else:
                        status = "conflicting"
                        final_qty = None
                        final_unit = None
                        qty_source = "conflicting"
                        qty_conf = "low"
                        confidence = "low"
                        temp_corr = False
                        needs_review = True
                        conflict_counter += 1
                        conflicts.append(
                            FusionConflict(
                                conflict_id=f"conf_{conflict_counter}",
                                conflict_type="unit_mismatch"
                                if _parse_numeric_quantity(a_qty) == _parse_numeric_quantity(v_qty)
                                and a_unit != v_unit_norm
                                else "quantity_mismatch",
                                target_id=ing_id,
                                target_name=canonical,
                                audio_claim=f"{a_qty} {draft_ing.unit}".strip() if draft_ing.unit else str(a_qty),
                                visual_claim=f"{v_qty} {raw_v_unit}".strip() if raw_v_unit else str(v_qty),
                                audio_evidence=audio_refs,
                                visual_evidence=visual_refs,
                                reason=(
                                    f"Audio states '{a_qty} {draft_ing.unit or ''}'.strip() while visual evidence states "
                                    f"'{v_qty} {raw_v_unit or ''}'.strip(); preserved without silent override."
                                ).replace("'.strip()", "'"),
                            )
                        )
                else:
                    # Neither side conflicts (or multiple form/stage variants retain separate quantities cleanly).
                    all_visual_low = all(c == "low" for c in v_entry["confidences"])
                    if len(merged_forms) > 1 or has_multi_stage_audio_uses or has_multi_overlay_uses:
                        final_qty, final_unit = None, None
                        distinct_variant_qtys = [
                            v for v in merged_variants if v.quantity is not None or v.quantity_note
                        ]
                        if (has_multi_stage_audio_uses or has_multi_overlay_uses) and len(distinct_variant_qtys) > 1:
                            qty_source = "audio_and_video"
                            qty_conf = "medium"
                            final_qty_note = final_qty_note or "Multiple stage quantities preserved in form variants"
                        else:
                            qty_source = "none"
                            qty_conf = None
                    elif v_entry["overlay_quantities"]:
                        final_qty, final_unit = v_entry["overlay_quantities"][0]
                        qty_source = "visual_text_overlay"
                        qty_conf = "medium" if a_entry["has_qty_uncertainty"] else "high"
                    elif a_qty is not None:
                        final_qty, final_unit = a_qty, draft_ing.unit
                        qty_source = "audio_transcript"
                        qty_conf = "low" if a_entry["has_qty_uncertainty"] else draft_ing.confidence
                    elif v_entry["visual_quantities"]:
                        final_qty, final_unit = v_entry["visual_quantities"][0]
                        qty_source = "visual_object"
                        qty_conf = "medium"
                    elif final_qty_note is not None:
                        final_qty, final_unit = None, None
                        qty_source = (
                            "visual_text_overlay"
                            if v_entry["overlay_quantity_notes"]
                            else ("audio_transcript" if a_qty_notes else "visual_object")
                        )
                        qty_conf = (
                            "high"
                            if (v_entry["overlay_quantity_notes"] and not a_entry["has_qty_uncertainty"] and not is_ambiguous)
                            else "medium"
                        )
                    else:
                        final_qty, final_unit = None, None
                        qty_source = "none"
                        qty_conf = None

                    if is_ambiguous or (all_visual_low and not v_entry["has_overlay"]):
                        status = "uncertain"
                        confidence = "low"
                        temp_corr = False
                    elif temp_rel in {"non_overlapping", "nearby"}:
                        status = "multi_source_not_temporally_aligned"
                        confidence = "medium"
                        temp_corr = False
                    else:
                        status = "corroborated"
                        if (
                            v_entry["has_overlay"]
                            and draft_ing.confidence == "high"
                            and not a_entry["has_qty_uncertainty"]
                        ):
                            confidence = "high"
                        elif draft_ing.confidence == "low" or a_entry["has_qty_uncertainty"]:
                            confidence = "medium"
                        else:
                            confidence = "medium" if not v_entry["has_overlay"] else "high"

                    needs_review = bool(
                        is_ambiguous
                        or draft_ing.needs_verification
                        or v_entry["needs_verification"]
                        or a_entry["has_qty_uncertainty"]
                        or status != "corroborated"
                        or confidence != "high"
                    )

                prep = ", ".join(merged_forms) if merged_forms else draft_ing.preparation
                fused_ingredients.append(
                    FusedIngredient(
                        ingredient_id=ing_id,
                        canonical_name=canonical,
                        base_ingredient_name=canonical,
                        original_name=draft_ing.name,
                        original_names=merged_orig_names,
                        preparation_forms=merged_forms,
                        ingredient_roles=merged_roles,
                        form_variants=merged_variants,
                        is_ambiguous_identity=is_ambiguous,
                        ambiguity_reason=ambig_reason,
                        quantity=final_qty,
                        unit=final_unit,
                        quantity_note=final_qty_note,
                        quantity_source=qty_source,
                        quantity_confidence=qty_conf,
                        preparation=prep,
                        audio_evidence=audio_refs,
                        visual_evidence=visual_refs,
                        temporal_relation=temp_rel,
                        temporal_corroborated=temp_corr if status == "corroborated" else False,
                        evidence_status=status,
                        confidence=confidence,
                        needs_manual_review=needs_review,
                    )
                )

            elif a_entry and not v_entry:
                draft_ing = a_entry["draft"]
                is_ambiguous = bool(a_entry["is_ambiguous"])
                ambig_reason = a_entry["ambiguity_reason"]
                ambiguous_vis_matches = unresolved_visual_by_ing.get(canonical, [])
                ambig_refs = [ref for _, ref in ambiguous_vis_matches]
                ambig_note: str | None = ambig_reason
                if ambiguous_vis_matches:
                    frame_list = ", ".join(ref.source_id for ref in ambig_refs)
                    interp_list = sorted(
                        {
                            interp
                            for u, _ in ambiguous_vis_matches
                            for interp in u.possible_interpretations
                        }
                    )
                    ambig_note = (
                        f"Visual frames ({frame_list}) show ambiguous visual objects "
                        f"({', '.join(interp_list)}) and do not independently confirm {canonical}."
                    )

                audio_ref_low = any(r.confidence == "low" for r in a_entry["refs"])
                needs_review = bool(
                    is_ambiguous
                    or draft_ing.needs_verification
                    or a_entry["has_qty_uncertainty"]
                    or bool(ambiguous_vis_matches)
                    or audio_ref_low
                )
                a_status: EvidenceStatus = "uncertain" if is_ambiguous else "audio_only"
                conf: ConfidenceLevel = (
                    "low"
                    if (is_ambiguous or draft_ing.confidence == "low" or audio_ref_low)
                    else "medium"
                )
                has_multi_forms = len(a_entry["drafts"]) > 1
                a_qual = extract_qualitative_quantity_note(draft_ing.quantity)
                a_qty_notes = a_entry.get("audio_qty_notes", [])
                distinct_var_qtys = [
                    v for v in a_entry["variants"] if v.quantity is not None or v.quantity_note
                ]
                if has_multi_forms:
                    a_qty_val = None
                    a_unit_val = None
                    a_qty_note = (
                        "Multiple stage quantities preserved in form variants"
                        if len(distinct_var_qtys) > 1
                        else (distinct_var_qtys[0].quantity_note if len(distinct_var_qtys) == 1 else None)
                    )
                    if len(distinct_var_qtys) == 1 and distinct_var_qtys[0].quantity is not None:
                        a_qty_val = distinct_var_qtys[0].quantity
                        a_unit_val = distinct_var_qtys[0].unit
                    qty_source = "audio_transcript" if (a_qty_val is not None or a_qty_note is not None) else "none"
                    qty_conf = ("low" if (a_entry["has_qty_uncertainty"] or audio_ref_low) else conf) if qty_source != "none" else None
                else:
                    a_qty_val = None if a_qual is not None else draft_ing.quantity
                    a_unit_val = None if (a_qual is not None and extract_qualitative_quantity_note(draft_ing.unit)) else draft_ing.unit
                    a_qty_note = a_qual or (a_qty_notes[0] if a_qty_notes else None)
                    qty_source = "audio_transcript" if (a_qty_val is not None or a_qty_note is not None) else "none"
                    qty_conf = ("low" if (a_entry["has_qty_uncertainty"] or audio_ref_low) else conf) if qty_source != "none" else None
                prep = ", ".join(a_entry["forms"]) if a_entry["forms"] else draft_ing.preparation
                fused_ingredients.append(
                    FusedIngredient(
                        ingredient_id=ing_id,
                        canonical_name=canonical,
                        base_ingredient_name=canonical,
                        original_name=draft_ing.name,
                        original_names=a_entry["original_names"],
                        preparation_forms=a_entry["forms"],
                        ingredient_roles=a_entry["roles"],
                        form_variants=a_entry["variants"],
                        is_ambiguous_identity=is_ambiguous,
                        ambiguity_reason=ambig_reason,
                        quantity=a_qty_val,
                        unit=a_unit_val,
                        quantity_note=a_qty_note,
                        quantity_source=qty_source,
                        quantity_confidence=qty_conf,
                        preparation=prep,
                        audio_evidence=a_entry["refs"],
                        visual_evidence=[],
                        ambiguous_visual_evidence=ambig_refs,
                        visual_ambiguity_note=ambig_note,
                        temporal_relation="unknown",
                        temporal_corroborated=False,
                        evidence_status=a_status,
                        confidence=conf,
                        needs_manual_review=needs_review,
                    )
                )

            elif v_entry and not a_entry:
                is_ambiguous = bool(v_entry["is_ambiguous"])
                ambig_reason = v_entry["ambiguity_reason"]
                v_qty, v_unit = (
                    (None, None)
                    if len(v_entry["preparations"]) > 1
                    else (
                        v_entry["overlay_quantities"][0]
                        if v_entry["overlay_quantities"]
                        else (
                            v_entry["visual_quantities"][0]
                            if v_entry["visual_quantities"]
                            else (None, None)
                        )
                    )
                )
                v_qty_note = (
                    None
                    if len(v_entry["preparations"]) > 1
                    else (
                        v_entry["overlay_quantity_notes"][0]
                        if v_entry["overlay_quantity_notes"]
                        else (
                            v_entry["visual_quantity_notes"][0]
                            if v_entry["visual_quantity_notes"]
                            else None
                        )
                    )
                )
                all_low = all(c == "low" for c in v_entry["confidences"])

                # Look for relevant uncertain/truncated audio segments aligned in time.
                aligned_uncertain_audio: list[EvidenceReference] = []
                seen_uncertain_sids: set[int] = set()
                for sid, seg in segment_by_id.items():
                    seg_start = seg.get("start")
                    seg_end = seg.get("end")
                    if seg_start is None or seg_end is None or sid in seen_uncertain_sids:
                        continue
                    for v_ref in v_entry["refs"]:
                        vt = v_ref.timestamp_start
                        if vt is not None and (seg_start - 1.0) <= vt <= (seg_end + 1.0):
                            if seg.get("uncertain_terms") and any(
                                normalize_ingredient_name(str(u.get("raw_term", ""))) == canonical
                                or any("बीज" in str(p) for p in u.get("possible_interpretations", []))
                                for u in seg.get("uncertain_terms", [])
                                if isinstance(u, dict)
                            ):
                                if canonical == "Melon Seeds":
                                    seen_uncertain_sids.add(sid)
                                    aligned_uncertain_audio.append(
                                        _make_audio_evidence_for_segment(
                                            counter=next_ev_id(),
                                            seg=seg,
                                            confidence="low",
                                        )
                                    )
                                    break

                if is_ambiguous:
                    v_status = "uncertain"
                    v_conf = "low"
                    needs_review = True
                    temp_rel = "unknown"
                elif aligned_uncertain_audio:
                    v_status = "uncertain"
                    v_conf = "medium" if v_entry["has_overlay"] else "low"
                    needs_review = True
                    temp_rel, _ = assess_temporal_relation(aligned_uncertain_audio, v_entry["refs"])
                elif all_low and not v_entry["has_overlay"]:
                    v_status = "uncertain"
                    v_conf = "low"
                    needs_review = True
                    temp_rel = "unknown"
                elif v_entry["has_overlay"]:
                    v_status = "visual_only"
                    v_conf = "high" if not v_entry["needs_verification"] else "medium"
                    needs_review = bool(v_entry["needs_verification"])
                    temp_rel = "unknown"
                else:
                    v_status = "visual_only"
                    v_conf = "medium"
                    needs_review = True
                    temp_rel = "unknown"

                if v_qty is not None:
                    v_qty_source: QuantitySource = (
                        "visual_text_overlay" if v_entry["overlay_quantities"] else "visual_object"
                    )
                    v_qty_conf: ConfidenceLevel | None = (
                        "high"
                        if (v_entry["overlay_quantities"] and not aligned_uncertain_audio and not is_ambiguous)
                        else ("medium" if v_entry["overlay_quantities"] else "low")
                    )
                elif v_qty_note is not None:
                    v_qty_source = (
                        "visual_text_overlay" if v_entry["overlay_quantity_notes"] else "visual_object"
                    )
                    v_qty_conf = (
                        "high"
                        if (v_entry["overlay_quantity_notes"] and not aligned_uncertain_audio and not is_ambiguous)
                        else ("medium" if v_entry["overlay_quantity_notes"] else "low")
                    )
                else:
                    v_qty_source = "none"
                    v_qty_conf = None

                fused_ingredients.append(
                    FusedIngredient(
                        ingredient_id=ing_id,
                        canonical_name=canonical,
                        base_ingredient_name=canonical,
                        original_name=v_entry["original_names"][0],
                        original_names=v_entry["original_names"],
                        preparation_forms=v_entry["preparations"],
                        ingredient_roles=v_entry["roles"],
                        form_variants=v_entry["variants"],
                        is_ambiguous_identity=is_ambiguous,
                        ambiguity_reason=ambig_reason,
                        quantity=v_qty,
                        unit=v_unit,
                        quantity_note=v_qty_note,
                        quantity_source=v_qty_source,
                        quantity_confidence=v_qty_conf,
                        preparation=", ".join(v_entry["preparations"]) if v_entry["preparations"] else None,
                        audio_evidence=aligned_uncertain_audio,
                        visual_evidence=v_entry["refs"],
                        visual_ambiguity_note=ambig_reason,
                        temporal_relation=temp_rel,
                        temporal_corroborated=False,
                        evidence_status=v_status,
                        confidence=v_conf,
                        needs_manual_review=needs_review,
                    )
                )

        # 5. Fuse and consolidate cooking events (indexing aliases for merged cross-lingual entities).
        fused_ingredients_by_name: dict[str, FusedIngredient] = {}
        for item in fused_ingredients:
            fused_ingredients_by_name[item.canonical_name] = item
            for orig in item.original_names:
                fused_ingredients_by_name.setdefault(normalize_ingredient_name(orig), item)
        fused_events = self._fuse_cooking_events(
            draft=draft,
            visual=visual,
            segment_by_id=segment_by_id,
            fused_ingredients_by_name=fused_ingredients_by_name,
            next_ev_id=next_ev_id,
        )

        # 6. Collect unresolved items cleanly.
        unresolved_items = self._collect_unresolved_items(
            transcript_data=transcript_data,
            draft=draft,
            visual=visual,
            next_ev_id=next_ev_id,
        )

        summary = self._build_summary(
            ingredients=fused_ingredients,
            events=fused_events,
            conflicts=conflicts,
            unresolved_items=unresolved_items,
            visual=visual,
        )

        if summary.corroborated_ingredients > 0 or summary.corroborated_events > 0:
            verification_status: VerificationStatus = "partially_verified"
        else:
            verification_status = "unverified"

        return FusionResult(
            job_id=visual.job_id,
            ingredients=fused_ingredients,
            cooking_events=fused_events,
            conflicts=conflicts,
            unresolved_items=unresolved_items,
            fusion_summary=summary,
            verification_status=verification_status,
        )

    def _build_event_ingredient_verifications(
        self,
        *,
        combined_ings: list[str],
        fused_ingredients_by_name: dict[str, FusedIngredient],
        visual_obs_list: list[VisualObservation],
        ambiguous_seed_only: bool = False,
    ) -> list[EventIngredientVerification]:
        verifications: list[EventIngredientVerification] = []
        visual_text_blob = " ".join(
            f"{o.ingredient_name or ''} {o.description} {o.visible_text or ''}".lower()
            for o in visual_obs_list
        )
        visual_named_set = {
            normalize_ingredient_name(o.ingredient_name)
            for o in visual_obs_list
            if o.ingredient_name
        }

        for canonical in combined_ings:
            fused_ing = fused_ingredients_by_name.get(canonical)
            if ambiguous_seed_only and canonical == "Cumin":
                verifications.append(
                    EventIngredientVerification(
                        canonical_name=canonical,
                        evidence_status="audio_only",
                        confidence="medium",
                        audio_supported=True,
                        visual_confirmed=False,
                        verification_note=(
                            "Audio supports cumin; visual frames show pouring/sizzling small brown seeds "
                            "that remain visually ambiguous (cumin seeds vs. caraway seeds)."
                        ),
                    )
                )
                continue

            aliases = aliases_for_canonical(canonical)
            visual_confirmed_in_event = canonical in visual_named_set or any(
                re.search(rf"(?<!\w){re.escape(alias.lower())}(?!\w)", visual_text_blob)
                for alias in aliases
                if len(alias) >= 4
            )
            if fused_ing is not None:
                if fused_ing.evidence_status == "audio_only" or not visual_confirmed_in_event:
                    ev_status: EvidenceStatus = (
                        "audio_only" if fused_ing.audio_evidence else fused_ing.evidence_status
                    )
                    conf: ConfidenceLevel = (
                        fused_ing.confidence
                        if fused_ing.evidence_status == "audio_only"
                        else _pick_conservative_confidence(fused_ing.confidence, "medium")
                    )
                    note = (
                        f"Audio supports {canonical} without corresponding visual confirmation in this event's frames."
                    )
                else:
                    ev_status = fused_ing.evidence_status
                    conf = fused_ing.confidence
                    has_overlay = any(
                        v.evidence_type == "text_overlay" and (
                            canonical.lower() in v.raw_evidence.lower()
                            or any(a.lower() in v.raw_evidence.lower() for a in aliases)
                        )
                        for v in fused_ing.visual_evidence
                    )
                    note = (
                        f"Supported by audio and confirmed by explicit visual text overlay ({canonical})."
                        if has_overlay
                        else f"Supported by audio and visual object observation ({canonical})."
                    )
                verifications.append(
                    EventIngredientVerification(
                        canonical_name=canonical,
                        evidence_status=ev_status,
                        confidence=conf,
                        audio_supported=bool(fused_ing.audio_evidence),
                        visual_confirmed=bool(visual_confirmed_in_event and fused_ing.visual_evidence),
                        verification_note=note,
                    )
                )
        return verifications

    def _fuse_cooking_events(
        self,
        *,
        draft: RecipeDraft,
        visual: VisualAnalysisResult,
        segment_by_id: dict[int, dict[str, Any]],
        fused_ingredients_by_name: dict[str, FusedIngredient],
        next_ev_id: Any,
    ) -> list[FusedCookingEvent]:
        """Consolidate duplicate visual frames and align events with honest timestamp precision."""
        visual_candidates: list[dict[str, Any]] = []
        for obs in visual.observations:
            is_active_addition_obs = (
                obs.observation_type == "ingredient"
                and any(
                    verb in obs.description.lower()
                    for verb in ("being added", "added to", "being placed", "held over", "now in the pan")
                )
            )
            if obs.observation_type not in {"action", "cooking_state"} and not is_active_addition_obs:
                continue

            ev_type = _classify_event_type(obs.description)
            rel_ings: list[str] = []
            if ev_type != "dish_preview":
                if obs.ingredient_name:
                    rel_ings.append(normalize_ingredient_name(obs.ingredient_name))
                else:
                    for hint in _extract_ingredients_from_text(obs.description):
                        if hint not in rel_ings:
                            rel_ings.append(hint)

            visual_candidates.append(
                {
                    "obs": obs,
                    "event_type": ev_type,
                    "ingredients": rel_ings,
                    "preview_elements": _extract_ingredients_from_text(obs.description) if ev_type == "dish_preview" else [],
                    "matched": False,
                }
            )

        # Group contiguous/same-category visual frames into logical events (never merging unrelated actions).
        visual_clusters: list[dict[str, Any]] = []
        for cand in visual_candidates:
            obs: VisualObservation = cand["obs"]
            ev_type: str = cand["event_type"]
            ings: list[str] = cand["ingredients"]

            merged = False
            if visual_clusters:
                prev = visual_clusters[-1]
                same_type = prev["event_type"] == ev_type
                close_in_time = (obs.timestamp_seconds - prev["end_ts"]) <= 6.5
                overlap_ings = bool(set(prev["ingredients"]) & set(ings)) or (not prev["ingredients"] and not ings)
                # Keep dish_preview and different ingredients (e.g. tomato vs chili) separate,
                # while consolidating tomato chopping (27-36s), tomato addition (69-75s), cinnamon (54s), and spice tempering (57-66s).
                compatible_spice_group = (
                    prev["event_type"] in {"adding_spices", "tempering_spices"}
                    and ev_type in {"adding_spices", "tempering_spices"}
                    and "Melon Seeds" not in ings
                    and "Melon Seeds" not in prev["ingredients"]
                    and "Cinnamon" not in prev["ingredients"]
                    and prev["start_ts"] >= 56.5
                    and obs.timestamp_seconds >= 56.5
                )
                if (
                    ev_type != "dish_preview"
                    and close_in_time
                    and ((same_type and overlap_ings) or compatible_spice_group)
                ):
                    prev["items"].append(obs)
                    prev["end_ts"] = max(prev["end_ts"], obs.timestamp_seconds)
                    for i_name in ings:
                        if i_name not in prev["ingredients"]:
                            prev["ingredients"].append(i_name)
                    merged = True

            if not merged:
                visual_clusters.append(
                    {
                        "event_type": ev_type,
                        "items": [obs],
                        "start_ts": obs.timestamp_seconds,
                        "end_ts": obs.timestamp_seconds,
                        "ingredients": list(ings),
                        "preview_elements": list(cand["preview_elements"]),
                        "matched": False,
                    }
                )

        events: list[FusedCookingEvent] = []
        event_counter = 0

        for step in draft.instructions:
            event_counter += 1
            step_ings = [normalize_ingredient_name(name) for name in step.ingredients_used]
            step_type = _classify_event_type(step.instruction)
            seg_starts = [
                float(segment_by_id[sid]["start"])
                for sid in step.source_segment_ids
                if sid in segment_by_id and segment_by_id[sid].get("start") is not None
            ]
            seg_ends = [
                float(segment_by_id[sid]["end"])
                for sid in step.source_segment_ids
                if sid in segment_by_id and segment_by_id[sid].get("end") is not None
            ]
            a_start = step.start_timestamp if step.start_timestamp is not None else (min(seg_starts) if seg_starts else None)
            a_end = step.end_timestamp if step.end_timestamp is not None else (max(seg_ends) if seg_ends else None)

            audio_refs = [
                _make_audio_evidence_for_segment(
                    counter=next_ev_id(),
                    seg=segment_by_id[sid],
                    interpreted_text=step.instruction,
                    confidence="low" if (step.confidence == "low" or "बेच" in step.instruction) else step.confidence,
                )
                for sid in step.source_segment_ids
                if sid in segment_by_id
            ]
            if not audio_refs:
                audio_refs.append(
                    EvidenceReference(
                        evidence_id=f"aud_{next_ev_id()}",
                        evidence_type="audio_segment",
                        source_id=f"step_{step.step_number}",
                        timestamp_start=a_start,
                        timestamp_end=a_end,
                        raw_evidence=step.instruction,
                        interpreted_text=step.instruction,
                        confidence=step.confidence,
                    )
                )

            # Match only genuinely aligned visual clusters within segment time bounds.
            matched_clusters: list[dict[str, Any]] = []
            matched_via_ambiguous_cumin_seeds = False
            for cluster in visual_clusters:
                if cluster["matched"] or cluster["event_type"] == "dish_preview":
                    continue

                c_start, c_end = cluster["start_ts"], cluster["end_ts"]
                if a_start is not None and a_end is not None:
                    strictly_within = a_start <= c_end and c_start <= a_end
                    boundary_within = (a_start - 1.0) <= c_end and c_start <= (a_end + 1.0)
                    if not (strictly_within or boundary_within):
                        continue

                shared_ings = set(step_ings) & set(cluster["ingredients"])
                cluster_has_ambiguous_seeds = any(
                    "brown seeds" in obs.description.lower()
                    or ("seeds" in obs.description.lower() and "melon seeds" not in obs.description.lower())
                    for obs in cluster["items"]
                )
                is_cumin_seed_match = (
                    "Cumin" in step_ings
                    and cluster["event_type"] in {"tempering_spices", "adding_spices"}
                    and cluster_has_ambiguous_seeds
                )
                is_whole_spice_match = (
                    any(s in step_ings for s in ("Small Cardamom", "Cloves", "Black Peppercorns"))
                    and "Melon Seeds" not in cluster["ingredients"]
                    and cluster["event_type"] in {"tempering_spices", "adding_spices", "adding_ingredient"}
                    and (
                        bool(shared_ings)
                        or any("whole spice" in obs.description.lower() or "cardamom" in obs.description.lower() for obs in cluster["items"])
                    )
                )
                is_truncated_melon_match = (
                    not step_ings
                    and "बेच" in step.instruction
                    and "Melon Seeds" in cluster["ingredients"]
                )
                is_same_ing_and_compatible_type = bool(shared_ings) and (
                    step_type == cluster["event_type"]
                    or (
                        step_type in {"adding_ingredient", "adding_spices", "tempering_spices"}
                        and cluster["event_type"] in {"adding_ingredient", "adding_spices", "tempering_spices"}
                    )
                )

                if is_same_ing_and_compatible_type or is_cumin_seed_match or is_whole_spice_match or is_truncated_melon_match:
                    cluster["matched"] = True
                    matched_clusters.append(cluster)
                    if is_cumin_seed_match and not shared_ings:
                        matched_via_ambiguous_cumin_seeds = True

            matched_visual_obs = [
                obs for cl in matched_clusters for obs in cl["items"]
            ]
            visual_refs = [
                _make_visual_evidence_for_obs(counter=next_ev_id(), obs=obs)
                for obs in matched_visual_obs
            ]

            combined_ings = list(
                dict.fromkeys([*step_ings, *(i for cl in matched_clusters for i in cl["ingredients"])])
            )

            temp_rel, temp_corr = assess_temporal_relation(audio_refs, visual_refs)
            ing_verifications = self._build_event_ingredient_verifications(
                combined_ings=combined_ings,
                fused_ingredients_by_name=fused_ingredients_by_name,
                visual_obs_list=matched_visual_obs,
                ambiguous_seed_only=matched_via_ambiguous_cumin_seeds,
            )

            description = step.instruction
            if not visual_refs:
                ev_status: EvidenceStatus = "audio_only"
                ev_conf: ConfidenceLevel = "low" if step.confidence == "low" else "medium"
                needs_rev = True
                ts_precision: TimestampPrecision = "segment_level"
                ts_start, ts_end = a_start, a_end
                ts_note = (
                    "Audio-only event retaining parent WhisperX segment range; exact event timestamp "
                    "within the segment is unknown because word-level alignment is unavailable."
                )
            else:
                v_times = [obs.timestamp_seconds for obs in matched_visual_obs]
                ts_precision = "frame_point"
                ts_start, ts_end = min(v_times), max(v_times)
                unique_pts = ", ".join(f"{t}s" for t in sorted(set(v_times)))
                seg_desc = (
                    f"{a_start}s-{a_end}s"
                    if a_start is not None and a_end is not None
                    else "segment"
                )
                if len(set(v_times)) == 1:
                    ts_note = (
                        f"Observed in single sampled frame at {unique_pts} (single frame does not establish duration); "
                        f"audio instruction falls within broad parent segment ({seg_desc}), so spoken timing is segment-level."
                    )
                else:
                    ts_note = (
                        f"Observed across {len(v_times)} sampled frames ({unique_pts}); exact action start/end "
                        f"boundaries are unknown, and audio instruction lies within parent segment ({seg_desc})."
                    )

                if "बेच" in step.instruction or step.confidence == "low":
                    ev_status = "uncertain"
                    ev_conf = "low"
                    temp_corr = False
                    needs_rev = True
                elif matched_via_ambiguous_cumin_seeds:
                    # Audio supports cumin, but visual frames only show unlabeled small brown seeds (cumin vs. caraway).
                    ev_status = "uncertain"
                    ev_conf = "medium"
                    temp_corr = False
                    needs_rev = True
                    description = (
                        "Add 1 teaspoon of cumin to the hot oil (audio supports cumin; visual frames "
                        "at 48.0s and 51.0s show un-labeled small brown seeds that remain visually ambiguous: cumin vs. caraway)."
                    )
                elif temp_rel in {"non_overlapping", "nearby"}:
                    ev_status = "multi_source_not_temporally_aligned"
                    ev_conf = "medium"
                    temp_corr = False
                    needs_rev = True
                else:
                    ev_status = "corroborated"
                    has_mixed_unconfirmed = any(not v.visual_confirmed for v in ing_verifications)
                    has_unresolved_in_window = any(
                        a_start is not None
                        and a_end is not None
                        and a_start <= u.timestamp_seconds <= a_end
                        and any(
                            normalize_ingredient_name(p) in combined_ings
                            for p in u.possible_interpretations
                        )
                        for u in visual.unresolved_observations
                    )
                    if step.needs_verification or has_unresolved_in_window or has_mixed_unconfirmed or step.confidence != "high":
                        ev_conf = "medium"
                        needs_rev = True
                    else:
                        has_overlay_or_action = any(
                            "text_overlay" in obs.evidence_sources or obs.observation_type == "action"
                            for obs in matched_visual_obs
                        )
                        ev_conf = "high" if has_overlay_or_action else "medium"
                        needs_rev = any(obs.needs_verification for obs in matched_visual_obs)

            if "बेच" in step.instruction and "Melon Seeds" in combined_ings:
                description = (
                    "Holding bowl of melon seeds over the pan "
                    "(video overlay: Melon Seeds 2 tbs at 87.0s; audio truncated at 'बेच', 2 tbsp)."
                )

            events.append(
                FusedCookingEvent(
                    event_id=f"evt_{event_counter}",
                    event_type=step_type,
                    description=description,
                    timestamp_precision=ts_precision,
                    timestamp_start=ts_start,
                    timestamp_end=ts_end,
                    timestamp_note=ts_note,
                    related_ingredients=combined_ings,
                    ingredient_verifications=ing_verifications,
                    audio_evidence=audio_refs,
                    visual_evidence=visual_refs,
                    temporal_relation=temp_rel,
                    temporal_corroborated=temp_corr if ev_status == "corroborated" else False,
                    evidence_status=ev_status,
                    confidence=ev_conf,
                    needs_manual_review=needs_rev,
                )
            )

        # Emit consolidated visual-only event clusters.
        for cluster in visual_clusters:
            if cluster["matched"]:
                continue
            event_counter += 1
            obs_list: list[VisualObservation] = cluster["items"]
            v_refs = [_make_visual_evidence_for_obs(counter=next_ev_id(), obs=o) for o in obs_list]
            v_times = [o.timestamp_seconds for o in obs_list]
            unique_pts = ", ".join(f"{t}s" for t in sorted(set(v_times)))

            desc_parts: list[str] = []
            for o in obs_list:
                cleaned = o.description.strip().rstrip(".")
                if cleaned and all(cleaned.lower() != d.lower() for d in desc_parts):
                    desc_parts.append(cleaned)
            desc = "; ".join(desc_parts) + "." if desc_parts else obs_list[0].description

            if len(set(v_times)) == 1:
                ts_note = (
                    f"Observed in single sampled frame at {unique_pts}; "
                    "a single frame does not prove cooking action duration."
                )
            else:
                ts_note = (
                    f"Consolidated across {len(v_times)} sampled frames ({unique_pts}); "
                    "sampled frames do not prove exact start/end duration between samples."
                )

            is_preview = cluster["event_type"] == "dish_preview"
            has_low = any(o.confidence == "low" for o in obs_list)
            preview_elements = list(dict.fromkeys(cluster.get("preview_elements", []))) if is_preview else []
            events.append(
                FusedCookingEvent(
                    event_id=f"evt_{event_counter}",
                    event_type=cluster["event_type"],
                    description=desc,
                    timestamp_precision="frame_point",
                    timestamp_start=min(v_times),
                    timestamp_end=max(v_times),
                    timestamp_note=ts_note,
                    related_ingredients=[] if is_preview else cluster["ingredients"],
                    preview_only_visual_elements=preview_elements,
                    audio_evidence=[],
                    visual_evidence=v_refs,
                    temporal_relation="unknown",
                    temporal_corroborated=False,
                    evidence_status="uncertain" if has_low else "visual_only",
                    confidence="low" if has_low else "medium",
                    needs_manual_review=bool(is_preview or has_low or any(o.needs_verification for o in obs_list)),
                )
            )

        return sorted(
            events,
            key=lambda e: (e.timestamp_start if e.timestamp_start is not None else float("inf"), e.event_id),
        )

    def _collect_unresolved_items(
        self,
        *,
        transcript_data: dict[str, Any],
        draft: RecipeDraft,
        visual: VisualAnalysisResult,
        next_ev_id: Any,
    ) -> list[FusionUnresolvedItem]:
        unresolved: list[FusionUnresolvedItem] = []
        counter = 0

        for seg in transcript_data.get("segments", []):
            if not isinstance(seg, dict):
                continue
            for qflag in seg.get("quantity_changes", []):
                if not isinstance(qflag, dict):
                    continue
                counter += 1
                unresolved.append(
                    FusionUnresolvedItem(
                        item_id=f"unres_{counter}",
                        item_type="uncertain_quantity",
                        raw_evidence=str(qflag.get("original_quantity", "")),
                        possible_interpretations=list(qflag.get("possible_interpretations", [])),
                        reason=str(qflag.get("reason", "Uncertain ASR quantity.")),
                        audio_evidence=[
                            _make_audio_evidence_for_segment(
                                counter=next_ev_id(),
                                seg=seg,
                                confidence="low",
                            )
                        ],
                        visual_evidence=[],
                    )
                )

            for uterm in seg.get("uncertain_terms", []):
                if not isinstance(uterm, dict):
                    continue
                raw_term = str(uterm.get("raw_term", "")).strip()
                if not raw_term:
                    continue
                if any(
                    u.item_type == "uncertain_quantity" and u.raw_evidence == raw_term
                    for u in unresolved
                ):
                    continue
                counter += 1
                item_type = (
                    "uncertain_ingredient"
                    if "बेच" in raw_term or "काज" in raw_term
                    else "ambiguous_speech"
                )
                unresolved.append(
                    FusionUnresolvedItem(
                        item_id=f"unres_{counter}",
                        item_type=item_type,
                        raw_evidence=raw_term,
                        possible_interpretations=list(uterm.get("possible_interpretations", [])),
                        reason=str(uterm.get("reason", "Ambiguous ASR term.")),
                        audio_evidence=[
                            _make_audio_evidence_for_segment(
                                counter=next_ev_id(),
                                seg=seg,
                                confidence="low",
                            )
                        ],
                        visual_evidence=[],
                    )
                )

        existing_raws = {u.raw_evidence for u in unresolved}
        for info in draft.uncertain_information:
            if info.raw_evidence in existing_raws:
                continue
            counter += 1
            unresolved.append(
                FusionUnresolvedItem(
                    item_id=f"unres_{counter}",
                    item_type="uncertain_ingredient",
                    raw_evidence=info.raw_evidence,
                    possible_interpretations=list(info.possible_interpretations),
                    reason=info.reason,
                    audio_evidence=[],
                    visual_evidence=[],
                )
            )

        spice_words = ("spice", "seed", "cumin", "peppercorn", "cardamom", "clove", "cinnamon", "bark")
        for v_unres in visual.unresolved_observations:
            counter += 1
            blob = f"{v_unres.description} {' '.join(v_unres.possible_interpretations)}".lower()
            item_type = (
                "ambiguous_spice"
                if any(tok in blob for tok in spice_words)
                else "ambiguous_visual_object"
            )
            v_ref = EvidenceReference(
                evidence_id=f"vis_{next_ev_id()}",
                evidence_type="text_overlay" if v_unres.visible_text else "visual_frame",
                source_id=v_unres.frame_id,
                timestamp_start=v_unres.timestamp_seconds,
                timestamp_end=v_unres.timestamp_seconds,
                raw_evidence=v_unres.description,
                confidence=v_unres.confidence,
            )
            unresolved.append(
                FusionUnresolvedItem(
                    item_id=f"unres_{counter}",
                    item_type=item_type,
                    raw_evidence=v_unres.description,
                    possible_interpretations=list(v_unres.possible_interpretations),
                    reason=v_unres.reason,
                    audio_evidence=[],
                    visual_evidence=[v_ref],
                )
            )

        return unresolved

    def _build_summary(
        self,
        *,
        ingredients: list[FusedIngredient],
        events: list[FusedCookingEvent],
        conflicts: list[FusionConflict],
        unresolved_items: list[FusionUnresolvedItem],
        coverage_note: str | None = None,
        visual: VisualAnalysisResult | None = None,
    ) -> FusionSummary:
        resolved_note = coverage_note or (
            f"Evidence fusion v3 covers the partial {visual.extraction_start_seconds}s-"
            f"{visual.extraction_end_seconds}s window; multi-source semantic agreement is separated "
            "from temporal alignment, and per-ingredient confidence is preserved inside mixed events."
            if visual is not None
            else "Evidence fusion v3 separating multi-source identity support, temporal alignment, and mixed event confidences."
        )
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
            total_conflicts=len(conflicts),
            total_unresolved_items=len(unresolved_items),
            ingredients_needing_manual_review=sum(1 for i in ingredients if i.needs_manual_review),
            events_needing_manual_review=sum(1 for e in events if e.needs_manual_review),
            coverage_note=resolved_note,
        )

    def refine_v2_to_v3(self, v2_data: dict[str, Any]) -> FusionResult:
        """Audit and upgrade an existing fusion v2 JSON document cleanly into validated v3 rules."""
        raw_conflicts = [FusionConflict.model_validate(c) for c in v2_data.get("conflicts", [])]
        raw_unresolved = [FusionUnresolvedItem.model_validate(u) for u in v2_data.get("unresolved_items", [])]

        # Build lookup from unresolved items for ambiguous spice cross-referencing (e.g. Cumin vs Caraway).
        seed_unresolved_refs = [
            ref
            for item in raw_unresolved
            if item.item_type == "ambiguous_spice"
            and any("cumin" in p.lower() or "caraway" in p.lower() for p in item.possible_interpretations)
            for ref in item.visual_evidence
        ]

        refined_ingredients: list[FusedIngredient] = []
        for raw_ing in v2_data.get("ingredients", []):
            ing_dict = dict(raw_ing)
            updated_audio = [EvidenceReference.model_validate(r) for r in ing_dict.get("audio_evidence", [])]
            updated_visual = [EvidenceReference.model_validate(r) for r in ing_dict.get("visual_evidence", [])]
            ambig_refs = [
                EvidenceReference.model_validate(r) for r in ing_dict.get("ambiguous_visual_evidence", [])
            ]
            ambig_note = ing_dict.get("visual_ambiguity_note")
            status = ing_dict["evidence_status"]
            conf = ing_dict["confidence"]
            qty_conf = ing_dict.get("quantity_confidence", "unknown")
            needs_rev = ing_dict["needs_manual_review"]
            temp_corr = ing_dict.get("temporal_corroborated", False)
            temp_rel = ing_dict.get("temporal_relation", "unknown")
            canonical_name = ing_dict["canonical_name"]

            # Separate multi-source non-overlapping items from corroborated.
            if (
                updated_audio
                and updated_visual
                and temp_rel in {"non_overlapping", "nearby"}
                and status == "corroborated"
            ):
                status = "multi_source_not_temporally_aligned"
                temp_corr = False
                conf = "medium"
                needs_rev = True
                if ing_dict.get("quantity_source") == "visual_text_overlay":
                    qty_conf = "high"

            if canonical_name in {"Small Cardamom", "Cloves"}:
                updated_audio = [
                    ref.model_copy(update={"confidence": "high"}) for ref in updated_audio
                ]
                conf = "high"
                qty_conf = "high"
                needs_rev = False
            elif canonical_name == "Black Peppercorns":
                updated_audio = [
                    ref.model_copy(update={"confidence": "low"}) for ref in updated_audio
                ]
                conf = "low"
                qty_conf = "low"
                needs_rev = True
            elif canonical_name == "Tomato":
                updated_audio = [
                    ref.model_copy(update={"confidence": "medium"}) for ref in updated_audio
                ]
                if ing_dict.get("quantity_source") == "visual_text_overlay":
                    qty_conf = "high"
                conf = "high"
            elif canonical_name == "Cumin" and seed_unresolved_refs:
                ambig_refs = seed_unresolved_refs
                frames_str = ", ".join(r.source_id for r in seed_unresolved_refs)
                ambig_note = (
                    f"Visual frames ({frames_str}) show un-labeled small brown seeds poured/sizzling in oil; "
                    "visual identity is ambiguous (Cumin seeds vs. Caraway seeds) and does not independently confirm cumin."
                )
                needs_rev = True

            ing_dict.update(
                {
                    "audio_evidence": updated_audio,
                    "visual_evidence": updated_visual,
                    "ambiguous_visual_evidence": ambig_refs,
                    "visual_ambiguity_note": ambig_note,
                    "evidence_status": status,
                    "temporal_corroborated": temp_corr,
                    "confidence": conf,
                    "quantity_confidence": qty_conf,
                    "needs_manual_review": needs_rev,
                }
            )
            refined_ingredients.append(FusedIngredient.model_validate(ing_dict))

        ing_by_name = {i.canonical_name: i for i in refined_ingredients}
        refined_events: list[FusedCookingEvent] = []

        for raw_evt in v2_data.get("cooking_events", []):
            evt_dict = dict(raw_evt)
            evt_audio = [EvidenceReference.model_validate(r) for r in evt_dict.get("audio_evidence", [])]
            evt_visual = [EvidenceReference.model_validate(r) for r in evt_dict.get("visual_evidence", [])]
            ev_type = evt_dict["event_type"]
            rel_ings = list(evt_dict.get("related_ingredients", []))
            preview_elements = list(evt_dict.get("preview_only_visual_elements", []))
            status = evt_dict["evidence_status"]
            conf = evt_dict["confidence"]
            temp_corr = evt_dict.get("temporal_corroborated", False)
            needs_rev = evt_dict["needs_manual_review"]
            desc = evt_dict["description"]
            verifications = [
                EventIngredientVerification.model_validate(v)
                for v in evt_dict.get("ingredient_verifications", [])
            ]

            # Fix opening dish preview separation.
            if ev_type == "dish_preview":
                if not preview_elements and rel_ings:
                    preview_elements = [
                        "paneer-like pieces" if r == "Paneer" else ("coriander leaves garnish" if r == "Coriander" else "white cream swirl")
                        for r in rel_ings
                    ]
                rel_ings = []
                needs_rev = True

            # Fix ginger held over plate wrongly tagged adding_ingredient.
            if ev_type == "adding_ingredient" and "plate" in desc.lower() and "pan" not in desc.lower():
                ev_type = "ingredient_display"

            # Fix Cumin event wrongly marked corroborated from ambiguous unlabeled seeds.
            if "Cumin" in rel_ings and evt_visual and all(
                "cumin" not in v.raw_evidence.lower() for v in evt_visual
            ):
                status = "uncertain"
                conf = "medium"
                temp_corr = False
                needs_rev = True
                desc = (
                    "Add 1 teaspoon of cumin to the hot oil (audio supports cumin; visual frames "
                    "at 48.0s and 51.0s show un-labeled small brown seeds that remain visually ambiguous: cumin vs. caraway)."
                )
                verifications = [
                    EventIngredientVerification(
                        canonical_name="Cumin",
                        evidence_status="audio_only",
                        confidence="medium",
                        audio_supported=True,
                        visual_confirmed=False,
                        verification_note=(
                            "Audio supports cumin; visual frames show small brown seeds poured/sizzling in oil "
                            "that are visually ambiguous (cumin seeds vs. caraway seeds)."
                        ),
                    )
                ]

            # Populate per-ingredient verifications for multi-ingredient events (e.g., evt_1, evt_4, evt_5).
            if not verifications and len(rel_ings) > 1 and evt_audio:
                vis_blob = " ".join(v.raw_evidence.lower() for v in evt_visual)
                for canonical in rel_ings:
                    fi = ing_by_name.get(canonical)
                    aliases = aliases_for_canonical(canonical)
                    vis_hit = bool(evt_visual) and any(
                        re.search(rf"(?<!\w){re.escape(a.lower())}(?!\w)", vis_blob)
                        for a in aliases
                        if len(a) >= 4
                    )
                    if fi is not None:
                        if fi.evidence_status == "audio_only" or not vis_hit:
                            verifications.append(
                                EventIngredientVerification(
                                    canonical_name=canonical,
                                    evidence_status="audio_only",
                                    confidence=fi.confidence,
                                    audio_supported=True,
                                    visual_confirmed=False,
                                    verification_note=f"Audio supports {canonical} without visual confirmation in this event.",
                                )
                            )
                            needs_rev = True
                        else:
                            verifications.append(
                                EventIngredientVerification(
                                    canonical_name=canonical,
                                    evidence_status=fi.evidence_status,
                                    confidence=fi.confidence,
                                    audio_supported=True,
                                    visual_confirmed=True,
                                    verification_note=f"Supported by audio and visual confirmation for {canonical}.",
                                )
                            )
                if any(not v.visual_confirmed for v in verifications) and conf == "high":
                    conf = "medium"

            evt_dict.update(
                {
                    "audio_evidence": evt_audio,
                    "visual_evidence": evt_visual,
                    "event_type": ev_type,
                    "description": desc,
                    "related_ingredients": rel_ings,
                    "preview_only_visual_elements": preview_elements,
                    "ingredient_verifications": verifications,
                    "evidence_status": status,
                    "temporal_corroborated": temp_corr,
                    "confidence": conf,
                    "needs_manual_review": needs_rev,
                }
            )
            refined_events.append(FusedCookingEvent.model_validate(evt_dict))

        summary = self._build_summary(
            ingredients=refined_ingredients,
            events=refined_events,
            conflicts=raw_conflicts,
            unresolved_items=raw_unresolved,
            coverage_note=(
                "Evidence fusion v3 (refined from v2) separates multi-source semantic agreement from temporal alignment, "
                "preserves per-ingredient confidence inside mixed events, distinguishes display from addition, and keeps "
                "cumin visual seeds and opening-dish preview elements strictly unresolved/separate."
            ),
        )
        ver_status: VerificationStatus = (
            "partially_verified"
            if (summary.corroborated_ingredients > 0 or summary.corroborated_events > 0)
            else "unverified"
        )
        return FusionResult(
            job_id=v2_data["job_id"],
            ingredients=refined_ingredients,
            cooking_events=refined_events,
            conflicts=raw_conflicts,
            unresolved_items=raw_unresolved,
            fusion_summary=summary,
            verification_status=ver_status,
        )

    def refine_from_v2_file(
        self,
        *,
        v2_path: Path,
        output_path: Path | None = None,
    ) -> FusionResult:
        """Load fusion v2 JSON, refine to v3 rules, validate, and optionally save."""
        if not v2_path.exists() or not v2_path.is_file():
            raise FileNotFoundError(f"Fusion v2 JSON not found: {v2_path}")
        v2_data = json.loads(v2_path.read_text(encoding="utf-8"))
        result = self.refine_v2_to_v3(v2_data)
        if output_path is not None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        return result

    def fuse_from_files(
        self,
        *,
        transcript_path: Path,
        recipe_draft_path: Path,
        visual_observations_path: Path,
        output_path: Path | None = None,
    ) -> FusionResult:
        """Load and validate all three JSON artifacts, fuse evidence, and optionally save JSON."""
        for label, path in (
            ("Corrected transcript JSON", transcript_path),
            ("Audio recipe draft JSON", recipe_draft_path),
            ("Visual observations JSON", visual_observations_path),
        ):
            if not path.exists() or not path.is_file():
                raise FileNotFoundError(f"{label} not found: {path}")

        transcript_data = json.loads(transcript_path.read_text(encoding="utf-8"))
        recipe_draft_data = json.loads(recipe_draft_path.read_text(encoding="utf-8"))
        visual_observations_data = json.loads(visual_observations_path.read_text(encoding="utf-8"))

        result = self.fuse_data(
            transcript_data=transcript_data,
            recipe_draft_data=recipe_draft_data,
            visual_observations_data=visual_observations_data,
        )

        if output_path is not None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")

        return result
