from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ConfidenceLevel = Literal["high", "medium", "low"]
EvidenceType = Literal["audio_segment", "visual_frame", "text_overlay"]
EvidenceStatus = Literal[
    "corroborated",
    "multi_source_not_temporally_aligned",
    "audio_only",
    "visual_only",
    "conflicting",
    "uncertain",
]
TemporalRelation = Literal["overlapping", "nearby", "non_overlapping", "unknown"]
TimestampPrecision = Literal["word_level", "segment_level", "frame_point", "estimated"]
QuantitySource = Literal[
    "audio_and_video",
    "audio_transcript",
    "visual_text_overlay",
    "visual_object",
    "conflicting",
    "none",
]
VerificationStatus = Literal["unverified", "partially_verified", "verified"]


class EvidenceReference(BaseModel):
    """Traceable audio or visual evidence snippet supporting a fused claim."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(..., min_length=1)
    evidence_type: EvidenceType
    source_id: str = Field(..., min_length=1)
    timestamp_start: float | None = Field(default=None, ge=0)
    timestamp_end: float | None = Field(default=None, ge=0)
    raw_evidence: str = Field(..., min_length=1)
    original_raw_text: str | None = None
    corrected_text: str | None = None
    interpreted_text: str | None = None
    asr_confidence: float | str | None = None
    confidence: ConfidenceLevel

    @field_validator("evidence_id", "source_id", "raw_evidence")
    @classmethod
    def validate_non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Evidence field must not be blank.")
        return stripped

    @model_validator(mode="after")
    def validate_audio_provenance_and_timestamps(self) -> EvidenceReference:
        if (
            self.timestamp_start is not None
            and self.timestamp_end is not None
            and self.timestamp_end < self.timestamp_start
        ):
            raise ValueError("timestamp_end must be greater than or equal to timestamp_start.")

        if self.evidence_type == "audio_segment" and self.original_raw_text is not None:
            if not self.original_raw_text.strip():
                raise ValueError("audio_segment original_raw_text must not be empty.")
        return self


class EventIngredientVerification(BaseModel):
    """Per-ingredient verification status and confidence inside a mixed-confidence event."""

    model_config = ConfigDict(extra="forbid")

    canonical_name: str = Field(..., min_length=1)
    evidence_status: EvidenceStatus
    confidence: ConfidenceLevel
    audio_supported: bool
    visual_confirmed: bool
    verification_note: str = Field(..., min_length=1)


class IngredientFormVariant(BaseModel):
    """Distinct preparation form or culinary role preserved under a shared base ingredient."""

    model_config = ConfigDict(extra="forbid")

    original_name: str = Field(..., min_length=1)
    form: str | None = None
    role: str | None = None
    source_modality: Literal["audio", "visual", "both"] = "audio"
    quantity: float | int | str | None = None
    unit: str | None = None
    quantity_note: str | None = None
    stage_context: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class FusedIngredient(BaseModel):
    """Ingredient entry fused across audio transcript/draft and video visual observations."""

    model_config = ConfigDict(extra="forbid")

    ingredient_id: str = Field(..., min_length=1)
    canonical_name: str = Field(..., min_length=1)
    base_ingredient_name: str | None = None
    original_name: str = Field(..., min_length=1)
    original_names: list[str] = Field(default_factory=list)
    preparation_forms: list[str] = Field(default_factory=list)
    ingredient_roles: list[str] = Field(default_factory=list)
    form_variants: list[IngredientFormVariant] = Field(default_factory=list)
    is_ambiguous_identity: bool = False
    ambiguity_reason: str | None = None
    quantity: float | int | str | None = None
    unit: str | None = None
    quantity_note: str | None = None
    quantity_source: QuantitySource = "none"
    quantity_confidence: ConfidenceLevel | None = None
    preparation: str | None = None
    audio_evidence: list[EvidenceReference] = Field(default_factory=list)
    visual_evidence: list[EvidenceReference] = Field(default_factory=list)
    ambiguous_visual_evidence: list[EvidenceReference] = Field(default_factory=list)
    visual_ambiguity_note: str | None = None
    temporal_relation: TemporalRelation = "unknown"
    temporal_corroborated: bool = False
    evidence_status: EvidenceStatus
    confidence: ConfidenceLevel
    needs_manual_review: bool

    @model_validator(mode="after")
    def validate_provenance(self) -> FusedIngredient:
        if not self.audio_evidence and not self.visual_evidence:
            raise ValueError("FusedIngredient must cite at least one audio or visual evidence reference.")
        if self.evidence_status in {"corroborated", "multi_source_not_temporally_aligned"} and (
            not self.audio_evidence or not self.visual_evidence
        ):
            raise ValueError(
                f"evidence_status='{self.evidence_status}' requires both audio_evidence and visual_evidence."
            )
        if self.temporal_relation == "non_overlapping" and self.evidence_status == "corroborated":
            raise ValueError(
                "Non-overlapping audio/visual timestamps must not use evidence_status='corroborated'; "
                "use 'multi_source_not_temporally_aligned'."
            )
        if self.temporal_relation in {"non_overlapping", "unknown", "nearby"} and self.temporal_corroborated:
            raise ValueError(
                "temporal_corroborated cannot be true unless temporal_relation is 'overlapping'."
            )
        if self.evidence_status == "conflicting" and not self.needs_manual_review:
            raise ValueError("Conflicting ingredients must set needs_manual_review=true.")
        if self.evidence_status == "uncertain" and self.confidence == "high":
            raise ValueError("Uncertain ingredients cannot have confidence='high'.")
        return self


class FusedCookingEvent(BaseModel):
    """Cooking action or state transition fused across audio instructions and video frames."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(..., min_length=1)
    event_type: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    timestamp_precision: TimestampPrecision
    timestamp_start: float | None = Field(default=None, ge=0)
    timestamp_end: float | None = Field(default=None, ge=0)
    timestamp_note: str = Field(..., min_length=1)
    related_ingredients: list[str] = Field(default_factory=list)
    preview_only_visual_elements: list[str] = Field(default_factory=list)
    ingredient_verifications: list[EventIngredientVerification] = Field(default_factory=list)
    audio_evidence: list[EvidenceReference] = Field(default_factory=list)
    visual_evidence: list[EvidenceReference] = Field(default_factory=list)
    temporal_relation: TemporalRelation = "unknown"
    temporal_corroborated: bool = False
    evidence_status: EvidenceStatus
    confidence: ConfidenceLevel
    needs_manual_review: bool

    @model_validator(mode="after")
    def validate_event(self) -> FusedCookingEvent:
        if not self.audio_evidence and not self.visual_evidence:
            raise ValueError("FusedCookingEvent must cite at least one audio or visual evidence reference.")
        if (
            self.timestamp_start is not None
            and self.timestamp_end is not None
            and self.timestamp_end < self.timestamp_start
        ):
            raise ValueError("timestamp_end must be greater than or equal to timestamp_start.")
        if self.evidence_status in {"corroborated", "multi_source_not_temporally_aligned"} and (
            not self.audio_evidence or not self.visual_evidence
        ):
            raise ValueError(
                f"evidence_status='{self.evidence_status}' cooking event requires both audio_evidence and visual_evidence."
            )
        if self.temporal_relation == "non_overlapping" and self.evidence_status == "corroborated":
            raise ValueError(
                "Non-overlapping cooking event cannot be labeled evidence_status='corroborated'."
            )
        if self.temporal_relation in {"non_overlapping", "unknown", "nearby"} and self.temporal_corroborated:
            raise ValueError(
                "temporal_corroborated cannot be true unless temporal_relation is 'overlapping'."
            )
        if self.evidence_status == "uncertain" and self.confidence == "high":
            raise ValueError("Uncertain cooking events cannot have confidence='high'.")
        if self.event_type == "dish_preview" and self.related_ingredients:
            raise ValueError(
                "Opening dish_preview events must keep preview garnish/dish items separate from related_ingredients."
            )
        return self


