from __future__ import annotations

import math
import re
import unicodedata
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ObservationType = Literal[
    "ingredient",
    "action",
    "utensil",
    "cooking_state",
    "text_overlay",
]
ConfidenceLevel = Literal["high", "medium", "low"]
EvidenceSource = Literal["visual_object", "text_overlay"]

_QUALITATIVE_QUANTITY_EXPRESSIONS = {
    # English qualitative cooking amounts
    "to taste",
    "as per taste",
    "per taste",
    "according to taste",
    "for taste",
    "as needed",
    "as required",
    "as per need",
    "as per requirement",
    "needed",
    "required",
    "a pinch",
    "pinch",
    "pinch of",
    "some",
    "a few",
    "few",
    "a little",
    "little",
    "a bit",
    "a little bit",
    "little bit",
    "handful",
    "a handful",
    "handful of",
    "bowl full",
    "a bowl full",
    "a bowl",
    "a small bowl",
    "small bowl",
    "a small ball",
    "small ball",
    "a ball",
    "medium ball",
    "a medium ball",
    "splash",
    "a splash",
    "dash",
    "a dash",
    "drizzle",
    "a drizzle",
    "drop",
    "drops",
    "a few drops",
    "few drops",
    "to coat",
    "for frying",
    "for deep frying",
    "for shallow frying",
    "for garnish",
    "for garnishing",
    "for tempering",
    "for tadka",
    "for boiling",
    "enough to cover",
    "enough",
    # Hindi (Devanagari)
    "स्वादानुसार",
    "स्वाद अनुसार",
    "स्वाद के अनुसार",
    "टेस्ट के अनुसार",
    "जरूरत अनुसार",
    "जरूरत के अनुसार",
    "ज़रूरत अनुसार",
    "ज़रूरत के अनुसार",
    "आवश्यकतानुसार",
    "आवश्यकता अनुसार",
    "आवश्यकता के अनुसार",
    "चुटकी भर",
    "चुटकीभर",
    "एक चुटकी",
    "चुटकी",
    "थोड़ा",
    "थोड़ा सा",
    "थोड़ी",
    "थोड़ी सी",
    "थोड़े",
    "थोड़े से",
    "कम",
    "कुछ",
    "मुट्ठी भर",
    "एक मुट्ठी",
    "मुट्ठी",
    "तलने के लिए",
    "गार्निश के लिए",
    "तड़के के लिए",
    "सजाने के लिए",
    # Hinglish (Romanized)
    "swad anusar",
    "swadanusar",
    "swad ke anusar",
    "swad ke hisab se",
    "swad hisab se",
    "taste anusar",
    "taste ke anusar",
    "taste ke hisab se",
    "zaroorat ke anusar",
    "zarurat ke anusar",
    "jarurat ke anusar",
    "jaroorat ke anusar",
    "zaroorat anusar",
    "zarurat anusar",
    "jarurat anusar",
    "jaroorat anusar",
    "zaroorat ke hisab se",
    "zarurat ke hisab se",
    "jarurat ke hisab se",
    "hisab se",
    "apne hisab se",
    "chutki bhar",
    "chutkibhar",
    "chutki",
    "ek chutki",
    "thoda",
    "thoda sa",
    "thodi",
    "thodi si",
    "thode",
    "thode se",
    "kuch",
    "mutthi bhar",
    "ek mutthi",
    "mutthi",
}

_DISALLOWED_PLACEHOLDER_STRINGS = {
    "unknown",
    "unclear",
    "n/a",
    "na",
    "none",
    "null",
    "lots",
    "many",
    "several",
}


def _normalize_qualitative_lookup(text: str) -> str:
    nfkc = unicodedata.normalize("NFKC", text).strip().lower()
    cleaned = re.sub(r"[-–—.,;:!()\[\]\"']+", " ", nfkc)
    return re.sub(r"\s+", " ", cleaned).strip()


def extract_qualitative_quantity_note(value: object) -> str | None:
    """Return preserved qualitative text when value is a recognized qualitative cooking expression."""
    if not isinstance(value, str):
        return None
    trimmed = unicodedata.normalize("NFKC", value).strip()
    if not trimmed or any(ch.isdigit() for ch in trimmed):
        return None

    normalized = _normalize_qualitative_lookup(trimmed)
    if normalized in _QUALITATIVE_QUANTITY_EXPRESSIONS:
        return trimmed

    # Handle bilingual qualitative strings such as "to taste / स्वादानुसार".
    parts = [part.strip() for part in re.split(r"[/|]", trimmed) if part.strip()]
    if len(parts) > 1 and all(_normalize_qualitative_lookup(p) in _QUALITATIVE_QUANTITY_EXPRESSIONS for p in parts):
        return trimmed
    return None

