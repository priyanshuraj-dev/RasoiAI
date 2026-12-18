from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ConfidenceLevel = Literal["high", "medium", "low"]
CompletenessStatus = Literal["complete", "partial"]
VerificationStatus = Literal["unverified", "partially_verified", "verified"]
AttestationType = Literal[
    "spoken_and_added",
    "spoken_optional_or_alternative",
    "spoken_preparation_only",
    "spoken_dish_title_only",
]


class RecipeIngredient(BaseModel):
    """Structured ingredient claim traceable to transcript segments."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1)
    quantity: float | int | str | None = None
    unit: str | None = None
    preparation: str | None = None
    confidence: ConfidenceLevel
    source_segment_ids: list[int] = Field(..., min_length=1)
    needs_verification: bool
    attestation_type: AttestationType | None = None


class RecipeInstruction(BaseModel):
    """Ordered cooking instruction step traceable to transcript segments."""

    model_config = ConfigDict(extra="forbid")

    step_number: int = Field(..., ge=1)
    instruction: str = Field(..., min_length=1)
    start_timestamp: float | None = None
    end_timestamp: float | None = None
    ingredients_used: list[str]
    confidence: ConfidenceLevel
    source_segment_ids: list[int] = Field(..., min_length=1)
    needs_verification: bool
    attestation_type: AttestationType | None = None


class VisualCheckpoint(BaseModel):
    """Candidate visual checkpoint derived from spoken cooking actions."""

    model_config = ConfigDict(extra="forbid")

    description: str = Field(..., min_length=1)
    timestamp: float | str | None = None
    needs_visual_verification: bool


class UncertainInformationItem(BaseModel):
    """Ambiguous or unverified detail preserved rather than guessed."""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(..., min_length=1)
    raw_evidence: str = Field(..., min_length=1)
    possible_interpretations: list[str] = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)

    @field_validator("possible_interpretations")
    @classmethod
    def validate_non_empty_interpretations(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if item and item.strip()]
        if not cleaned:
            raise ValueError("possible_interpretations must contain at least one non-empty value.")
        return cleaned


class RecipeDraft(BaseModel):
    """Validated structured recipe draft extracted from a corrected transcript."""

    model_config = ConfigDict(extra="forbid")

    recipe_title: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    servings: str | int | float | None = None
    preparation_time_minutes: float | int | None = None
    cooking_time_minutes: float | int | None = None
    ingredients: list[RecipeIngredient]
    instructions: list[RecipeInstruction]
    visual_checkpoints: list[VisualCheckpoint]
    missing_information: list[str]
    uncertain_information: list[UncertainInformationItem]
    completeness_status: CompletenessStatus
    verification_status: VerificationStatus
    source_scope_note: str | None = None
    spoken_only_not_added: list[str] = Field(default_factory=list)
    visually_displayed_only_notes: list[str] = Field(default_factory=list)