class FusionConflict(BaseModel):
    """Explicitly preserved conflict between audio and visual evidence without silent resolution."""

    model_config = ConfigDict(extra="forbid")

    conflict_id: str = Field(..., min_length=1)
    conflict_type: Literal[
        "quantity_mismatch",
        "unit_mismatch",
        "ingredient_mismatch",
        "timestamp_mismatch",
    ]
    target_id: str = Field(..., min_length=1)
    target_name: str = Field(..., min_length=1)
    audio_claim: str = Field(..., min_length=1)
    visual_claim: str = Field(..., min_length=1)
    audio_evidence: list[EvidenceReference] = Field(default_factory=list)
    visual_evidence: list[EvidenceReference] = Field(default_factory=list)
    resolution_status: Literal["unresolved"] = "unresolved"
    reason: str = Field(..., min_length=1)


class FusionUnresolvedItem(BaseModel):
    """Uncertain audio or visual item retained without conversion into confirmed truth."""

    model_config = ConfigDict(extra="forbid")

    item_id: str = Field(..., min_length=1)
    item_type: Literal[
        "uncertain_quantity",
        "uncertain_ingredient",
        "ambiguous_spice",
        "ambiguous_speech",
        "ambiguous_visual_object",
    ]
    raw_evidence: str = Field(..., min_length=1)
    possible_interpretations: list[str] = Field(default_factory=list)
    reason: str = Field(..., min_length=1)
    audio_evidence: list[EvidenceReference] = Field(default_factory=list)
    visual_evidence: list[EvidenceReference] = Field(default_factory=list)
    needs_manual_review: Literal[True] = True