_MEASUREMENT_UNITS_REQUIRING_OVERLAY = {
    "tbs",
    "tbsp",
    "tablespoon",
    "tablespoons",
    "tsp",
    "teaspoon",
    "teaspoons",
    "cup",
    "cups",
    "ml",
    "milliliter",
    "milliliters",
    "l",
    "liter",
    "liters",
    "litre",
    "litres",
    "g",
    "gm",
    "gram",
    "grams",
    "kg",
    "kilogram",
    "kilograms",
    "oz",
    "ounce",
    "ounces",
    "lb",
    "lbs",
    "pound",
    "pounds",
    "bowl",
    "bowls",
    "katori",
    "handful",
    "pinch",
    "drop",
    "drops",
    "splash",
    "baton",
    "inch",
    "inches",
}

_NON_INGREDIENT_OBSERVATION_TYPES = {"utensil", "cooking_state", "action"}


class EvidenceReference(BaseModel):
    """Distinct supporting evidence source inside a consolidated observation."""

    model_config = ConfigDict(extra="forbid")

    source: EvidenceSource
    description: str = Field(..., min_length=1)
    visible_text: str | None = None

    @field_validator("description")
    @classmethod
    def validate_description_non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Evidence description must not be blank.")
        return stripped

    @field_validator("visible_text", mode="before")
    @classmethod
    def normalize_visible_text(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value

    @model_validator(mode="after")
    def validate_source_consistency(self) -> EvidenceReference:
        if self.source == "text_overlay" and not self.visible_text:
            raise ValueError("text_overlay evidence reference requires non-empty visible_text.")
        if self.source == "visual_object" and self.visible_text is not None:
            raise ValueError("visual_object evidence reference must not set visible_text.")
        return self


class VisualObservation(BaseModel):
    """Single grounded visual observation tied strictly to one extracted video frame."""

    model_config = ConfigDict(extra="forbid")

    frame_id: str = Field(..., min_length=1)
    timestamp_seconds: float = Field(..., ge=0)
    observation_type: ObservationType
    description: str = Field(..., min_length=1)
    ingredient_name: str | None = None
    quantity: float | int | str | None = None
    unit: str | None = None
    quantity_note: str | None = None
    visible_text: str | None = None
    confidence: ConfidenceLevel
    evidence_source: EvidenceSource
    evidence_sources: list[EvidenceSource] = Field(default_factory=list)
    evidence_references: list[EvidenceReference] = Field(default_factory=list)
    needs_verification: bool

    @model_validator(mode="before")
    @classmethod
    def normalize_qualitative_quantity_fields(cls, raw: object) -> object:
        if not isinstance(raw, dict):
            return raw

        data: dict[str, Any] = dict(raw)
        raw_qty = data.get("quantity")
        raw_unit = data.get("unit")
        existing_note = data.get("quantity_note")
        note_clean = existing_note.strip() if isinstance(existing_note, str) and existing_note.strip() else None

        def _append_note(addition: str) -> str:
            if not note_clean:
                return addition
            if addition.lower() in note_clean.lower():
                return note_clean
            return f"{note_clean}; {addition}"

        qualitative_qty = extract_qualitative_quantity_note(raw_qty)
        if qualitative_qty is not None:
            data["quantity"] = None
            data["quantity_note"] = _append_note(qualitative_qty)
            # Clear unit only if it merely duplicates/restates a qualitative phrase (keep explicit units like 'tbsp').
            if extract_qualitative_quantity_note(raw_unit) is not None:
                data["unit"] = None
            return data

        # If numeric quantity is absent and Gemini put a qualitative phrase in `unit`, preserve it as quantity_note.
        if raw_qty is None:
            qualitative_unit = extract_qualitative_quantity_note(raw_unit)
            if qualitative_unit is not None:
                data["unit"] = None
                data["quantity_note"] = _append_note(qualitative_unit)

        return data

    @field_validator("frame_id", "description")
    @classmethod
    def validate_non_blank_required_strings(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field must not be blank.")
        return stripped

    @field_validator("ingredient_name", "unit", "quantity_note", "visible_text", mode="before")
    @classmethod
    def normalize_optional_strings(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value

    @field_validator("quantity", mode="before")
    @classmethod
    def validate_quantity(cls, value: object) -> float | int | str | None:
        if value is None:
            return None

        if isinstance(value, bool):
            raise ValueError("quantity must be a positive number or valid measurement string, not a boolean.")

        if isinstance(value, (int, float)):
            if not math.isfinite(float(value)) or float(value) <= 0:
                raise ValueError(f"quantity must be positive and finite, got {value}.")
            return value

        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("quantity string must not be empty or whitespace; use null instead.")
            if _normalize_qualitative_lookup(stripped) in _DISALLOWED_PLACEHOLDER_STRINGS:
                raise ValueError(
                    f"Vague quantity '{stripped}' is not allowed; use null and flag uncertainty instead."
                )
            try:
                numeric = float(stripped)
                if not math.isfinite(numeric) or numeric <= 0:
                    raise ValueError(f"Numeric quantity string must be positive, got '{stripped}'.")
            except ValueError as exc:
                if "Numeric quantity string" in str(exc):
                    raise
                if not any(ch.isdigit() for ch in stripped):
                    raise ValueError(
                        f"quantity string '{stripped}' must contain digits or be null."
                    ) from exc
            return stripped

        raise ValueError(f"Unsupported quantity type: {type(value).__name__}")

    @model_validator(mode="after")
    def validate_evidence_and_overlay_consistency(self) -> VisualObservation:
        if not math.isfinite(self.timestamp_seconds):
            raise ValueError("timestamp_seconds must be finite.")

        if self.observation_type in _NON_INGREDIENT_OBSERVATION_TYPES and (
            self.quantity is not None or self.unit is not None or self.quantity_note is not None
        ):
            raise ValueError(
                f"observation_type='{self.observation_type}' must not contain quantity, unit, or quantity_note."
            )

        if self.observation_type == "text_overlay" and self.evidence_source != "text_overlay":
            raise ValueError("observation_type='text_overlay' requires evidence_source='text_overlay'.")

        merged_sources: list[EvidenceSource] = []
        for src in [self.evidence_source, *self.evidence_sources, *(ref.source for ref in self.evidence_references)]:
            if src not in merged_sources:
                merged_sources.append(src)
        self.evidence_sources = merged_sources

        has_overlay_evidence = "text_overlay" in self.evidence_sources

        if has_overlay_evidence and not self.visible_text:
            raise ValueError("text_overlay evidence requires non-empty visible_text.")

        if not has_overlay_evidence and self.visible_text is not None:
            raise ValueError(
                "evidence_source='visual_object' must not set visible_text; create a text_overlay observation instead."
            )

        if not has_overlay_evidence:
            unit_lower = (self.unit or "").strip().lower()
            if unit_lower in _MEASUREMENT_UNITS_REQUIRING_OVERLAY:
                raise ValueError(
                    f"Measurement unit '{self.unit}' cannot be inferred from visual_object alone without a text_overlay."
                )

        if self.confidence == "low" and not self.needs_verification:
            raise ValueError("Low-confidence observations must set needs_verification=true.")

        return self


class UnresolvedVisualObservation(BaseModel):
    """Ambiguous, blurry, or illegible visual detail retained without guessing."""

    model_config = ConfigDict(extra="forbid")

    frame_id: str = Field(..., min_length=1)
    timestamp_seconds: float = Field(..., ge=0)
    description: str = Field(..., min_length=1)
    visible_text: str | None = None
    possible_interpretations: list[str] = Field(default_factory=list)
    reason: str = Field(..., min_length=1)
    confidence: ConfidenceLevel = "low"
    needs_verification: bool = True

    @field_validator("possible_interpretations")
    @classmethod
    def clean_interpretations(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item and item.strip()]

    @model_validator(mode="after")
    def enforce_verification_flag(self) -> UnresolvedVisualObservation:
        if not self.needs_verification:
            raise ValueError("Unresolved observations must always have needs_verification=true.")
        return self


class BatchVisualAnalysisResponse(BaseModel):
    """Strict schema expected from Gemini JSON response for a single batch of frames."""

    model_config = ConfigDict(extra="forbid")

    observations: list[VisualObservation]
    unresolved_observations: list[UnresolvedVisualObservation] = Field(default_factory=list)


class SkippedFrameInfo(BaseModel):
    """Audit entry recording a consecutive frame skipped due to visual redundancy."""

    model_config = ConfigDict(extra="forbid")

    frame_id: str = Field(..., min_length=1)
    timestamp_seconds: float = Field(..., ge=0)
    similar_to_frame_id: str = Field(..., min_length=1)
    similar_to_timestamp_seconds: float = Field(..., ge=0)
    mean_abs_diff: float = Field(..., ge=0)
    max_block_diff: float = Field(..., ge=0)
    reason: str = Field(..., min_length=1)


class GeminiUsageMetadata(BaseModel):
    """Aggregated Gemini API token and request usage metrics."""

    model_config = ConfigDict(extra="forbid")

    requests_made: int = Field(default=0, ge=0)
    prompt_token_count: int = Field(default=0, ge=0)
    candidates_token_count: int = Field(default=0, ge=0)
    thoughts_token_count: int = Field(default=0, ge=0)
    total_token_count: int = Field(default=0, ge=0)


class VisualAnalysisResult(BaseModel):
    """Top-level persisted JSON result for Milestone 8 visual frame analysis."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(..., min_length=1)
    frames_prefix: str = Field(..., min_length=1)
    extraction_start_seconds: float = Field(..., ge=0)
    extraction_end_seconds: float = Field(..., ge=0)
    total_manifest_frames: int = Field(..., ge=0)
    analyzed_frame_count: int = Field(..., ge=0)
    skipped_redundant_frames: list[SkippedFrameInfo] = Field(default_factory=list)
    filtered_irrelevant_count: int = Field(default=0, ge=0)
    consolidated_duplicate_count: int = Field(default=0, ge=0)
    observations: list[VisualObservation]
    unresolved_observations: list[UnresolvedVisualObservation]
    model_used: str = Field(..., min_length=1)
    media_resolution: str | None = None
    thinking_level: str | None = None
    processing_time_seconds: float | None = None
    api_usage: GeminiUsageMetadata = Field(default_factory=GeminiUsageMetadata)
