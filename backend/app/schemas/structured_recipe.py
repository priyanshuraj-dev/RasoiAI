"""Reusable, recipe-independent Pydantic schemas for evidence-grounded structured recipes."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ConfidenceLevel = Literal["high", "medium", "low"]
QuantityStatus = Literal["exact", "approximate", "uncertain", "missing"]
TimestampPrecision = Literal["segment_level", "frame_point", "mixed", "word_level"]
VerificationStatus = Literal["unverified", "partially_verified", "verified"]
CookingStage = Literal[
    "prep",
    "tempering",
    "cooking",
    "grinding",
    "finishing",
    "serving",
]
EvidenceStatus = Literal[
    "corroborated",
    "multi_source_not_temporally_aligned",
    "audio_only",
    "visual_only",
    "conflicting",
    "uncertain",
]


class RecipeEvidenceRef(BaseModel):
    """Original audio or visual evidence snippet preserved for full traceability."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(..., min_length=1)
    evidence_type: Literal["audio_segment", "visual_frame", "text_overlay"]
    source_id: str = Field(..., min_length=1)
    timestamp_start: float | None = Field(default=None, ge=0)
    timestamp_end: float | None = Field(default=None, ge=0)
    raw_evidence: str = Field(..., min_length=1)
    confidence: ConfidenceLevel


class StructuredIngredientForm(BaseModel):
    """Distinct preparation form or role preserved under a base ingredient."""

    model_config = ConfigDict(extra="forbid")

    form: str | None = None
    role: str | None = None
    stage_context: str | None = None
    quantity: float | int | str | None = None
    unit: str | None = None
    quantity_note: str | None = None
    quantity_status: QuantityStatus = "missing"
    quantity_provenance: str = Field(..., min_length=1)
    evidence_refs: list[RecipeEvidenceRef] = Field(default_factory=list)


