"""Hybrid deterministic-preparation + single-call Gemini structured recipe generator."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.config import Settings, settings
from app.schemas.fusion import EvidenceReference, FusedCookingEvent, FusedIngredient, FusionResult
from app.schemas.structured_recipe import (
    ConfidenceLevel,
    CookingStage,
    IntermediateMixture,
    LlmFinalRecipeDraft,
    NumberedInstruction,
    PreparedEventAnchor,
    PreparedRecipeEvidence,
    QuantityStatus,
    RecipeEvidenceRef,
    RecipeVisualCheckpoint,
    StructuredIngredient,
    StructuredIngredientForm,
    StructuredRecipeOutput,
    SubstitutionNote,
    TimestampPrecision,
    UncertaintyNote,
    VerificationStatus,
)
from app.services.ingredient_normalization import (
    aliases_for_canonical,
    make_ingredient_id,
    parse_ingredient_name,
)
from app.services.recipe_extraction_service import (
    MAX_MALFORMED_RETRIES,
    _strip_optional_markdown_fences,
    call_gemini_recipe_api,
    load_gemini_credentials,
)

LlmCaller = Callable[[str, str], str]

_ALWAYS_MIXTURE_TOKENS = (
    "paste",
    "puree",
    "purée",
    "batter",
    "dough",
    "mixture",
    "stuffing",
    "filling",
    "gravy",
    "slurry",
    "marinade",
    "tempering",
    "tadka",
)
_CONDITIONAL_BLEND_TOKENS = (
    "masala",
    "mix",
    "sauce",
    "stock",
    "broth",
    "chutney",
    "seasoning blend",
    "spice mix",
)
_MIXTURE_TOKENS = _ALWAYS_MIXTURE_TOKENS + _CONDITIONAL_BLEND_TOKENS
_PREPARED_STATE_DESC_TOKENS = (
    "mashed",
    "kneaded",
    "ground",
    "blended",
    "mixed",
    "combined",
    "stuffed",
    "cooked mixture",
    "prepared",
)
_APPROXIMATE_QTY_TOKENS = ("approx", "about", "around", "a little", "little", "to taste", "pinch", "handful")
_GRINDING_TOKENS = ("mixer", "grinder", "grind", "ground into", "blend", "blended", "puree")
_LOW_SIGNAL_VISUAL_ACTIONS = {"stirring"}

STRUCTURED_RECIPE_SYSTEM_INSTRUCTION = """You are a culinary recipe writer converting verified, pre-consolidated cooking evidence into clear, beginner-friendly instructions.