class FusionSummary(BaseModel):
    """Aggregate summary counts across fused ingredients, events, conflicts, and unresolved items."""

    model_config = ConfigDict(extra="forbid")

    total_ingredients: int = Field(..., ge=0)
    corroborated_ingredients: int = Field(..., ge=0)
    multi_source_not_temporally_aligned_ingredients: int = Field(default=0, ge=0)
    audio_only_ingredients: int = Field(..., ge=0)
    visual_only_ingredients: int = Field(..., ge=0)
    conflicting_ingredients: int = Field(..., ge=0)
    uncertain_ingredients: int = Field(..., ge=0)
    total_cooking_events: int = Field(..., ge=0)
    corroborated_events: int = Field(..., ge=0)
    multi_source_not_temporally_aligned_events: int = Field(default=0, ge=0)
    audio_only_events: int = Field(..., ge=0)
    visual_only_events: int = Field(..., ge=0)
    conflicting_events: int = Field(..., ge=0)
    uncertain_events: int = Field(..., ge=0)
    total_conflicts: int = Field(..., ge=0)
    total_unresolved_items: int = Field(..., ge=0)
    ingredients_needing_manual_review: int = Field(..., ge=0)
    events_needing_manual_review: int = Field(..., ge=0)
    coverage_note: str = Field(..., min_length=1)


class FusionResult(BaseModel):
    """Top-level intermediate evidence-backed fusion output for Milestone 9."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(..., min_length=1)
    ingredients: list[FusedIngredient]
    cooking_events: list[FusedCookingEvent]
    conflicts: list[FusionConflict]
    unresolved_items: list[FusionUnresolvedItem]
    fusion_summary: FusionSummary
    verification_status: VerificationStatus

    @model_validator(mode="after")
    def validate_summary_counts(self) -> FusionResult:
        s = self.fusion_summary
        expected = {
            "total_ingredients": len(self.ingredients),
            "corroborated_ingredients": sum(1 for i in self.ingredients if i.evidence_status == "corroborated"),
            "multi_source_not_temporally_aligned_ingredients": sum(
                1 for i in self.ingredients if i.evidence_status == "multi_source_not_temporally_aligned"
            ),
            "audio_only_ingredients": sum(1 for i in self.ingredients if i.evidence_status == "audio_only"),
            "visual_only_ingredients": sum(1 for i in self.ingredients if i.evidence_status == "visual_only"),
            "conflicting_ingredients": sum(1 for i in self.ingredients if i.evidence_status == "conflicting"),
            "uncertain_ingredients": sum(1 for i in self.ingredients if i.evidence_status == "uncertain"),
            "total_cooking_events": len(self.cooking_events),
            "corroborated_events": sum(1 for e in self.cooking_events if e.evidence_status == "corroborated"),
            "multi_source_not_temporally_aligned_events": sum(
                1 for e in self.cooking_events if e.evidence_status == "multi_source_not_temporally_aligned"
            ),
            "audio_only_events": sum(1 for e in self.cooking_events if e.evidence_status == "audio_only"),
            "visual_only_events": sum(1 for e in self.cooking_events if e.evidence_status == "visual_only"),
            "conflicting_events": sum(1 for e in self.cooking_events if e.evidence_status == "conflicting"),
            "uncertain_events": sum(1 for e in self.cooking_events if e.evidence_status == "uncertain"),
            "total_conflicts": len(self.conflicts),
            "total_unresolved_items": len(self.unresolved_items),
            "ingredients_needing_manual_review": sum(1 for i in self.ingredients if i.needs_manual_review),
            "events_needing_manual_review": sum(1 for e in self.cooking_events if e.needs_manual_review),
        }
        for key, val in expected.items():
            if getattr(s, key) != val:
                raise ValueError(f"fusion_summary.{key} ({getattr(s, key)}) does not match actual count ({val}).")
        return self