class StructuredIngredient(BaseModel):
    """Deduplicated ingredient entry with preserved forms, quantity provenance, and uncertainty."""

    model_config = ConfigDict(extra="forbid")

    ingredient_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    original_names: list[str] = Field(default_factory=list)
    forms: list[StructuredIngredientForm] = Field(default_factory=list)
    quantity: float | int | str | None = None
    unit: str | None = None
    quantity_note: str | None = None
    quantity_status: QuantityStatus
    quantity_provenance: str = Field(..., min_length=1)
    evidence_status: EvidenceStatus
    confidence: ConfidenceLevel
    needs_verification: bool
    uncertainty_note: str | None = None
    evidence_refs: list[RecipeEvidenceRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_quantity_safety(self) -> StructuredIngredient:
        if (
            self.quantity is None
            and not self.quantity_note
            and self.quantity_status not in {"missing", "uncertain"}
        ):
            raise ValueError(
                f"Ingredient '{self.name}' has quantity=None so quantity_status cannot be '{self.quantity_status}'."
            )
        if self.quantity_status == "uncertain" and not self.needs_verification:
            raise ValueError(
                f"Ingredient '{self.name}' has uncertain quantity and must set needs_verification=true."
            )
        if self.evidence_status == "uncertain" and not self.needs_verification:
            raise ValueError(
                f"Ingredient '{self.name}' has uncertain evidence_status and must set needs_verification=true."
            )
        return self


class IntermediateMixture(BaseModel):
    """Prepared mixture, paste, puree, or batter kept distinct from raw shopping ingredients."""

    model_config = ConfigDict(extra="forbid")

    mixture_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    constituent_ingredients: list[str] = Field(default_factory=list)
    preparation_stage: str = Field(..., min_length=1)
    needs_verification: bool = True
    evidence_refs: list[RecipeEvidenceRef] = Field(default_factory=list)


class NumberedInstruction(BaseModel):
    """Beginner-friendly chronological cooking step grounded in consolidated fusion events."""

    model_config = ConfigDict(extra="forbid")

    step_number: int = Field(..., ge=1)
    instruction: str = Field(..., min_length=1)
    stage: CookingStage
    timestamp_start: float | None = Field(default=None, ge=0)
    timestamp_end: float | None = Field(default=None, ge=0)
    timestamp_precision: TimestampPrecision
    timestamp_note: str = Field(..., min_length=1)
    ingredients_used: list[str] = Field(default_factory=list)
    intermediate_mixtures_used: list[str] = Field(default_factory=list)
    consolidated_event_ids: list[str] = Field(..., min_length=1)
    evidence_status: EvidenceStatus
    confidence: ConfidenceLevel
    needs_verification: bool
    evidence_refs: list[RecipeEvidenceRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_timestamps(self) -> NumberedInstruction:
        if (
            self.timestamp_start is not None
            and self.timestamp_end is not None
            and self.timestamp_end < self.timestamp_start
        ):
            raise ValueError("timestamp_end must be >= timestamp_start.")
        return self


class RecipeVisualCheckpoint(BaseModel):
    """Key observable visual cue verifying a cooking transition."""

    model_config = ConfigDict(extra="forbid")

    checkpoint_id: str = Field(..., min_length=1)
    step_number: int | None = Field(default=None, ge=1)
    description: str = Field(..., min_length=1)
    timestamp: float | None = Field(default=None, ge=0)
    timestamp_note: str = Field(..., min_length=1)
    needs_visual_verification: bool = True
    evidence_refs: list[RecipeEvidenceRef] = Field(default_factory=list)


class SubstitutionNote(BaseModel):
    """Explicitly evidenced ingredient substitution or alternative."""

    model_config = ConfigDict(extra="forbid")

    substitution_id: str = Field(..., min_length=1)
    primary_ingredient: str = Field(..., min_length=1)
    alternative: str = Field(..., min_length=1)
    condition_or_note: str = Field(..., min_length=1)
    evidence_refs: list[RecipeEvidenceRef] = Field(default_factory=list)


class UncertaintyNote(BaseModel):
    """Preserved uncertainty or missing-information record."""

    model_config = ConfigDict(extra="forbid")

    category: Literal[
        "missing_quantity",
        "uncertain_quantity",
        "ambiguous_identity",
        "incomplete_audio_coverage",
        "visual_only_addition",
        "conflicting_evidence",
        "other",
    ]
    subject: str = Field(..., min_length=1)
    detail: str = Field(..., min_length=1)
    source_ids: list[str] = Field(default_factory=list)


class PreparedEventAnchor(BaseModel):
    """Deterministically consolidated cooking-event anchor sent to Gemini for prose synthesis."""

    model_config = ConfigDict(extra="forbid")

    anchor_id: str = Field(..., min_length=1)
    stage: CookingStage
    source_event_ids: list[str] = Field(..., min_length=1)
    raw_summary: str = Field(..., min_length=1)
    timestamp_start: float | None = Field(default=None, ge=0)
    timestamp_end: float | None = Field(default=None, ge=0)
    timestamp_precision: TimestampPrecision
    timestamp_note: str = Field(..., min_length=1)
    ingredients_used: list[str] = Field(default_factory=list)
    intermediate_mixtures_used: list[str] = Field(default_factory=list)
    evidence_status: EvidenceStatus
    confidence: ConfidenceLevel
    needs_verification: bool
    is_visual_only_action: bool = False
    is_visual_checkpoint_candidate: bool = False
    evidence_refs: list[RecipeEvidenceRef] = Field(default_factory=list)


class PreparedRecipeEvidence(BaseModel):
    """Compact cleaned intermediate evidence payload passed to Gemini in 1 request."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(..., min_length=1)
    recipe_title: str = Field(..., min_length=1)
    preparation_time: str | None = None
    cooking_time: str | None = None
    servings: str | None = None
    ingredients: list[StructuredIngredient]
    intermediate_mixtures: list[IntermediateMixture]
    event_anchors: list[PreparedEventAnchor]
    substitutions: list[SubstitutionNote]
    missing_information: list[str]
    uncertainty_notes: list[UncertaintyNote]
    excluded_event_ids: list[str] = Field(default_factory=list)
    verification_status: VerificationStatus
    source_coverage_note: str = Field(..., min_length=1)


class LlmStepRewrite(BaseModel):
    """Single Gemini-rewritten instruction referencing exact consolidated event anchors."""

    model_config = ConfigDict(extra="forbid")

    anchor_id: str = Field(..., min_length=1)
    step_number: int = Field(..., ge=1)
    instruction: str = Field(..., min_length=1)
    stage: CookingStage
    ingredients_used: list[str] = Field(default_factory=list)
    intermediate_mixtures_used: list[str] = Field(default_factory=list)


class LlmVisualCheckpointRewrite(BaseModel):
    """Single Gemini-polished visual checkpoint grounded in a prepared anchor or frame."""

    model_config = ConfigDict(extra="forbid")

    anchor_id: str = Field(..., min_length=1)
    step_number: int | None = Field(default=None, ge=1)
    description: str = Field(..., min_length=1)
    timestamp: float | None = Field(default=None, ge=0)


class LlmFinalRecipeDraft(BaseModel):
    """Strict JSON schema expected from the single Gemini recipe synthesis call."""

    model_config = ConfigDict(extra="forbid")

    recipe_title: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    numbered_instructions: list[LlmStepRewrite] = Field(..., min_length=1)
    visual_checkpoints: list[LlmVisualCheckpointRewrite] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    additional_uncertainty_notes: list[str] = Field(default_factory=list)

    @field_validator("recipe_title", "description")
    @classmethod
    def validate_non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class StructuredRecipeOutput(BaseModel):
    """Final persisted beginner-friendly structured recipe grounded in fused evidence."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(..., min_length=1)
    recipe_title: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    preparation_time: str | None = None
    cooking_time: str | None = None
    servings: str | None = None
    ingredients: list[StructuredIngredient]
    intermediate_mixtures: list[IntermediateMixture] = Field(default_factory=list)
    numbered_instructions: list[NumberedInstruction]
    visual_checkpoints: list[RecipeVisualCheckpoint]
    substitutions: list[SubstitutionNote] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    uncertainty_notes: list[UncertaintyNote] = Field(default_factory=list)
    verification_status: VerificationStatus
    source_coverage_note: str = Field(..., min_length=1)
    model_used: str = Field(..., min_length=1)

    @model_validator(mode="after")
    def validate_step_numbering(self) -> StructuredRecipeOutput:
        for expected_idx, step in enumerate(self.numbered_instructions, start=1):
            if step.step_number != expected_idx:
                raise ValueError(
                    f"numbered_instructions must be sequentially numbered (expected {expected_idx}, got {step.step_number})."
                )
        return self