CRITICAL GROUNDING RULES:
1. Use ONLY the provided `PreparedRecipeEvidence`. Never invent ingredients, quantities, units, preparation forms, cooking times, temperatures, servings, or substitutions.
2. Generate ONE `numbered_instructions` entry per `PreparedEventAnchor` in strict chronological order (matching each `anchor_id` 1-to-1; do NOT skip anchors, do NOT invent extra steps, and do NOT turn preview/display events into steps).
3. Keep instructions beginner-friendly and clear while preserving source humility: if an anchor is `visual_only` or `uncertain` or `needs_verification=true`, describe only what the evidence supports without asserting unverified audio claims.
4. For timestamps on visual checkpoints, never claim a single sampled frame proves an action's full duration; use only timestamps inside the referenced anchor's range.
5. Preserve uncertainty and missing information transparently.
6. Return ONLY valid JSON matching `LlmFinalRecipeDraft` (no markdown fences)."""


def _to_recipe_evidence_ref(ref: EvidenceReference) -> RecipeEvidenceRef:
    return RecipeEvidenceRef(
        evidence_id=ref.evidence_id,
        evidence_type=ref.evidence_type,
        source_id=ref.source_id,
        timestamp_start=ref.timestamp_start,
        timestamp_end=ref.timestamp_end,
        raw_evidence=ref.interpreted_text or ref.corrected_text or ref.raw_evidence,
        confidence=ref.confidence,
    )


def _classify_quantity_status(
    quantity: float | int | str | None,
    unit: str | None,
    *,
    needs_review: bool,
    quantity_confidence: ConfidenceLevel | None,
    is_uncertain_flag: bool,
    is_approximate_text: bool = False,
    quantity_note: str | None = None,
) -> QuantityStatus:
    if quantity is None:
        if quantity_note:
            return "uncertain" if (is_uncertain_flag or quantity_confidence == "low") else "approximate"
        return "uncertain" if is_uncertain_flag else "missing"

    qty_text = f"{quantity} {unit or ''}".lower()
    if is_uncertain_flag or quantity_confidence == "low":
        return "uncertain"
    if (
        is_approximate_text
        or any(tok in qty_text for tok in _APPROXIMATE_QTY_TOKENS)
        or (isinstance(quantity, str) and "-" in quantity)
    ):
        return "approximate"
    if needs_review and quantity_confidence != "high":
        return "uncertain"
    return "exact"


def _is_intermediate_mixture(
    ing: FusedIngredient,
    atomic_names_lower: set[str],
) -> bool:
    """Detect prepared pastes, doughs, fillings, purees, batters, and compound visual mixtures generically."""
    if ing.evidence_status != "visual_only" or ing.quantity is not None:
        return False
    name_low = ing.canonical_name.lower()
    if any(re.search(rf"\b{re.escape(tok)}\b", name_low) for tok in _ALWAYS_MIXTURE_TOKENS):
        return True
    if any(re.search(rf"\b{re.escape(tok)}\b", name_low) for tok in _CONDITIONAL_BLEND_TOKENS):
        visual_blob = " ".join(v.raw_evidence for v in ing.visual_evidence).lower()
        name_words = set(re.findall(r"[a-z0-9]+", name_low))
        # Treat conditional blends (e.g., 'Aloo Masala', 'Tomato Chutney') as prepared mixtures when
        # constituent atomic ingredients or prepared-state descriptions appear, not store-bought packaged labels.
        has_atomic_constituent = any(
            atomic in name_low
            or any(
                len(alias) >= 3 and re.search(rf"\b{re.escape(alias.lower())}\b", f"{name_low} {visual_blob}")
                for alias in aliases_for_canonical(atomic)
            )
            or (len(name_words) >= 2 and any(w in name_words for w in atomic.split() if len(w) >= 4))
            for atomic in atomic_names_lower
        )
        has_prepared_desc = any(tok in visual_blob for tok in _PREPARED_STATE_DESC_TOKENS)
        has_overlay = any(v.evidence_type == "text_overlay" for v in ing.visual_evidence)
        if has_atomic_constituent or has_prepared_desc or not has_overlay:
            return True
    if " and " in name_low:
        parts = [p.strip() for p in name_low.split(" and ") if p.strip()]
        if len(parts) >= 2 and any(
            any(atomic in part or part in atomic or any(a.lower() in part for a in aliases_for_canonical(atomic) if len(a) >= 3) for atomic in atomic_names_lower)
            for part in parts
        ):
            return True
    return False


def _infer_constituents(
    name: str,
    visual_evidence: list[EvidenceReference],
    atomic_canonicals: list[str],
) -> list[str]:
    blob = f"{name} {' '.join(v.raw_evidence for v in visual_evidence)}".lower()
    found: list[str] = []
    for canonical in atomic_canonicals:
        c_low = canonical.lower()
        stems = {c_low}
        if len(c_low) > 4 and c_low.endswith("s"):
            stems.add(c_low[:-1])
        else:
            stems.add(f"{c_low}s")
            stems.add(f"{c_low}es")
        for alias in aliases_for_canonical(canonical):
            al = alias.strip().lower()
            if len(al) >= 3:
                stems.add(al)
                if al.endswith("y") and len(al) > 3:
                    stems.add(f"{al[:-1]}ies")
                else:
                    stems.add(f"{al}s")
                    stems.add(f"{al}es")
        if any(re.search(rf"(?<!\w){re.escape(s)}(?!\w)", blob) for s in stems if s):
            if canonical not in found:
                found.append(canonical)
    return found


def _is_subtoken_phantom(
    ing: FusedIngredient,
    other_ingredients: list[FusedIngredient],
) -> bool:
    """Filter visual_only single-word sub-tokens emitted only inside another multi-word overlay ingredient."""
    if ing.evidence_status != "visual_only" or ing.quantity is not None:
        return False
    if any(v.evidence_type == "text_overlay" for v in ing.visual_evidence):
        return False
    timestamps = [v.timestamp_start for v in ing.visual_evidence if v.timestamp_start is not None]
    if not timestamps:
        return False
    token = ing.canonical_name.lower()
    for ts in timestamps:
        covered_by_compound = False
        for other in other_ingredients:
            if other.ingredient_id == ing.ingredient_id:
                continue
            other_names = [*other.original_names, other.original_name, other.canonical_name]
            has_multiword_parent = any(
                len(n.split()) >= 2 and re.search(rf"\b{re.escape(token)}\b", n.lower())
                for n in other_names
            )
            if not has_multiword_parent:
                continue
            if any(
                v.timestamp_start is not None and abs(v.timestamp_start - ts) <= 3.0
                for v in other.visual_evidence
            ):
                covered_by_compound = True
                break
        if not covered_by_compound:
            return False
    return True


def _infer_stage(event: FusedCookingEvent) -> CookingStage:
    desc_low = event.description.lower()
    if any(tok in desc_low for tok in _GRINDING_TOKENS):
        return "grinding"
    if any(tok in desc_low for tok in ("garnish", "serving", "serve ", "plate")):
        return "serving"
    if event.event_type == "ingredient_preparation":
        return "prep"
    if event.event_type in {"heating_oil", "tempering_spices", "adding_spices"}:
        return "tempering"
    if any(tok in desc_low for tok in ("optional", "almost cooked", "simmer", "2 more minutes")):
        return "finishing"
    return "cooking"


class StructuredRecipeService:
    """Hybrid service: Python prepares cleaned evidence, Gemini writes beginner steps in 1 call."""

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

    def prepare_evidence(
        self,
        fusion: FusionResult,
        *,
        recipe_title: str = "Untitled Cooking Recipe",
    ) -> PreparedRecipeEvidence:
        """Deterministically clean ingredients, separate mixtures, and consolidate cooking events."""
        raw_ings = list(fusion.ingredients)
        non_mixture_names = {
            i.canonical_name.lower()
            for i in raw_ings
            if not (i.evidence_status == "visual_only" and i.quantity is None and any(t in i.canonical_name.lower() for t in _MIXTURE_TOKENS))
        }

        mixtures: list[IntermediateMixture] = []
        atomic_ings: list[FusedIngredient] = []
        for ing in raw_ings:
            if _is_intermediate_mixture(ing, non_mixture_names):
                all_refs = [_to_recipe_evidence_ref(r) for r in [*ing.audio_evidence, *ing.visual_evidence]]
                constituents = _infer_constituents(
                    ing.canonical_name,
                    ing.visual_evidence,
                    [i.canonical_name for i in raw_ings if i.ingredient_id != ing.ingredient_id],
                )
                stage_desc = (
                    ing.visual_evidence[0].raw_evidence
                    if ing.visual_evidence
                    else f"Prepared intermediate mixture ({ing.canonical_name})"
                )
                if ing.quantity_note and ing.quantity_note.lower() not in stage_desc.lower():
                    stage_desc = f"{stage_desc.rstrip('.')} ({ing.quantity_note})."
                mixtures.append(
                    IntermediateMixture(
                        mixture_id=f"mix_{ing.ingredient_id.removeprefix('ing_')}",
                        name=ing.canonical_name,
                        constituent_ingredients=constituents,
                        preparation_stage=stage_desc,
                        needs_verification=True,
                        evidence_refs=all_refs,
                    )
                )
            else:
                atomic_ings.append(ing)

        # Suppress visual-only sub-token phantoms (e.g., "Milk" emitted solely inside "Milk Cream").
        filtered_ings = [
            ing for ing in atomic_ings if not _is_subtoken_phantom(ing, atomic_ings)
        ]

        # Track audio-flagged unresolved quantities by segment ID and ingredient keywords.
        unresolved_qty_items = [
            u for u in fusion.unresolved_items if u.item_type == "uncertain_quantity"
        ]
        unresolved_qty_text = " ".join(
            f"{u.raw_evidence} {u.reason} {' '.join(u.possible_interpretations)}"
            for u in unresolved_qty_items
        ).lower()
        unresolved_qty_sources = {
            r.source_id
            for u in unresolved_qty_items
            for r in u.audio_evidence
        }

        # Reconcile cross-modal overlaps (disjunctive audio vs visual overlay; qualified vs base spice in same window).
        merged_away_ids: set[str] = set()
        reconcile_partner: dict[str, FusedIngredient] = {}

        for ing in filtered_ings:
            if ing.ingredient_id in merged_away_ids:
                continue
            if ing.is_ambiguous_identity:
                parsed = parse_ingredient_name(ing.original_name)
                cand_lowers = {c.lower() for c in parsed.candidate_identities}
                ing_low = ing.canonical_name.lower()
                for other in filtered_ings:
                    if other.ingredient_id == ing.ingredient_id or other.ingredient_id in merged_away_ids:
                        continue
                    other_low = other.canonical_name.lower()
                    if other.visual_evidence and (
                        other_low in cand_lowers
                        or ing_low.startswith(f"{other_low} (")
                        or ing_low == other_low
                    ):
                        merged_away_ids.add(other.ingredient_id)
                        reconcile_partner[ing.ingredient_id] = other
                        break
            elif ing.evidence_status == "audio_only":
                a_words = ing.canonical_name.lower().split()
                a_windows = [
                    (r.timestamp_start, r.timestamp_end)
                    for r in ing.audio_evidence
                    if r.timestamp_start is not None and r.timestamp_end is not None
                ]
                for other in filtered_ings:
                    if (
                        other.ingredient_id == ing.ingredient_id
                        or other.ingredient_id in merged_away_ids
                        or other.evidence_status != "visual_only"
                    ):
                        continue
                    o_words = other.canonical_name.lower().split()
                    if len(a_words) > len(o_words) and a_words[-len(o_words) :] == o_words:
                        overlaps = any(
                            v.timestamp_start is not None and (s - 10.0) <= v.timestamp_start <= (e + 10.0)
                            for s, e in a_windows
                            for v in other.visual_evidence
                        )
                        if overlaps:
                            merged_away_ids.add(other.ingredient_id)
                            reconcile_partner[ing.ingredient_id] = other
                            break

        def _clean_form_label(raw_form: str | None) -> str | None:
            txt = (raw_form or "").strip().lower()
            if not txt:
                return None
            if "," in txt:
                parts = [p.strip() for p in txt.split(",") if p.strip()]
                kept: list[str] = []
                for p in parts:
                    if any(other != p and re.search(rf"\b{re.escape(p)}\b", other) for other in parts):
                        continue
                    if p not in kept:
                        kept.append(p)
                txt = ", ".join(kept) if kept else parts[0]
            return txt

        def _unit_group(u: str | None) -> str:
            ul = (u or "").split(",", 1)[0].strip().lower()
            if ul in {"g", "gm", "gms", "gram", "grams"}:
                return "gram"
            if ul in {"tbsp", "tbs", "tablespoon", "tablespoons"}:
                return "tbsp"
            if ul in {"tsp", "teaspoon", "teaspoons"}:
                return "tsp"
            return ul

        structured_ingredients: list[StructuredIngredient] = []
        name_alias_to_clean: dict[str, str] = {}
        uncertainty_notes: list[UncertaintyNote] = []

        for ing in filtered_ings:
            if ing.ingredient_id in merged_away_ids:
                continue
            partner = reconcile_partner.get(ing.ingredient_id)
            combined_audio = [*ing.audio_evidence, *(partner.audio_evidence if partner else [])]
            combined_visual = [*ing.visual_evidence, *(partner.visual_evidence if partner else [])]
            all_refs = [_to_recipe_evidence_ref(r) for r in [*combined_audio, *combined_visual]]
            orig_names = list(
                dict.fromkeys(
                    [*ing.original_names, ing.original_name, *(partner.original_names if partner else [])]
                )
            )

            # Build per-form breakdown preserving distinct culinary forms, roles, and stage contexts.
            raw_variants = [*ing.form_variants, *(partner.form_variants if partner else [])]
            form_buckets: dict[tuple[Any, ...], dict[str, Any]] = {}
            unformed_quantities: list[tuple[Any, str | None, str | None, str | None, str, list[str]]] = []
            for var in raw_variants:
                norm_form = _clean_form_label(var.form)
                norm_role = (var.role or "").strip().lower() or None
                norm_stage = _clean_form_label(getattr(var, "stage_context", None))
                var_q_note = getattr(var, "quantity_note", None)
                if norm_form is None and norm_role is None:
                    if var.quantity is not None or var_q_note:
                        unformed_quantities.append(
                            (var.quantity, var.unit, var_q_note, norm_stage, var.source_modality, list(var.evidence_ids))
                        )
                    continue

                base_key: tuple[Any, ...] = ("form", norm_form) if norm_form is not None else ("role", norm_role or "")
                existing_fb = form_buckets.get(base_key)
                if existing_fb is not None:
                    has_existing_qty = bool(existing_fb["quantities"] or existing_fb["quantity_notes"])
                    has_new_qty = var.quantity is not None or bool(var_q_note)
                    existing_sig = (
                        str(existing_fb["quantities"][0][0]).lower() if existing_fb["quantities"] else "",
                        _unit_group(existing_fb["quantities"][0][1]) if existing_fb["quantities"] else "",
                        str(existing_fb["quantity_notes"][0][0]).lower() if existing_fb["quantity_notes"] else "",
                    )
                    new_sig = (
                        str(var.quantity).lower() if var.quantity is not None else "",
                        _unit_group(var.unit) if var.quantity is not None else "",
                        str(var_q_note).lower() if var_q_note else "",
                    )
                    if has_existing_qty and has_new_qty and existing_sig != new_sig:
                        key: tuple[Any, ...] = (*base_key, norm_stage or len(form_buckets), new_sig)
                    else:
                        key = base_key
                else:
                    key = base_key

                fb = form_buckets.setdefault(
                    key,
                    {
                        "form": norm_form,
                        "role": norm_role,
                        "stage_context": norm_stage,
                        "quantities": [],
                        "quantity_notes": [],
                        "evidence_ids": [],
                    },
                )
                if norm_role and not fb["role"]:
                    fb["role"] = norm_role
                if norm_stage and not fb["stage_context"]:
                    fb["stage_context"] = norm_stage
                if var.quantity is not None:
                    fb["quantities"].append((var.quantity, var.unit, var.source_modality))
                if var_q_note:
                    fb["quantity_notes"].append((var_q_note, var.source_modality))
                for eid in var.evidence_ids:
                    if eid not in fb["evidence_ids"]:
                        fb["evidence_ids"].append(eid)

            forms_out: list[StructuredIngredientForm] = []
            ref_by_id = {r.evidence_id: r for r in all_refs}
            seen_named_qty_sigs: set[tuple[str, str]] = set()
            for fb in form_buckets.values():
                f_lbl = fb["form"]
                r_lbl = fb["role"]
                s_ctx = fb["stage_context"]
                if f_lbl is None and r_lbl is None:
                    continue
                chosen_q, chosen_u, q_src = (
                    fb["quantities"][0] if fb["quantities"] else (None, None, "none")
                )
                chosen_q_note, note_src = (
                    fb["quantity_notes"][0] if fb["quantity_notes"] else (None, "none")
                )
                if chosen_q is not None:
                    seen_named_qty_sigs.add((str(chosen_q).strip().lower(), _unit_group(chosen_u)))
                has_unres_qty = any(
                    tok in unresolved_qty_text for tok in (ing.canonical_name.lower(), (f_lbl or "")) if len(tok) > 2
                )
                q_stat = _classify_quantity_status(
                    chosen_q,
                    chosen_u,
                    needs_review=ing.needs_manual_review,
                    quantity_confidence=ing.quantity_confidence,
                    is_uncertain_flag=has_unres_qty,
                    is_approximate_text=(r_lbl == "to taste" or f_lbl == "to taste"),
                    quantity_note=chosen_q_note,
                )
                forms_out.append(
                    StructuredIngredientForm(
                        form=f_lbl,
                        role=r_lbl,
                        stage_context=s_ctx,
                        quantity=chosen_q,
                        unit=chosen_u,
                        quantity_note=chosen_q_note,
                        quantity_status=q_stat,
                        quantity_provenance=(
                            q_src if chosen_q is not None else (note_src if chosen_q_note else "missing")
                        ),
                        evidence_refs=[ref_by_id[eid] for eid in fb["evidence_ids"] if eid in ref_by_id],
                    )
                )

            # Determine top-level ingredient name, quantity, status, and uncertainty notes.
            clean_name = ing.canonical_name
            qty = ing.quantity
            unit = ing.unit
            qty_note = getattr(ing, "quantity_note", None)
            qty_prov = ing.quantity_source
            ev_status = ing.evidence_status
            conf = ing.confidence
            needs_ver = ing.needs_manual_review
            unc_note = ing.ambiguity_reason or ing.visual_ambiguity_note

            if partner is not None:
                name_alias_to_clean[partner.canonical_name.strip().lower()] = clean_name
                if ing.is_ambiguous_identity:
                    clean_name = partner.canonical_name
                    name_alias_to_clean[ing.canonical_name.strip().lower()] = clean_name
                    ev_status = "uncertain"
                    needs_ver = True
                    qty = partner.quantity if partner.quantity is not None else ing.quantity
                    unit = partner.unit or ing.unit
                    qty_note = partner.quantity_note or qty_note
                    qty_prov = f"{partner.quantity_source} (cross-referenced with {ing.original_name})"
                    unc_note = (
                        f"Audio mentions alternative '{ing.original_name}'; visual overlay shows '{partner.canonical_name}'. "
                        "Needs verification to confirm exact identity."
                    )
                else:
                    # Qualified audio + base visual (e.g., Kashmiri Red Chili Powder vs Red Chili Powder)
                    if qty is None and partner.quantity is not None:
                        qty = partner.quantity
                        unit = partner.unit
                        qty_prov = f"{partner.quantity_source} (visual '{partner.canonical_name}'; audio '{clean_name}' uncertain)"
                    if qty_note is None and partner.quantity_note:
                        qty_note = partner.quantity_note
                    needs_ver = True
                    ev_status = "uncertain"
                    unc_note = (
                        f"Audio specifies '{clean_name}' without confirmed quantity, while visual overlay specifies "
                        f"'{partner.canonical_name}' ({qty} {unit or ''}).".strip()
                    )

            # Recover un-formed numeric quantities when top-level qty is None:
            # - If named forms have no conflicting quantities and there is one unique unformed qty, promote to top-level qty.
            # - If named forms already carry distinct quantities (e.g. 50g grated) and unformed carries another (e.g. 200g),
            #   preserve the extra unformed qty as an explicit unspecified-form entry so it isn't lost.
            if qty is None and unformed_quantities:
                unique_unformed: list[tuple[Any, str | None, str | None, str | None, str, list[str]]] = []
                seen_u_sigs: set[tuple[str, str, str, str]] = set()
                for uq, uu, uq_note, u_stage, usrc, ueids in unformed_quantities:
                    sig = (
                        str(uq).strip().lower() if uq is not None else "",
                        _unit_group(uu),
                        str(uq_note).strip().lower() if uq_note else "",
                        str(u_stage).strip().lower() if u_stage else "",
                    )
                    base_sig = (sig[0], sig[1])
                    if sig not in seen_u_sigs and (uq is None or base_sig not in seen_named_qty_sigs):
                        seen_u_sigs.add(sig)
                        unique_unformed.append((uq, uu, uq_note, u_stage, usrc, ueids))
                if not seen_named_qty_sigs and len(unique_unformed) == 1:
                    uq, uu, uq_note, _, usrc, _ = unique_unformed[0]
                    qty, unit, qty_prov = uq, uu, usrc
                    if qty_note is None and uq_note:
                        qty_note = uq_note
                elif unique_unformed:
                    for uq, uu, uq_note, u_stage, usrc, ueids in unique_unformed:
                        forms_out.append(
                            StructuredIngredientForm(
                                form="whole / unspecified form",
                                role=None,
                                stage_context=u_stage,
                                quantity=uq,
                                unit=uu,
                                quantity_note=uq_note,
                                quantity_status="approximate" if (uq is None and uq_note) else "uncertain",
                                quantity_provenance=usrc,
                                evidence_refs=[ref_by_id[eid] for eid in ueids if eid in ref_by_id],
                            )
                        )

            ing_audio_sources = {r.source_id for r in combined_audio}
            has_unres_qty = (
                bool(ing_audio_sources & unresolved_qty_sources)
                or any(
                    tok in unresolved_qty_text
                    for tok in ing.canonical_name.lower().split()
                    if len(tok) > 3
                )
            )
            qty_stat = _classify_quantity_status(
                qty,
                unit,
                needs_review=needs_ver,
                quantity_confidence=ing.quantity_confidence,
                is_uncertain_flag=has_unres_qty and qty_prov.startswith("audio"),
                is_approximate_text="to taste" in ing.preparation_forms,
                quantity_note=qty_note,
            )
            if len(forms_out) > 1 and qty is None:
                qty_prov = "multiple_forms_see_forms_list"

            has_form_quantities = any(f.quantity is not None or bool(f.quantity_note) for f in forms_out)
            if qty is None and not qty_note and has_form_quantities:
                qty_stat = "uncertain"
                if qty_prov in {"none", "multiple_sources"}:
                    qty_prov = "see_forms_list"

            # Record explicit uncertainty notes without inflating noise.
            if qty_stat == "missing" and not has_form_quantities:
                uncertainty_notes.append(
                    UncertaintyNote(
                        category="missing_quantity",
                        subject=clean_name,
                        detail=f"Quantity for '{clean_name}' is not confirmed in available audio/visual evidence.",
                        source_ids=[r.source_id for r in all_refs],
                    )
                )
            elif qty_stat in {"uncertain", "approximate"} or has_unres_qty:
                qty_display = (
                    f"{qty} {unit or ''}".strip()
                    if qty is not None
                    else (qty_note or "multiple form-specific amounts (see forms)")
                )
                uncertainty_notes.append(
                    UncertaintyNote(
                        category="uncertain_quantity",
                        subject=clean_name,
                        detail=unc_note or f"Quantity '{qty_display}' requires ASR/visual verification.",
                        source_ids=[r.source_id for r in all_refs],
                    )
                )
            if ev_status == "visual_only":
                uncertainty_notes.append(
                    UncertaintyNote(
                        category="visual_only_addition",
                        subject=clean_name,
                        detail=f"'{clean_name}' is supported only by visual observations without matching spoken audio.",
                        source_ids=[r.source_id for r in all_refs],
                    )
                )
            if ing.is_ambiguous_identity or unc_note:
                if not any(n.subject == clean_name and n.detail == unc_note for n in uncertainty_notes):
                    uncertainty_notes.append(
                        UncertaintyNote(
                            category="ambiguous_identity",
                            subject=clean_name,
                            detail=unc_note or f"Identity or provenance for '{clean_name}' needs review.",
                            source_ids=[r.source_id for r in all_refs],
                        )
                    )

            name_alias_to_clean[ing.canonical_name.strip().lower()] = clean_name
            for raw_alias in orig_names:
                name_alias_to_clean.setdefault(raw_alias.strip().lower(), clean_name)
            if partner is not None:
                name_alias_to_clean[partner.canonical_name.strip().lower()] = clean_name
            structured_ingredients.append(
                StructuredIngredient(
                    ingredient_id=make_ingredient_id(clean_name),
                    name=clean_name,
                    original_names=orig_names,
                    forms=forms_out,
                    quantity=qty,
                    unit=unit,
                    quantity_note=qty_note,
                    quantity_status=qty_stat,
                    quantity_provenance=qty_prov or "none",
                    evidence_status=ev_status,
                    confidence=conf,
                    needs_verification=bool(needs_ver or qty_stat in {"uncertain", "missing"}),
                    uncertainty_note=unc_note,
                    evidence_refs=all_refs,
                )
            )

        # Extract explicitly evidenced substitutions generically from audio/event text (never invented).
        substitutions: list[SubstitutionNote] = []
        known_ing_names = [i.name for i in structured_ingredients]

        def _match_known_ingredient(phrase: str) -> str | None:
            p_low = phrase.strip().lower()
            for name in known_ing_names:
                n_low = name.lower()
                if n_low == p_low or n_low in p_low or p_low in n_low:
                    return name
            return None

        paren_alt_re = re.compile(r"\b([a-z][a-z ]{1,30}?)\s*\(\s*or\s+([^()]{2,60})\)", re.IGNORECASE)
        instead_re = re.compile(
            r"\b([a-z][a-z ]{1,30}?)\s+(?:instead of|in place of)\s+([a-z][a-z ]{1,30})\b",
            re.IGNORECASE,
        )

        sub_counter = 0
        seen_sub_keys: set[tuple[str, str]] = set()
        audio_sources_to_scan = [
            *(a_ref for ev in fusion.cooking_events for a_ref in ev.audio_evidence),
            *(a_ref for ing in fusion.ingredients for a_ref in ing.audio_evidence),
        ]
        for a_ref in audio_sources_to_scan:
            snippet = a_ref.interpreted_text or a_ref.corrected_text or a_ref.raw_evidence
            for match in paren_alt_re.finditer(snippet):
                primary_phrase, alt_phrase = match.group(1).strip(), match.group(2).strip()
                matched_primary = _match_known_ingredient(primary_phrase) or _match_known_ingredient(alt_phrase)
                if not matched_primary:
                    continue
                alt_text = (
                    f"{primary_phrase} or {alt_phrase}"
                    if _match_known_ingredient(alt_phrase) == matched_primary
                    else alt_phrase
                )
                dedup_key = (matched_primary.lower(), alt_text.lower())
                if dedup_key in seen_sub_keys:
                    continue
                seen_sub_keys.add(dedup_key)
                sub_counter += 1
                substitutions.append(
                    SubstitutionNote(
                        substitution_id=f"sub_{sub_counter}",
                        primary_ingredient=matched_primary,
                        alternative=alt_text,
                        condition_or_note=f"Explicitly stated in audio: {snippet}",
                        evidence_refs=[_to_recipe_evidence_ref(a_ref)],
                    )
                )
            for match in instead_re.finditer(snippet):
                alt_phrase, primary_phrase = match.group(1).strip(), match.group(2).strip()
                matched_primary = _match_known_ingredient(primary_phrase)
                if not matched_primary:
                    continue
                dedup_key = (matched_primary.lower(), alt_phrase.lower())
                if dedup_key in seen_sub_keys:
                    continue
                seen_sub_keys.add(dedup_key)
                sub_counter += 1
                substitutions.append(
                    SubstitutionNote(
                        substitution_id=f"sub_{sub_counter}",
                        primary_ingredient=matched_primary,
                        alternative=alt_phrase,
                        condition_or_note=f"Explicitly stated in audio: {snippet}",
                        evidence_refs=[_to_recipe_evidence_ref(a_ref)],
                    )
                )
        unique_subs = substitutions

        # Consolidate cooking events chronologically (excluding dish_preview & ingredient_display).
        anchors, excluded_ids = self._consolidate_events(
            events=fusion.cooking_events,
            mixtures=mixtures,
            name_alias_to_clean=name_alias_to_clean,
        )

        # Collect missing information and incomplete-coverage notes.
        missing_info: list[str] = []
        missing_qty_ings = [i.name for i in structured_ingredients if i.quantity_status == "missing"]
        if missing_qty_ings:
            missing_info.append(
                f"Quantities are not specified in audio or video overlays for: {', '.join(missing_qty_ings)}."
            )
        missing_info.append(
            "Overall total preparation time, total cooking time, and serving count are not explicitly stated as full totals in audio or video."
        )
        # Check for truncated audio / unresolved items indicating incomplete audio coverage.
        if any(u.item_type == "ambiguous_speech" for u in fusion.unresolved_items):
            missing_info.append(
                "Some spoken transitions contain WhisperX gaps or truncated speech (e.g., outro cutoff and intermediate visual-only spice additions)."
            )

        # Preserve unresolved fusion items not yet represented as uncertainty notes.
        existing_subjects = {u.subject.lower() for u in uncertainty_notes}
        for u in fusion.unresolved_items:
            if u.item_type in {"ambiguous_spice", "ambiguous_speech"} and u.raw_evidence.lower() not in existing_subjects:
                if u.item_type == "ambiguous_speech":
                    uncertainty_notes.append(
                        UncertaintyNote(
                            category="incomplete_audio_coverage",
                            subject=u.raw_evidence,
                            detail=u.reason,
                            source_ids=[r.source_id for r in u.audio_evidence],
                        )
                    )

        return PreparedRecipeEvidence(
            job_id=fusion.job_id,
            recipe_title=recipe_title,
            preparation_time=None,
            cooking_time=None,
            servings=None,
            ingredients=structured_ingredients,
            intermediate_mixtures=mixtures,
            event_anchors=anchors,
            substitutions=unique_subs,
            missing_information=missing_info,
            uncertainty_notes=uncertainty_notes,
            excluded_event_ids=excluded_ids,
            verification_status=fusion.verification_status,
            source_coverage_note=fusion.fusion_summary.coverage_note,
        )

    def _consolidate_events(
        self,
        *,
        events: list[FusedCookingEvent],
        mixtures: list[IntermediateMixture],
        name_alias_to_clean: dict[str, str],
    ) -> tuple[list[PreparedEventAnchor], list[str]]:
        """Exclude preview/display events, group grinding & redundant stir frames, preserve order."""
        mixture_names_lower = {m.name.lower(): m.name for m in mixtures}
        excluded_ids: list[str] = []
        usable: list[FusedCookingEvent] = []

        sorted_events = sorted(
            events,
            key=lambda e: (
                e.timestamp_start if e.timestamp_start is not None else float("inf"),
                e.timestamp_end if e.timestamp_end is not None else float("inf"),
                e.event_id,
            ),
        )
        first_audio_start = min(
            (e.timestamp_start for e in sorted_events if e.audio_evidence and e.timestamp_start is not None),
            default=None,
        )
        last_audio_end = max(
            (
                (e.timestamp_end if e.timestamp_end is not None else e.timestamp_start)
                for e in sorted_events
                if e.audio_evidence and (e.timestamp_end is not None or e.timestamp_start is not None)
            ),
            default=None,
        )

        for evt in sorted_events:
            desc_low = evt.description.lower()
            is_display_hold = (
                not evt.audio_evidence
                and any(tok in desc_low for tok in ("held over", "being held", "held in a"))
                and not any(
                    tok in desc_low
                    for tok in (
                        "added",
                        "adding",
                        "pouring",
                        "poured",
                        "transfer",
                        "stir",
                        "chop",
                        "slice",
                        "grating",
                        "grinding",
                    )
                )
            )
            evt_end = evt.timestamp_end if evt.timestamp_end is not None else evt.timestamp_start
            is_intro_teaser = (
                not evt.audio_evidence
                and first_audio_start is not None
                and evt_end is not None
                and evt_end < first_audio_start
                and evt.event_type != "heating_oil"
                and not (evt.event_type == "ingredient_preparation" and (first_audio_start - evt_end) <= 5.0)
            )
            if evt.event_type in {"dish_preview", "ingredient_display", "visual_state"} or is_display_hold or is_intro_teaser:
                excluded_ids.append(evt.event_id)
                continue
            usable.append(evt)

        def map_event_ingredients(raw_list: list[str]) -> tuple[list[str], list[str]]:
            atomic_out: list[str] = []
            mix_out: list[str] = []
            for raw_name in raw_list:
                if raw_name.lower() in mixture_names_lower:
                    m_name = mixture_names_lower[raw_name.lower()]
                    if m_name not in mix_out:
                        mix_out.append(m_name)
                    continue
                cleaned = name_alias_to_clean.get(raw_name.strip().lower(), raw_name)
                if cleaned not in atomic_out:
                    atomic_out.append(cleaned)
            return atomic_out, mix_out

        # Pass 1: create anchors for all audio-backed events first so visual_only events
        # attach to the actual overlapping audio event (not whichever came earlier).
        audio_events = [e for e in usable if e.audio_evidence]
        visual_events = [e for e in usable if not e.audio_evidence]
        audio_anchors: list[tuple[FusedCookingEvent, PreparedEventAnchor]] = []

        for idx_a, evt in enumerate(audio_events, start=1):
            ings, mixs = map_event_ingredients(evt.related_ingredients)
            refs = [_to_recipe_evidence_ref(r) for r in [*evt.audio_evidence, *evt.visual_evidence]]
            precision: TimestampPrecision = (
                "mixed"
                if (evt.audio_evidence and evt.visual_evidence)
                else evt.timestamp_precision
            )
            anchor = PreparedEventAnchor(
                anchor_id=f"tmp_a_{idx_a}",
                stage=_infer_stage(evt),
                source_event_ids=[evt.event_id],
                raw_summary=evt.description,
                timestamp_start=evt.timestamp_start,
                timestamp_end=evt.timestamp_end,
                timestamp_precision=precision,
                timestamp_note=evt.timestamp_note,
                ingredients_used=ings,
                intermediate_mixtures_used=mixs,
                evidence_status=evt.evidence_status,
                confidence=evt.confidence,
                needs_verification=evt.needs_manual_review,
                is_visual_only_action=False,
                is_visual_checkpoint_candidate=bool(evt.visual_evidence),
                evidence_refs=refs,
            )
            audio_anchors.append((evt, anchor))

        def find_covering_audio_anchor(vis_evt: FusedCookingEvent) -> PreparedEventAnchor | None:
            v_ings = {name_alias_to_clean.get(r.strip().lower(), r) for r in vis_evt.related_ingredients}
            vt = vis_evt.timestamp_start
            if vt is None:
                return None
            candidates: list[tuple[float, PreparedEventAnchor]] = []
            for a_evt, a_anchor in audio_anchors:
                a_start = min(
                    [r.timestamp_start for r in a_evt.audio_evidence if r.timestamp_start is not None]
                    or [a_evt.timestamp_start or vt]
                )
                a_end = max(
                    [r.timestamp_end for r in a_evt.audio_evidence if r.timestamp_end is not None]
                    or [a_evt.timestamp_end or vt]
                )
                if not ((a_start - 5.0) <= vt <= (a_end + 5.0)):
                    continue
                a_ings = {name_alias_to_clean.get(r.strip().lower(), r) for r in a_evt.related_ingredients}
                # Visual heating_oil covered if matching audio event covers oil heating / same oil ingredient.
                is_match = False
                if v_ings and v_ings.issubset(a_ings):
                    is_match = True
                elif vis_evt.event_type in _LOW_SIGNAL_VISUAL_ACTIONS or (
                    vis_evt.event_type == "cooking_action"
                    and not any(
                        tok in vis_evt.description.lower()
                        for tok in (*_GRINDING_TOKENS, "pouring", "scoop", "serving")
                    )
                ):
                    is_match = True
                if is_match:
                    ref_center = a_evt.timestamp_start if a_evt.timestamp_start is not None else a_start
                    candidates.append((abs(vt - ref_center), a_anchor))
            if not candidates:
                return None
            candidates.sort(key=lambda item: item[0])
            return candidates[0][1]

        # Pass 2: walk visual_only events cleanly so grinding sequences merge across interleaved audio.
        standalone_visual_anchors: list[PreparedEventAnchor] = []
        v_idx = 0
        vis_counter = 0

        while v_idx < len(visual_events):
            evt = visual_events[v_idx]
            desc_low = evt.description.lower()

            is_grind_start = any(tok in desc_low for tok in _GRINDING_TOKENS)
            if is_grind_start:
                group = [evt]
                j = v_idx + 1
                while j < len(visual_events):
                    nxt = visual_events[j]
                    nxt_low = nxt.description.lower()
                    prev_end = group[-1].timestamp_end or group[-1].timestamp_start or 0.0
                    nxt_start = nxt.timestamp_start or prev_end
                    if (nxt_start - prev_end) <= 6.5 and (
                        any(tok in nxt_low for tok in _GRINDING_TOKENS)
                        or "lid" in nxt_low
                    ):
                        group.append(nxt)
                        j += 1
                    else:
                        break

                refs = [_to_recipe_evidence_ref(r) for g in group for r in g.visual_evidence]
                all_raw_ings = [r for g in group for r in g.related_ingredients]
                ings, mixs = map_event_ingredients(all_raw_ings)
                if not mixs and mixtures:
                    for m in mixtures:
                        if any(tok in m.name.lower() for tok in ("paste", "puree", "batter")):
                            mixs.append(m.name)
                starts = [g.timestamp_start for g in group if g.timestamp_start is not None]
                ends = [g.timestamp_end for g in group if g.timestamp_end is not None]
                vis_counter += 1
                standalone_visual_anchors.append(
                    PreparedEventAnchor(
                        anchor_id=f"tmp_v_{vis_counter}",
                        stage="grinding",
                        source_event_ids=[g.event_id for g in group],
                        raw_summary="; ".join(g.description.rstrip(".") for g in group) + ".",
                        timestamp_start=min(starts) if starts else None,
                        timestamp_end=max(ends) if ends else None,
                        timestamp_precision="frame_point",
                        timestamp_note=(
                            f"Observed in sampled visual frames ({min(starts)}s-{max(ends)}s); "
                            "sampled frames do not establish exact grinding duration."
                            if starts and ends
                            else "Visual frame observations only."
                        ),
                        ingredients_used=ings,
                        intermediate_mixtures_used=mixs,
                        evidence_status="visual_only",
                        confidence="medium",
                        needs_verification=True,
                        is_visual_only_action=True,
                        is_visual_checkpoint_candidate=True,
                        evidence_refs=refs,
                    )
                )
                v_idx = j
                continue

            covering_anchor = find_covering_audio_anchor(evt)
            if covering_anchor is not None:
                if evt.event_id not in covering_anchor.source_event_ids:
                    covering_anchor.source_event_ids.append(evt.event_id)
                existing_ref_ids = {r.evidence_id for r in covering_anchor.evidence_refs}
                for r in evt.visual_evidence:
                    if r.evidence_id not in existing_ref_ids:
                        covering_anchor.evidence_refs.append(_to_recipe_evidence_ref(r))
                if covering_anchor.timestamp_precision == "segment_level" and evt.visual_evidence:
                    covering_anchor.timestamp_precision = "mixed"
                covering_anchor.is_visual_checkpoint_candidate = True
                v_idx += 1
                continue

            # Standalone meaningful visual-only step; merge consecutive frames of same type+ingredients within <= 9s.
            ings, mixs = map_event_ingredients(evt.related_ingredients)
            if "pouring" in desc_low and "paste" in desc_low and mixtures and not mixs:
                for m in mixtures:
                    if "paste" in m.name.lower():
                        mixs.append(m.name)
            group = [evt]
            j = v_idx + 1
            while j < len(visual_events):
                nxt = visual_events[j]
                if find_covering_audio_anchor(nxt) is not None:
                    break
                nxt_ings, nxt_mixs = map_event_ingredients(nxt.related_ingredients)
                prev_end = group[-1].timestamp_end or group[-1].timestamp_start or 0.0
                nxt_start = nxt.timestamp_start or prev_end
                if (
                    nxt.event_type == evt.event_type
                    and nxt_ings == ings
                    and nxt_mixs == mixs
                    and (nxt_start - prev_end) <= 9.0
                    and not any(tok in nxt.description.lower() for tok in _GRINDING_TOKENS)
                ):
                    group.append(nxt)
                    j += 1
                else:
                    break

            refs = [_to_recipe_evidence_ref(r) for g in group for r in g.visual_evidence]
            starts = [g.timestamp_start for g in group if g.timestamp_start is not None]
            ends = [g.timestamp_end for g in group if g.timestamp_end is not None]
            distinct_ts_count = len({round(ts, 2) for ts in starts})

            # Visual-only serving/plating/generic observations must not become cooking instructions
            # unless supported by sequential multi-frame active action evidence.
            active_transition_verbs = (
                "pouring",
                "poured",
                "transfer",
                "adding",
                "being added",
                "added to",
                "chopping",
                "slicing",
                "kneading",
                "rolling",
                "frying",
                "roasting",
                "grinding",
                "blending",
                "arranging",
                "plating",
                "drizzling",
                "garnishing",
            )
            group_desc_low = " ".join(g.description.lower() for g in group)
            if evt.event_type == "serving":
                is_terminal_sequential_plating = (
                    distinct_ts_count >= 2
                    and (last_audio_end is None or (min(starts) if starts else 0.0) >= last_audio_end)
                    and any(v in group_desc_low for v in ("arranging", "plating", "transfer", "drizzling", "garnishing"))
                )
                if not is_terminal_sequential_plating:
                    for g in group:
                        excluded_ids.append(g.event_id)
                    v_idx = j
                    continue
            elif evt.event_type == "cooking_action":
                has_active_transition = any(v in group_desc_low for v in active_transition_verbs)
                if not (has_active_transition and (distinct_ts_count >= 2 or "pouring" in group_desc_low or "transfer" in group_desc_low)):
                    for g in group:
                        excluded_ids.append(g.event_id)
                    v_idx = j
                    continue

            vis_counter += 1
            standalone_visual_anchors.append(
                PreparedEventAnchor(
                    anchor_id=f"tmp_v_{vis_counter}",
                    stage=_infer_stage(evt),
                    source_event_ids=[g.event_id for g in group],
                    raw_summary="; ".join(g.description.rstrip(".") for g in group) + ("." if len(group) > 1 else ""),
                    timestamp_start=min(starts) if starts else evt.timestamp_start,
                    timestamp_end=max(ends) if ends else evt.timestamp_end,
                    timestamp_precision="frame_point",
                    timestamp_note=evt.timestamp_note,
                    ingredients_used=ings,
                    intermediate_mixtures_used=mixs,
                    evidence_status=evt.evidence_status,
                    confidence=evt.confidence,
                    needs_verification=bool(evt.needs_manual_review or True),
                    is_visual_only_action=True,
                    is_visual_checkpoint_candidate=True,
                    evidence_refs=refs,
                )
            )
            v_idx = j

        # Combine, sort chronologically, and assign sequential clean step_anchor_N IDs.
        anchors = [a for _, a in audio_anchors] + standalone_visual_anchors
        anchors.sort(
            key=lambda a: (
                a.timestamp_start if a.timestamp_start is not None else float("inf"),
                a.timestamp_end if a.timestamp_end is not None else float("inf"),
                0 if not a.is_visual_only_action else 1,
                a.source_event_ids[0] if a.source_event_ids else "",
            )
        )
        for seq_idx, anchor in enumerate(anchors, start=1):
            anchor.anchor_id = f"step_anchor_{seq_idx}"
        return anchors, excluded_ids

    def build_recipe_prompt(
        self,
        prepared: PreparedRecipeEvidence,
        *,
        retry_feedback: str | None = None,
    ) -> str:
        schema_example = {
            "recipe_title": prepared.recipe_title,
            "description": "Concise beginner-friendly summary strictly grounded in prepared evidence.",
            "numbered_instructions": [
                {
                    "anchor_id": "step_anchor_1",
                    "step_number": 1,
                    "instruction": "Beginner-friendly clear cooking instruction derived from this anchor.",
                    "stage": "prep",
                    "ingredients_used": ["Ingredient Name"],
                    "intermediate_mixtures_used": [],
                }
            ],
            "visual_checkpoints": [
                {
                    "anchor_id": "step_anchor_2",
                    "step_number": 2,
                    "description": "Visual cue confirming the step's cooking state.",
                    "timestamp": 45.0,
                }
            ],
            "missing_information": ["Copy and refine provided missing_information items without inventing new claims."],
            "additional_uncertainty_notes": [],
        }

        compact_evidence = {
            "recipe_title": prepared.recipe_title,
            "ingredients": [
                {
                    "name": i.name,
                    "forms": [
                        {
                            "form": f.form,
                            "role": f.role,
                            "stage_context": f.stage_context,
                            "quantity": f.quantity,
                            "unit": f.unit,
                            "quantity_note": f.quantity_note,
                            "status": f.quantity_status,
                        }
                        for f in i.forms
                    ],
                    "quantity": i.quantity,
                    "unit": i.unit,
                    "quantity_note": i.quantity_note,
                    "quantity_status": i.quantity_status,
                    "evidence_status": i.evidence_status,
                    "needs_verification": i.needs_verification,
                }
                for i in prepared.ingredients
            ],
            "intermediate_mixtures": [
                {"name": m.name, "constituents": m.constituent_ingredients, "stage": m.preparation_stage}
                for m in prepared.intermediate_mixtures
            ],
            "event_anchors_chronological": [
                {
                    "anchor_id": a.anchor_id,
                    "stage": a.stage,
                    "raw_summary": a.raw_summary,
                    "timestamp_start": a.timestamp_start,
                    "timestamp_end": a.timestamp_end,
                    "timestamp_precision": a.timestamp_precision,
                    "ingredients_used": a.ingredients_used,
                    "intermediate_mixtures_used": a.intermediate_mixtures_used,
                    "evidence_status": a.evidence_status,
                    "is_visual_checkpoint_candidate": a.is_visual_checkpoint_candidate,
                }
                for a in prepared.event_anchors
            ],
            "substitutions": [
                {"primary": s.primary_ingredient, "alternative": s.alternative, "note": s.condition_or_note}
                for s in prepared.substitutions
            ],
            "missing_information": prepared.missing_information,
            "uncertainty_notes": [{"subject": u.subject, "detail": u.detail} for u in prepared.uncertainty_notes],
        }

        prompt = (
            "Write beginner-friendly numbered instructions, recipe description, and visual checkpoint explanations "
            "from `PREPARED_EVIDENCE` (1-to-1 with `event_anchors_chronological`, preserving chronological order).\n"
            f"TARGET JSON SCHEMA:\n{json.dumps(schema_example, indent=2, ensure_ascii=False)}\n\n"
            f"PREPARED_EVIDENCE:\n{json.dumps(compact_evidence, indent=2, ensure_ascii=False)}"
        )
        if retry_feedback:
            prompt += f"\n\nPREVIOUS RESPONSE INVALID:\n{retry_feedback}\nFix every error strictly."
        return prompt

    def validate_and_ground_recipe(
        self,
        raw_response_text: str,
        prepared: PreparedRecipeEvidence,
        *,
        model_used: str,
    ) -> StructuredRecipeOutput:
        """Validate LLM draft against PreparedRecipeEvidence, preventing hallucinations and preserving provenance."""
        cleaned = _strip_optional_markdown_fences(raw_response_text)
        parsed = json.loads(cleaned)
        llm_draft = LlmFinalRecipeDraft.model_validate(parsed)

        anchor_by_id = {a.anchor_id: a for a in prepared.event_anchors}
        expected_anchor_order = [a.anchor_id for a in prepared.event_anchors]
        valid_ingredient_names = {i.name.lower(): i.name for i in prepared.ingredients}
        valid_mixture_names = {m.name.lower(): m.name for m in prepared.intermediate_mixtures}
        excluded_set = set(prepared.excluded_event_ids)

        if len(llm_draft.numbered_instructions) != len(expected_anchor_order):
            raise ValueError(
                f"Expected {len(expected_anchor_order)} numbered_instructions matching anchors, "
                f"got {len(llm_draft.numbered_instructions)}."
            )

        grounded_steps: list[NumberedInstruction] = []
        seen_anchors: set[str] = set()
        for expected_step_num, (expected_aid, step_draft) in enumerate(
            zip(expected_anchor_order, llm_draft.numbered_instructions, strict=True),
            start=1,
        ):
            if step_draft.anchor_id in excluded_set:
                raise ValueError(f"Step references excluded preview/display event '{step_draft.anchor_id}'.")
            if step_draft.anchor_id != expected_aid:
                raise ValueError(
                    f"Chronological anchor mismatch at step {expected_step_num}: "
                    f"expected '{expected_aid}', got '{step_draft.anchor_id}'."
                )
            if step_draft.anchor_id in seen_anchors:
                raise ValueError(f"Duplicate anchor_id '{step_draft.anchor_id}' in numbered_instructions.")
            seen_anchors.add(step_draft.anchor_id)

            anchor = anchor_by_id[expected_aid]

            # Validate all cited ingredients/mixtures actually exist in prepared evidence.
            grounded_ings: list[str] = []
            for raw_ing in step_draft.ingredients_used:
                norm_key = raw_ing.strip().lower()
                if norm_key in valid_ingredient_names:
                    canonical = valid_ingredient_names[norm_key]
                    if canonical not in grounded_ings:
                        grounded_ings.append(canonical)
                elif norm_key in valid_mixture_names:
                    mix_name = valid_mixture_names[norm_key]
                    if mix_name not in step_draft.intermediate_mixtures_used:
                        step_draft.intermediate_mixtures_used.append(mix_name)
                else:
                    raise ValueError(
                        f"Step {expected_step_num} references unsupported ingredient '{raw_ing}'."
                    )
            for req_ing in anchor.ingredients_used:
                if req_ing not in grounded_ings:
                    grounded_ings.append(req_ing)

            grounded_mixs: list[str] = []
            for raw_mix in step_draft.intermediate_mixtures_used:
                m_key = raw_mix.strip().lower()
                if m_key not in valid_mixture_names:
                    raise ValueError(
                        f"Step {expected_step_num} references unsupported intermediate mixture '{raw_mix}'."
                    )
                if valid_mixture_names[m_key] not in grounded_mixs:
                    grounded_mixs.append(valid_mixture_names[m_key])
            for req_mix in anchor.intermediate_mixtures_used:
                if req_mix not in grounded_mixs:
                    grounded_mixs.append(req_mix)

            grounded_steps.append(
                NumberedInstruction(
                    step_number=expected_step_num,
                    instruction=step_draft.instruction.strip(),
                    stage=step_draft.stage,
                    timestamp_start=anchor.timestamp_start,
                    timestamp_end=anchor.timestamp_end,
                    timestamp_precision=anchor.timestamp_precision,
                    timestamp_note=anchor.timestamp_note,
                    ingredients_used=grounded_ings,
                    intermediate_mixtures_used=grounded_mixs,
                    consolidated_event_ids=anchor.source_event_ids,
                    evidence_status=anchor.evidence_status,
                    confidence=anchor.confidence,
                    needs_verification=anchor.needs_verification,
                    evidence_refs=anchor.evidence_refs,
                )
            )

        step_num_by_anchor = {aid: idx for idx, aid in enumerate(expected_anchor_order, start=1)}
        grounded_checkpoints: list[RecipeVisualCheckpoint] = []
        for cp_idx, cp in enumerate(llm_draft.visual_checkpoints, start=1):
            if cp.anchor_id not in anchor_by_id:
                raise ValueError(f"Visual checkpoint references unknown anchor_id '{cp.anchor_id}'.")
            anchor = anchor_by_id[cp.anchor_id]
            if not anchor.is_visual_checkpoint_candidate:
                raise ValueError(
                    f"Visual checkpoint anchor '{cp.anchor_id}' has no visual frame evidence."
                )
            ts = cp.timestamp if cp.timestamp is not None else anchor.timestamp_start
            if (
                ts is not None
                and anchor.timestamp_start is not None
                and anchor.timestamp_end is not None
                and not (anchor.timestamp_start - 1e-4 <= ts <= anchor.timestamp_end + 1e-4)
            ):
                raise ValueError(
                    f"Visual checkpoint timestamp {ts}s falls outside anchor '{cp.anchor_id}' range "
                    f"[{anchor.timestamp_start}, {anchor.timestamp_end}]."
                )
            if (
                ts is not None
                and anchor.timestamp_start is not None
                and anchor.timestamp_end is None
                and abs(ts - anchor.timestamp_start) > 1e-4
            ):
                raise ValueError(
                    f"Visual checkpoint timestamp {ts}s does not match frame timestamp {anchor.timestamp_start}s."
                )
            grounded_checkpoints.append(
                RecipeVisualCheckpoint(
                    checkpoint_id=f"cp_{cp_idx}",
                    step_number=step_num_by_anchor[cp.anchor_id],
                    description=cp.description.strip(),
                    timestamp=ts,
                    timestamp_note=anchor.timestamp_note,
                    needs_visual_verification=True,
                    evidence_refs=[r for r in anchor.evidence_refs if r.evidence_type != "audio_segment"],
                )
            )

        merged_missing = list(dict.fromkeys([*prepared.missing_information, *llm_draft.missing_information]))
        merged_uncertainties = list(prepared.uncertainty_notes)
        for extra_note in llm_draft.additional_uncertainty_notes:
            cleaned_note = extra_note.strip()
            if cleaned_note and all(u.detail != cleaned_note for u in merged_uncertainties):
                merged_uncertainties.append(
                    UncertaintyNote(
                        category="other",
                        subject="synthesis_note",
                        detail=cleaned_note,
                        source_ids=[],
                    )
                )

        return StructuredRecipeOutput(
            job_id=prepared.job_id,
            recipe_title=prepared.recipe_title,
            description=llm_draft.description,
            preparation_time=prepared.preparation_time,
            cooking_time=prepared.cooking_time,
            servings=prepared.servings,
            ingredients=prepared.ingredients,
            intermediate_mixtures=prepared.intermediate_mixtures,
            numbered_instructions=grounded_steps,
            visual_checkpoints=grounded_checkpoints,
            substitutions=prepared.substitutions,
            missing_information=merged_missing,
            uncertainty_notes=merged_uncertainties,
            verification_status=prepared.verification_status,
            source_coverage_note=prepared.source_coverage_note,
            model_used=model_used,
        )

    def generate_recipe(
        self,
        fusion_data: dict[str, Any] | FusionResult,
        *,
        recipe_title: str = "Untitled Cooking Recipe",
        max_retries: int = MAX_MALFORMED_RETRIES,
    ) -> StructuredRecipeOutput:
        """Prepare evidence deterministically in Python, then call Gemini once (with retry safety)."""
        fusion = (
            fusion_data
            if isinstance(fusion_data, FusionResult)
            else FusionResult.model_validate(fusion_data)
        )
        prepared = self.prepare_evidence(fusion, recipe_title=recipe_title)

        model_used = (self._settings.gemini_model or "gemini-3-flash-preview").strip()
        if self._llm_caller is None:
            _, model_used = load_gemini_credentials(self._settings)

        retry_feedback: str | None = None
        last_error: Exception | None = None

        for attempt in range(max_retries + 1):
            prompt = self.build_recipe_prompt(prepared, retry_feedback=retry_feedback)
            raw_reply = self._invoke_llm(STRUCTURED_RECIPE_SYSTEM_INSTRUCTION, prompt)
            try:
                return self.validate_and_ground_recipe(
                    raw_reply,
                    prepared,
                    model_used=model_used,
                )
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                last_error = exc
                retry_feedback = str(exc)
                if attempt >= max_retries:
                    break

        raise RuntimeError(
            f"Final recipe generation failed validation after {max_retries + 1} attempts: {last_error}"
        )

    def generate_from_file(
        self,
        *,
        fusion_path: Path,
        output_path: Path | None = None,
        recipe_title: str = "Untitled Cooking Recipe",
    ) -> StructuredRecipeOutput:
        """Load FusionResult JSON locally, generate validated StructuredRecipeOutput, and optionally save."""
        if not fusion_path.exists() or not fusion_path.is_file():
            raise FileNotFoundError(f"Fusion JSON not found: {fusion_path}")

        fusion_data = json.loads(fusion_path.read_text(encoding="utf-8"))
        result = self.generate_recipe(fusion_data, recipe_title=recipe_title)

        if output_path is not None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")

        return result
