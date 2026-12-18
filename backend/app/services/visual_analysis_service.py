from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.schemas.frames import ExtractedFrameEntry, FramesManifest
from app.schemas.visual_analysis import (
    BatchVisualAnalysisResponse,
    ConfidenceLevel,
    EvidenceReference,
    EvidenceSource,
    GeminiUsageMetadata,
    SkippedFrameInfo,
    UnresolvedVisualObservation,
    VisualAnalysisResult,
    VisualObservation,
)
from app.services.frame_extraction_service import (
    FrameExtractionService,
    format_frame_filename,
)
from app.services.ingredient_normalization import normalize_ingredient_key
from app.services.recipe_extraction_service import (
    _strip_optional_markdown_fences,
    load_gemini_credentials,
)
from app.services.s3_service import S3Service, get_s3_service

logger = logging.getLogger(__name__)

MAX_MALFORMED_RETRIES = 2
DEFAULT_BATCH_SIZE = 3
DEFAULT_MEDIA_RESOLUTION = "MEDIA_RESOLUTION_MEDIUM"
DEFAULT_THINKING_LEVEL = "low"
DEFAULT_INTER_BATCH_DELAY_SECONDS = 2.5
DEFAULT_MEAN_ABS_DIFF_THRESHOLD = 5.0
DEFAULT_MAX_BLOCK_DIFF_THRESHOLD = 14.0
_COMPARE_WIDTH = 64
_COMPARE_HEIGHT = 36
_UNSUPPORTED_VISION_MODEL_TOKENS = ("embedding", "aqa", "imagen", "veo", "tts")

_WATERMARK_TOKENS = (
    "nishamadhulika",
    "watermark",
    "channel logo",
    "website logo",
    "subscribe",
)
_PRESENTER_OR_BACKGROUND_PATTERNS = (
    "speaking to the camera",
    "continues speaking to the camera",
    "continues to speak to the camera",
    "woman in a red shirt",
    "presenter speaking",
    "jars on the top shelf",
    "ceramic jar on the shelf",
    "shelf in the background",
)
_AMBIGUOUS_SPICE_OR_POWDER_TOKENS = (
    "cumin",
    "jeera",
    "caraway",
    "shahi jeera",
    "mustard",
    "rai",
    "peppercorn",
    "black pepper",
    "kali mirch",
    "fennel",
    "saunf",
    "fenugreek",
    "methi",
    "coriander powder",
    "dhania powder",
    "garam masala",
    "turmeric",
    "haldi",
    "chili powder",
    "chilli powder",
    "spice powder",
    "spices powder",
    "masala",
    "ajwain",
    "hing",
    "asafoetida",
)
_CONFIDENCE_RANK: dict[ConfidenceLevel, int] = {"low": 0, "medium": 1, "high": 2}


class MissingFrameError(FileNotFoundError):
    """Raised when an expected manifest frame file is missing or empty."""


class UnsupportedVisionModelError(RuntimeError):
    """Raised when the configured Gemini model is known not to support image input."""


@dataclass(frozen=True)
class FrameAsset:
    """Manifest metadata paired with its temporary local JPEG path."""

    entry: ExtractedFrameEntry
    local_path: Path


@dataclass(frozen=True)
class MultimodalGenerationResult:
    """Raw Gemini multimodal response text along with optional usage metadata."""

    raw_text: str
    usage: GeminiUsageMetadata | None = None


@dataclass(frozen=True)
class IncrementalVisualAnalysisSummary:
    """Combined full result plus exact telemetry from the incremental remaining-video run."""

    merged_result: VisualAnalysisResult
    remaining_result: VisualAnalysisResult
    expected_total_frames: int
    reused_frames_count: int
    new_frames_count: int


VisionModelCaller = Callable[[str, list[dict[str, Any]]], MultimodalGenerationResult | str]
FrameComparator = Callable[[Path, Path], tuple[float, float]]


VISUAL_ANALYSIS_SYSTEM_INSTRUCTION = """You are a grounded Indian cooking frame analyst. Inspect ONLY visible pixels per frame and output strict JSON.

IGNORE (do NOT emit observations or unresolved items for):
- Presenter talking to camera without active cooking prep.
- Background kitchen shelves, decorative jars, or unrelated objects.
- Website watermarks, channel logos, or URLs (e.g., '.com').
- Exact repeats of an unchanged state already seen in the immediately preceding frame of this batch.

PRIORITIZE:
- Active ingredients, visible ingredient/quantity labels, ingredient prep, cooking actions, utensils in active use, and cooking-state transitions.

RULES:
1. Never invent ingredients or use dish titles / external recipe knowledge as proof.
2. Evidence rules:
   - Physical objects/actions/states: evidence_source='visual_object', visible_text=null.
   - On-screen ingredient cards: evidence_source='text_overlay', copy exact Hindi/English lines to visible_text.
   - Same frame + same ingredient with BOTH overlay and bowl/object: emit ONE consolidated 'ingredient' observation (evidence_source='text_overlay', evidence_sources=['text_overlay','visual_object']) with combined description and exact visible_text.
3. Quantities:
   - ONLY 'ingredient' or 'text_overlay' may have quantity/unit/quantity_note; 'utensil', 'action', 'cooking_state' MUST have quantity=null, unit=null, quantity_note=null.
   - Use numeric values (or digit strings from overlays like '1/2') in quantity; put qualitative amounts (e.g. 'to taste', 'as needed', 'a pinch', 'some', 'a little', 'स्वाद अनुसार') in quantity_note with quantity=null (never invent numbers).
   - Never guess weights/volumes/tbsp/tsp/cups from bowl/spoon size without a text_overlay.
4. Uncertainty & spices:
   - Visually ambiguous small seeds/spices/powders (e.g., cumin/caraway/mustard seeds, peppercorns, spice powders) WITHOUT a text_overlay MUST go in unresolved_observations (confidence='low', needs_verification=true), NOT high-confidence observations.
   - Put blurry/illegible/ambiguous items in unresolved_observations.
5. Preserve exact frame_id and timestamp_seconds from each frame header. Never claim unseen actions or durations between frames.
Return ONLY valid JSON."""


def validate_vision_model_name(model_name: str) -> None:
    """Reject empty or clearly non-multimodal model identifiers before calling Gemini."""
    cleaned = model_name.strip().lower()
    if not cleaned:
        raise UnsupportedVisionModelError("Gemini model name cannot be empty.")
    if any(token in cleaned for token in _UNSUPPORTED_VISION_MODEL_TOKENS):
        raise UnsupportedVisionModelError(
            f"Configured model '{model_name}' does not support multimodal frame analysis."
        )


def _decode_gray_thumbnail(frame_path: Path) -> bytes | None:
    """Decode a JPEG into a 64x36 8-bit grayscale buffer via FFmpeg for cheap diff checks."""
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(frame_path),
        "-vf",
        f"scale={_COMPARE_WIDTH}:{_COMPARE_HEIGHT},format=gray",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=10, check=False)
    except Exception:
        return None

    expected_len = _COMPARE_WIDTH * _COMPARE_HEIGHT
    if proc.returncode != 0 or len(proc.stdout) != expected_len:
        return None
    return proc.stdout


def compare_frames_ffmpeg(
    path_a: Path,
    path_b: Path,
    *,
    gray_cache: dict[Path, bytes | None] | None = None,
) -> tuple[float, float]:
    """Compute (global mean_abs_diff, max 4x4-block mean_abs_diff) between two frames."""
    bytes_a = path_a.read_bytes()
    bytes_b = path_b.read_bytes()
    if hashlib.sha256(bytes_a).digest() == hashlib.sha256(bytes_b).digest():
        return 0.0, 0.0

    cache = gray_cache if gray_cache is not None else {}
    if path_a not in cache:
        cache[path_a] = _decode_gray_thumbnail(path_a)
    if path_b not in cache:
        cache[path_b] = _decode_gray_thumbnail(path_b)

    gray_a = cache[path_a]
    gray_b = cache[path_b]
    if gray_a is None or gray_b is None:
        return 255.0, 255.0

    total_diff = 0
    block_sums = [[0 for _ in range(4)] for _ in range(4)]
    block_w = _COMPARE_WIDTH // 4
    block_h = _COMPARE_HEIGHT // 4

    for y in range(_COMPARE_HEIGHT):
        row_offset = y * _COMPARE_WIDTH
        by = min(y // block_h, 3)
        for x in range(_COMPARE_WIDTH):
            diff = abs(gray_a[row_offset + x] - gray_b[row_offset + x])
            total_diff += diff
            bx = min(x // block_w, 3)
            block_sums[by][bx] += diff

    global_mad = total_diff / (_COMPARE_WIDTH * _COMPARE_HEIGHT)
    block_pixels = block_w * block_h
    max_block_mad = max(
        block_sums[by][bx] / block_pixels for by in range(4) for bx in range(4)
    )
    return round(global_mad, 3), round(max_block_mad, 3)


def filter_redundant_consecutive_frames(
    assets: list[FrameAsset],
    *,
    mean_abs_diff_threshold: float = DEFAULT_MEAN_ABS_DIFF_THRESHOLD,
    max_block_diff_threshold: float = DEFAULT_MAX_BLOCK_DIFF_THRESHOLD,
    comparator: FrameComparator | None = None,
) -> tuple[list[FrameAsset], list[SkippedFrameInfo]]:
    """Keep state-changing keyframes and skip visually near-identical consecutive frames."""
    if not assets:
        return [], []

    if mean_abs_diff_threshold <= 0 and max_block_diff_threshold <= 0:
        return list(assets), []

    gray_cache: dict[Path, bytes | None] = {}
    compare_fn = comparator or (
        lambda a, b: compare_frames_ffmpeg(a, b, gray_cache=gray_cache)
    )

    selected: list[FrameAsset] = [assets[0]]
    skipped: list[SkippedFrameInfo] = []

    for candidate in assets[1:]:
        reference = selected[-1]
        mean_diff, block_diff = compare_fn(reference.local_path, candidate.local_path)
        if mean_diff <= mean_abs_diff_threshold and block_diff <= max_block_diff_threshold:
            skipped.append(
                SkippedFrameInfo(
                    frame_id=candidate.entry.frame_id,
                    timestamp_seconds=candidate.entry.timestamp_seconds,
                    similar_to_frame_id=reference.entry.frame_id,
                    similar_to_timestamp_seconds=reference.entry.timestamp_seconds,
                    mean_abs_diff=mean_diff,
                    max_block_diff=block_diff,
                    reason=(
                        f"Consecutive frame visually similar to {reference.entry.frame_id} "
                        f"(mean_abs_diff={mean_diff}, max_block_diff={block_diff})."
                    ),
                )
            )
            continue
        selected.append(candidate)

    return selected, skipped


def build_batch_prompt_parts(
    batch_assets: list[FrameAsset],
    *,
    retry_feedback: str | None = None,
) -> list[dict[str, Any]]:
    """Build compact interleaved Gemini parts pairing each JPEG with exact frame_id and timestamp."""
    frame_lines = ", ".join(
        f"{a.entry.frame_id}={a.entry.timestamp_seconds}s" for a in batch_assets
    )
    parts: list[dict[str, Any]] = [{"text": f"Frames in batch: {frame_lines}"}]

    for asset in batch_assets:
        if not asset.local_path.exists() or asset.local_path.stat().st_size <= 0:
            raise MissingFrameError(f"Frame file missing or empty: {asset.local_path.name}")
        encoded = base64.b64encode(asset.local_path.read_bytes()).decode("ascii")
        parts.append(
            {
                "text": (
                    f"FRAME frame_id={asset.entry.frame_id} "
                    f"timestamp_seconds={asset.entry.timestamp_seconds}"
                )
            }
        )
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": encoded}})

    closing_text = (
        "Return ONE top-level JSON object (NOT a JSON list) with exactly two keys:\n"
        '{"observations": [{"frame_id": "string", "timestamp_seconds": 0.0, '
        '"observation_type": "ingredient|action|utensil|cooking_state|text_overlay", '
        '"description": "string", "ingredient_name": "string|null", '
        '"quantity": "number|string|null", "unit": "string|null", '
        '"quantity_note": "string|null", '
        '"visible_text": "string|null", "confidence": "high|medium|low", '
        '"evidence_source": "visual_object|text_overlay", '
        '"needs_verification": false}], '
        '"unresolved_observations": [{"frame_id": "string", "timestamp_seconds": 0.0, '
        '"description": "string", "visible_text": "string|null", '
        '"possible_interpretations": ["string"], "reason": "string", '
        '"confidence": "low", "needs_verification": true}]}.'
    )
    if retry_feedback:
        closing_text += (
            f"\nPREVIOUS RESPONSE INVALID ({retry_feedback}). You MUST return ONE top-level "
            "JSON object with keys `observations` and `unresolved_observations`, preserving "
            "exact batch frame_ids/timestamps and utensil-quantity rules."
        )
    parts.append({"text": closing_text})
    return parts


_TRANSIENT_HTTP_STATUS_CODES = {429, 500, 502, 503, 504}
_TRANSIENT_RETRY_DELAYS_SECONDS = (5.0, 10.0, 20.0, 30.0)


def call_gemini_vision_api(
    *,
    api_key: str,
    model_name: str,
    system_instruction: str,
    user_parts: list[dict[str, Any]],
    media_resolution: str | None = DEFAULT_MEDIA_RESOLUTION,
    thinking_level: str | None = DEFAULT_THINKING_LEVEL,
    timeout_seconds: float = 180.0,
) -> MultimodalGenerationResult:
    """Invoke Gemini REST generateContent with multimodal inlineData images and JSON mode."""
    validate_vision_model_name(model_name)

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:generateContent"
    )
    generation_config: dict[str, Any] = {
        "temperature": 0.1,
        "responseMimeType": "application/json",
    }
    if media_resolution:
        generation_config["mediaResolution"] = media_resolution
    if thinking_level:
        generation_config["thinkingConfig"] = {"thinkingLevel": thinking_level}

    body = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": user_parts}],
        "generationConfig": generation_config,
    }

    response: httpx.Response | None = None
    with httpx.Client(timeout=timeout_seconds) as client:
        for attempt in range(len(_TRANSIENT_RETRY_DELAYS_SECONDS) + 1):
            response = client.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key,
                },
                json=body,
            )
            if response.status_code == 200:
                break
            if response.status_code == 429 and (
                "PerDay" in response.text or "per day limit exceeded" in response.text.lower()
            ):
                break
            if (
                response.status_code in _TRANSIENT_HTTP_STATUS_CODES
                and attempt < len(_TRANSIENT_RETRY_DELAYS_SECONDS)
            ):
                delay = _TRANSIENT_RETRY_DELAYS_SECONDS[attempt]
                logger.warning(
                    "Gemini API transient HTTP %s; retrying in %.1fs.",
                    response.status_code,
                    delay,
                )
                time.sleep(delay)
                continue
            break

    assert response is not None
    if response.status_code != 200:
        raise RuntimeError(
            f"Gemini API returned HTTP {response.status_code}: {response.text[:600]}"
        )

    payload = response.json()
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise RuntimeError("Gemini API returned no candidates.")

    parts = candidates[0].get("content", {}).get("parts", [])
    if not isinstance(parts, list) or not parts or "text" not in parts[0]:
        raise RuntimeError("Gemini API returned an unexpected candidate payload.")

    raw_usage = payload.get("usageMetadata") or {}
    usage = GeminiUsageMetadata(
        requests_made=1,
        prompt_token_count=int(raw_usage.get("promptTokenCount") or 0),
        candidates_token_count=int(raw_usage.get("candidatesTokenCount") or 0),
        thoughts_token_count=int(raw_usage.get("thoughtsTokenCount") or 0),
        total_token_count=int(raw_usage.get("totalTokenCount") or 0),
    )

    return MultimodalGenerationResult(raw_text=str(parts[0]["text"]), usage=usage)


def canonical_ingredient_key(name: str | None) -> str:
    """Normalize an ingredient string purely for same-timestamp deduplication matching."""
    return normalize_ingredient_key(name)


def is_irrelevant_observation(obs: VisualObservation) -> bool:
    """Detect website watermarks, presenter chatter, or decorative background items."""
    text_blob = " ".join(
        part
        for part in (obs.description, obs.visible_text or "", obs.ingredient_name or "")
        if part
    ).lower()

    if obs.observation_type == "text_overlay" and any(
        tok in text_blob for tok in _WATERMARK_TOKENS
    ):
        return True

    if obs.observation_type == "text_overlay" and re.search(
        r"\b[a-z0-9-]+\.(com|in|org|net)\b", (obs.visible_text or "").lower()
    ) and not obs.ingredient_name:
        return True

    if not obs.ingredient_name and any(pat in text_blob for pat in _PRESENTER_OR_BACKGROUND_PATTERNS):
        return True

    return False


def is_irrelevant_unresolved(item: UnresolvedVisualObservation) -> bool:
    """Filter non-cooking background shelf/decor clutter from unresolved_observations."""
    blob = " ".join([item.description, item.reason, item.visible_text or ""]).lower()
    return any(
        pat in blob
        for pat in (
            "top shelf",
            "on the shelf",
            "ceramic jar",
            "glass jars on",
            "nishamadhulika",
            "watermark",
        )
    )


def _build_evidence_references(obs: VisualObservation) -> list[EvidenceReference]:
    if obs.evidence_references:
        return list(obs.evidence_references)
    if obs.evidence_source == "text_overlay" and "visual_object" in obs.evidence_sources:
        return [
            EvidenceReference(
                source="text_overlay",
                description=obs.description,
                visible_text=obs.visible_text,
            ),
            EvidenceReference(
                source="visual_object",
                description=obs.description,
                visible_text=None,
            ),
        ]
    return [
        EvidenceReference(
            source=obs.evidence_source,
            description=obs.description,
            visible_text=obs.visible_text if obs.evidence_source == "text_overlay" else None,
        )
    ]


def _merge_observation_group(group: list[VisualObservation]) -> VisualObservation:
    """Consolidate same-frame, same-ingredient observations into one observation with evidence_references."""
    if len(group) == 1:
        single = group[0]
        refs = _build_evidence_references(single)
        return single.model_copy(update={"evidence_references": refs})

    overlay_items = [o for o in group if "text_overlay" in o.evidence_sources]
    visual_items = [o for o in group if o.evidence_source == "visual_object"]
    primary = overlay_items[0] if overlay_items else group[0]

    refs: list[EvidenceReference] = []
    seen_ref_keys: set[tuple[str, str, str | None]] = set()
    for item in [*overlay_items, *visual_items, *group]:
        for ref in _build_evidence_references(item):
            key = (ref.source, ref.description.lower(), ref.visible_text)
            if key not in seen_ref_keys:
                seen_ref_keys.add(key)
                refs.append(ref)

    sources: list[EvidenceSource] = []
    for ref in refs:
        if ref.source not in sources:
            sources.append(ref.source)

    # Combine unique concise descriptions without duplicating identical text.
    unique_descs: list[str] = []
    for item in [*visual_items, *overlay_items]:
        desc = item.description.strip().rstrip(".")
        if desc and all(desc.lower() not in existing.lower() for existing in unique_descs):
            unique_descs.append(desc)
    combined_description = "; ".join(unique_descs) + "." if unique_descs else primary.description

    ingredient_name = next(
        (o.ingredient_name for o in [*overlay_items, *group] if o.ingredient_name),
        None,
    )
    quantity = next((o.quantity for o in [*overlay_items, *group] if o.quantity is not None), None)
    unit = next((o.unit for o in [*overlay_items, *group] if o.unit), None)
    quantity_note = next((o.quantity_note for o in [*overlay_items, *group] if o.quantity_note), None)
    visible_text = next((o.visible_text for o in overlay_items if o.visible_text), None)

    lowest_conf = min(group, key=lambda o: _CONFIDENCE_RANK[o.confidence]).confidence
    # Explicit overlay text + visible ingredient reinforces high confidence unless flagged low.
    if overlay_items and visual_items and all(o.confidence != "low" for o in group):
        final_confidence: ConfidenceLevel = "high"
    else:
        final_confidence = lowest_conf

    primary_source: EvidenceSource = "text_overlay" if overlay_items else "visual_object"
    return VisualObservation(
        frame_id=primary.frame_id,
        timestamp_seconds=primary.timestamp_seconds,
        observation_type="ingredient",
        description=combined_description,
        ingredient_name=ingredient_name,
        quantity=quantity,
        unit=unit,
        quantity_note=quantity_note,
        visible_text=visible_text,
        confidence=final_confidence,
        evidence_source=primary_source,
        evidence_sources=sources,
        evidence_references=refs,
        needs_verification=any(o.needs_verification for o in group) or final_confidence == "low",
    )


def consolidate_frame_observations(
    observations: list[VisualObservation],
) -> tuple[list[VisualObservation], int]:
    """Deduplicate observations for the same ingredient within the same frame/timestamp only."""
    # Never merge across different frame_ids / timestamps.
    by_frame: dict[str, list[VisualObservation]] = {}
    frame_order: list[str] = []
    for obs in observations:
        if obs.frame_id not in by_frame:
            by_frame[obs.frame_id] = []
            frame_order.append(obs.frame_id)
        by_frame[obs.frame_id].append(obs)

    consolidated: list[VisualObservation] = []
    duplicate_count = 0

    for frame_id in frame_order:
        frame_obs = by_frame[frame_id]
        ingredient_buckets: dict[str, list[VisualObservation]] = {}
        passthrough: list[VisualObservation] = []

        # Identify which ingredients have an overlay or ingredient observation in this frame.
        frame_ing_keys = {
            canonical_ingredient_key(o.ingredient_name)
            for o in frame_obs
            if o.ingredient_name and o.observation_type in {"ingredient", "text_overlay"}
        }

        for obs in frame_obs:
            key = canonical_ingredient_key(obs.ingredient_name)
            should_bucket = bool(key) and (
                obs.observation_type in {"ingredient", "text_overlay"}
                or (obs.observation_type == "utensil" and key in frame_ing_keys)
            )
            if should_bucket:
                ingredient_buckets.setdefault(key, []).append(obs)
            else:
                passthrough.append(obs)

        seen_bucket_keys: set[str] = set()
        seen_passthrough: set[tuple[str, str]] = set()
        for obs in frame_obs:
            key = canonical_ingredient_key(obs.ingredient_name)
            should_bucket = bool(key) and (
                obs.observation_type in {"ingredient", "text_overlay"}
                or (obs.observation_type == "utensil" and key in frame_ing_keys)
            )
            if should_bucket:
                if key in seen_bucket_keys:
                    continue
                seen_bucket_keys.add(key)
                group = ingredient_buckets[key]
                duplicate_count += max(0, len(group) - 1)
                consolidated.append(_merge_observation_group(group))
            else:
                pt_key = (obs.observation_type, obs.description.lower())
                if pt_key in seen_passthrough:
                    duplicate_count += 1
                    continue
                seen_passthrough.add(pt_key)
                consolidated.append(_merge_observation_group([obs]))

    return consolidated, duplicate_count


def _is_ambiguous_unlabeled_spice(obs: VisualObservation) -> bool:
    """Return True if an un-labeled visual_object observation asserts an ambiguous small spice/seed."""
    if "text_overlay" in obs.evidence_sources:
        return False
    blob = f"{obs.ingredient_name or ''} {obs.description}".lower()
    return any(tok in blob for tok in _AMBIGUOUS_SPICE_OR_POWDER_TOKENS)


def apply_semantic_postprocessing(
    observations: list[VisualObservation],
    unresolved: list[UnresolvedVisualObservation],
) -> tuple[list[VisualObservation], list[UnresolvedVisualObservation], int, int]:
    """Filter irrelevant chatter, consolidate same-timestamp duplicates, and demote ambiguous spices."""
    filtered_irrelevant = 0
    kept_observations: list[VisualObservation] = []
    for obs in observations:
        if is_irrelevant_observation(obs):
            filtered_irrelevant += 1
            continue
        kept_observations.append(obs)

    kept_unresolved: list[UnresolvedVisualObservation] = []
    for item in unresolved:
        if is_irrelevant_unresolved(item):
            filtered_irrelevant += 1
            continue
        kept_unresolved.append(item)

    consolidated_obs, duplicate_count = consolidate_frame_observations(kept_observations)

    final_obs: list[VisualObservation] = []
    existing_unresolved_keys = {
        (u.frame_id, u.description.lower()) for u in kept_unresolved
    }

    for obs in consolidated_obs:
        if _is_ambiguous_unlabeled_spice(obs):
            key = (obs.frame_id, obs.description.lower())
            if key not in existing_unresolved_keys:
                existing_unresolved_keys.add(key)
                kept_unresolved.append(
                    UnresolvedVisualObservation(
                        frame_id=obs.frame_id,
                        timestamp_seconds=obs.timestamp_seconds,
                        description=obs.description,
                        visible_text=None,
                        possible_interpretations=(
                            [obs.ingredient_name] if obs.ingredient_name else []
                        ),
                        reason=(
                            "Small whole spice, seed, or powder observed without an explicit text overlay "
                            "cannot be confirmed with high confidence from low/medium visual detail alone."
                        ),
                        confidence="low",
                        needs_verification=True,
                    )
                )
            continue
        final_obs.append(obs)

    return final_obs, kept_unresolved, filtered_irrelevant, duplicate_count


def validate_batch_visual_response(
    raw_response_text: str,
    batch_assets: list[FrameAsset],
) -> BatchVisualAnalysisResponse:
    """Validate Gemini JSON against strict Pydantic schema and anti-hallucination rules."""
    cleaned = _strip_optional_markdown_fences(raw_response_text)
    parsed = json.loads(cleaned)
    batch_response = BatchVisualAnalysisResponse.model_validate(parsed)

    frame_by_id = {asset.entry.frame_id: asset.entry for asset in batch_assets}

    validated_observations: list[VisualObservation] = []
    for obs in batch_response.observations:
        if obs.frame_id not in frame_by_id:
            raise ValueError(
                f"Observation references unknown or out-of-batch frame_id '{obs.frame_id}'."
            )

        expected_ts = frame_by_id[obs.frame_id].timestamp_seconds
        if abs(obs.timestamp_seconds - expected_ts) > 1e-4:
            raise ValueError(
                f"Timestamp mismatch for '{obs.frame_id}': expected {expected_ts}, got {obs.timestamp_seconds}."
            )

        has_overlay = "text_overlay" in obs.evidence_sources
        if (
            not has_overlay
            and isinstance(obs.quantity, str)
            and "/" in obs.quantity
        ):
            raise ValueError(
                f"Fractional quantity '{obs.quantity}' cannot be inferred from visual_object alone without text_overlay."
            )

        if not has_overlay and isinstance(obs.quantity, float) and not obs.quantity.is_integer():
            raise ValueError(
                f"Non-integer quantity '{obs.quantity}' cannot be inferred from visual_object alone without text_overlay."
            )

        validated_observations.append(
            obs.model_copy(update={"timestamp_seconds": expected_ts})
        )

    validated_unresolved: list[UnresolvedVisualObservation] = []
    for item in batch_response.unresolved_observations:
        if item.frame_id not in frame_by_id:
            raise ValueError(
                f"Unresolved observation references unknown or out-of-batch frame_id '{item.frame_id}'."
            )

        expected_ts = frame_by_id[item.frame_id].timestamp_seconds
        if abs(item.timestamp_seconds - expected_ts) > 1e-4:
            raise ValueError(
                f"Timestamp mismatch for unresolved '{item.frame_id}': expected {expected_ts}, got {item.timestamp_seconds}."
            )

        validated_unresolved.append(
            item.model_copy(update={"timestamp_seconds": expected_ts, "needs_verification": True})
        )

    return BatchVisualAnalysisResponse(
        observations=validated_observations,
        unresolved_observations=validated_unresolved,
    )


def select_manifest_frames(
    manifest: FramesManifest,
    *,
    start_seconds: float | None = None,
    end_seconds: float | None = None,
) -> list[ExtractedFrameEntry]:
    """Filter manifest frames by optional [start_seconds, end_seconds] window."""
    if start_seconds is not None and start_seconds < 0:
        raise ValueError("start_seconds must be >= 0.")
    if end_seconds is not None and start_seconds is not None and end_seconds < start_seconds:
        raise ValueError("end_seconds must be >= start_seconds.")

    selected = [
        frame
        for frame in manifest.frames
        if (start_seconds is None or frame.timestamp_seconds >= start_seconds - 1e-6)
        and (end_seconds is None or frame.timestamp_seconds <= end_seconds + 1e-6)
    ]
    if not selected:
        raise ValueError("No frames matched the specified time range in frames_manifest.json.")
    return sorted(selected, key=lambda item: item.timestamp_seconds)


def validate_and_merge_visual_results(
    *,
    existing: VisualAnalysisResult,
    remaining: VisualAnalysisResult,
    remaining_entries: list[ExtractedFrameEntry],
    interval_seconds: float,
) -> VisualAnalysisResult:
    """Verify contiguous timestamps, zero overlaps/resets, and merge incremental visual outputs."""
    if existing.job_id != remaining.job_id:
        raise ValueError(
            f"Job ID mismatch during merge: existing='{existing.job_id}', remaining='{remaining.job_id}'."
        )
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be greater than 0.")
    if not remaining_entries:
        raise ValueError("remaining_entries must not be empty.")

    ordered_entries = sorted(remaining_entries, key=lambda e: e.timestamp_seconds)
    expected_next_ts = round(existing.extraction_end_seconds + interval_seconds, 3)
    first_new_ts = ordered_entries[0].timestamp_seconds
    if first_new_ts <= existing.extraction_end_seconds + 1e-6:
        raise ValueError(
            f"Timestamp overlap or reset detected: remaining starts at {first_new_ts}s, "
            f"but existing covers up to {existing.extraction_end_seconds}s."
        )
    if abs(first_new_ts - expected_next_ts) > 1e-3:
        raise ValueError(
            f"Missing timestamp range at boundary: expected {expected_next_ts}s after "
            f"{existing.extraction_end_seconds}s, got {first_new_ts}s."
        )

    # Verify strict contiguous sampling and frame_id naming across all new entries (no resets or gaps).
    new_frame_ids: set[str] = set()
    prev_ts: float | None = None
    for entry in ordered_entries:
        expected_id, _ = format_frame_filename(entry.timestamp_seconds)
        if entry.frame_id != expected_id:
            raise ValueError(
                f"Frame ID mismatch (possible timestamp reset): expected '{expected_id}', got '{entry.frame_id}'."
            )
        if entry.frame_id in new_frame_ids:
            raise ValueError(f"Duplicate frame_id '{entry.frame_id}' in newly extracted frames.")
        if prev_ts is not None and abs((entry.timestamp_seconds - prev_ts) - interval_seconds) > 1e-3:
            raise ValueError(
                f"Missing or non-uniform timestamp step between {prev_ts}s and {entry.timestamp_seconds}s."
            )
        new_frame_ids.add(entry.frame_id)
        prev_ts = entry.timestamp_seconds

    expected_total_frames = (
        int(round((ordered_entries[-1].timestamp_seconds - existing.extraction_start_seconds) / interval_seconds))
        + 1
    )
    if existing.total_manifest_frames + len(ordered_entries) != expected_total_frames:
        raise ValueError(
            f"Total frame count mismatch: reused ({existing.total_manifest_frames}) + new ({len(ordered_entries)}) "
            f"!= expected ({expected_total_frames})."
        )

    # Collect existing frame IDs and verify zero overlap with remaining observations/unresolved/skipped frames.
    existing_frame_ids: set[str] = {
        *(o.frame_id for o in existing.observations),
        *(u.frame_id for u in existing.unresolved_observations),
        *(s.frame_id for s in existing.skipped_redundant_frames),
    }
    for obs in existing.observations:
        if obs.timestamp_seconds > existing.extraction_end_seconds + 1e-6:
            raise ValueError(
                f"Existing observation '{obs.frame_id}' exceeds existing end {existing.extraction_end_seconds}s."
            )

    overlap_with_new = existing_frame_ids & new_frame_ids
    if overlap_with_new:
        raise ValueError(f"Duplicate frame IDs across existing and new ranges: {sorted(overlap_with_new)}")

    seen_skipped_new: set[str] = set()
    for skipped in remaining.skipped_redundant_frames:
        if skipped.frame_id in existing_frame_ids:
            raise ValueError(f"Skipped frame '{skipped.frame_id}' duplicates existing coverage.")
        if skipped.frame_id not in new_frame_ids:
            raise ValueError(f"Skipped frame '{skipped.frame_id}' is missing from new extracted range.")
        if skipped.frame_id in seen_skipped_new:
            raise ValueError(f"Duplicate skipped frame_id '{skipped.frame_id}' in remaining run.")
        seen_skipped_new.add(skipped.frame_id)

    for item in [*remaining.observations, *remaining.unresolved_observations]:
        if item.frame_id in existing_frame_ids:
            raise ValueError(f"New item '{item.frame_id}' duplicates existing coverage.")
        if item.frame_id not in new_frame_ids:
            raise ValueError(f"New item '{item.frame_id}' does not belong to newly extracted range.")
        if item.frame_id in seen_skipped_new:
            raise ValueError(f"Frame '{item.frame_id}' is marked skipped but also emitted observations.")
        if item.timestamp_seconds < first_new_ts - 1e-6:
            raise ValueError(
                f"Timestamp reset detected on '{item.frame_id}': {item.timestamp_seconds}s < {first_new_ts}s."
            )

    all_skipped = sorted(
        [*existing.skipped_redundant_frames, *remaining.skipped_redundant_frames],
        key=lambda s: (s.timestamp_seconds, s.frame_id),
    )
    if len({s.frame_id for s in all_skipped}) != len(all_skipped):
        raise ValueError("Duplicate frame_id detected in merged skipped_redundant_frames.")

    merged_observations = sorted(
        [*existing.observations, *remaining.observations],
        key=lambda o: (o.timestamp_seconds, o.frame_id),
    )
    merged_unresolved = sorted(
        [*existing.unresolved_observations, *remaining.unresolved_observations],
        key=lambda u: (u.timestamp_seconds, u.frame_id),
    )

    merged_usage = GeminiUsageMetadata(
        requests_made=existing.api_usage.requests_made + remaining.api_usage.requests_made,
        prompt_token_count=existing.api_usage.prompt_token_count + remaining.api_usage.prompt_token_count,
        candidates_token_count=(
            existing.api_usage.candidates_token_count + remaining.api_usage.candidates_token_count
        ),
        thoughts_token_count=existing.api_usage.thoughts_token_count + remaining.api_usage.thoughts_token_count,
        total_token_count=existing.api_usage.total_token_count + remaining.api_usage.total_token_count,
    )
    merged_time = round(
        (existing.processing_time_seconds or 0.0) + (remaining.processing_time_seconds or 0.0),
        2,
    )

    return VisualAnalysisResult(
        job_id=existing.job_id,
        frames_prefix=existing.frames_prefix,
        extraction_start_seconds=existing.extraction_start_seconds,
        extraction_end_seconds=remaining.extraction_end_seconds,
        total_manifest_frames=existing.total_manifest_frames + remaining.total_manifest_frames,
        analyzed_frame_count=existing.analyzed_frame_count + remaining.analyzed_frame_count,
        skipped_redundant_frames=all_skipped,
        filtered_irrelevant_count=existing.filtered_irrelevant_count + remaining.filtered_irrelevant_count,
        consolidated_duplicate_count=(
            existing.consolidated_duplicate_count + remaining.consolidated_duplicate_count
        ),
        observations=merged_observations,
        unresolved_observations=merged_unresolved,
        model_used=remaining.model_used,
        media_resolution=remaining.media_resolution,
        thinking_level=remaining.thinking_level,
        processing_time_seconds=merged_time,
        api_usage=merged_usage,
    )


class VisualAnalysisService:
    """Downloads extracted frames from private S3 and analyzes them in small batches via Gemini."""

    def __init__(
        self,
        *,
        s3_service: S3Service | None = None,
        app_settings: Settings | None = None,
        vision_caller: VisionModelCaller | None = None,
        frame_comparator: FrameComparator | None = None,
        media_resolution: str | None = DEFAULT_MEDIA_RESOLUTION,
        thinking_level: str | None = DEFAULT_THINKING_LEVEL,
        inter_batch_delay_seconds: float | None = None,
    ) -> None:
        self._settings = app_settings or settings
        self._s3_service = s3_service or get_s3_service()
        self._vision_caller = vision_caller
        self._frame_comparator = frame_comparator
        self._media_resolution = media_resolution
        self._thinking_level = thinking_level
        if inter_batch_delay_seconds is not None:
            self._inter_batch_delay_seconds = inter_batch_delay_seconds
        else:
            self._inter_batch_delay_seconds = (
                0.0 if vision_caller is not None else DEFAULT_INTER_BATCH_DELAY_SECONDS
            )

    def _resolve_model_and_invoke(
        self,
        user_parts: list[dict[str, Any]],
    ) -> tuple[str, MultimodalGenerationResult]:
        if self._vision_caller is not None:
            model_name = (self._settings.gemini_model or "gemini-3-flash-preview").strip()
            result = self._vision_caller(VISUAL_ANALYSIS_SYSTEM_INSTRUCTION, user_parts)
            if isinstance(result, MultimodalGenerationResult):
                return model_name, result
            return model_name, MultimodalGenerationResult(
                raw_text=str(result),
                usage=GeminiUsageMetadata(requests_made=1),
            )

        api_key, model_name = load_gemini_credentials(self._settings)
        validate_vision_model_name(model_name)
        response = call_gemini_vision_api(
            api_key=api_key,
            model_name=model_name,
            system_instruction=VISUAL_ANALYSIS_SYSTEM_INSTRUCTION,
            user_parts=user_parts,
            media_resolution=self._media_resolution,
            thinking_level=self._thinking_level,
        )
        return model_name, response

    def analyze_batch(
        self,
        batch_assets: list[FrameAsset],
        *,
        max_retries: int = MAX_MALFORMED_RETRIES,
    ) -> tuple[BatchVisualAnalysisResponse, str, GeminiUsageMetadata]:
        """Analyze a small batch of frames with retries on malformed/invalid responses."""
        retry_feedback: str | None = None
        last_error: Exception | None = None
        model_used = self._settings.gemini_model
        accumulated_usage = GeminiUsageMetadata()

        for attempt in range(max_retries + 1):
            parts = build_batch_prompt_parts(batch_assets, retry_feedback=retry_feedback)
            model_used, generation = self._resolve_model_and_invoke(parts)
            if generation.usage is not None:
                accumulated_usage = GeminiUsageMetadata(
                    requests_made=accumulated_usage.requests_made + generation.usage.requests_made,
                    prompt_token_count=accumulated_usage.prompt_token_count + generation.usage.prompt_token_count,
                    candidates_token_count=accumulated_usage.candidates_token_count + generation.usage.candidates_token_count,
                    thoughts_token_count=accumulated_usage.thoughts_token_count + generation.usage.thoughts_token_count,
                    total_token_count=accumulated_usage.total_token_count + generation.usage.total_token_count,
                )

            try:
                validated = validate_batch_visual_response(generation.raw_text, batch_assets)
                return validated, model_used, accumulated_usage
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                last_error = exc
                retry_feedback = str(exc)
                if attempt >= max_retries:
                    break

        frame_ids = ", ".join(a.entry.frame_id for a in batch_assets)
        raise RuntimeError(
            f"Visual analysis batch [{frame_ids}] failed validation after {max_retries + 1} attempts: {last_error}"
        )

    def analyze_local_frames(
        self,
        *,
        manifest: FramesManifest,
        frames_prefix: str,
        frame_assets: list[FrameAsset],
        batch_size: int = DEFAULT_BATCH_SIZE,
        mean_abs_diff_threshold: float = DEFAULT_MEAN_ABS_DIFF_THRESHOLD,
        max_block_diff_threshold: float = DEFAULT_MAX_BLOCK_DIFF_THRESHOLD,
    ) -> VisualAnalysisResult:
        """Filter redundant frames, analyze batches, deduplicate, and enforce semantic safety."""
        if batch_size <= 0:
            raise ValueError("batch_size must be greater than 0.")
        if not frame_assets:
            raise ValueError("At least one frame asset is required for analysis.")

        started_at = time.monotonic()
        for asset in frame_assets:
            if not asset.local_path.exists() or asset.local_path.stat().st_size <= 0:
                raise MissingFrameError(f"Frame file missing or empty: {asset.local_path}")

        selected_assets, skipped_frames = filter_redundant_consecutive_frames(
            frame_assets,
            mean_abs_diff_threshold=mean_abs_diff_threshold,
            max_block_diff_threshold=max_block_diff_threshold,
            comparator=self._frame_comparator,
        )

        raw_observations: list[VisualObservation] = []
        raw_unresolved: list[UnresolvedVisualObservation] = []
        total_usage = GeminiUsageMetadata()
        model_used = self._settings.gemini_model

        total_batches = (len(selected_assets) + batch_size - 1) // batch_size
        for batch_idx, start_idx in enumerate(range(0, len(selected_assets), batch_size)):
            if batch_idx > 0 and self._inter_batch_delay_seconds > 0:
                time.sleep(self._inter_batch_delay_seconds)
            batch = selected_assets[start_idx : start_idx + batch_size]
            batch_result, batch_model, batch_usage = self.analyze_batch(batch)
            model_used = batch_model
            raw_observations.extend(batch_result.observations)
            raw_unresolved.extend(batch_result.unresolved_observations)
            total_usage = GeminiUsageMetadata(
                requests_made=total_usage.requests_made + batch_usage.requests_made,
                prompt_token_count=total_usage.prompt_token_count + batch_usage.prompt_token_count,
                candidates_token_count=total_usage.candidates_token_count + batch_usage.candidates_token_count,
                thoughts_token_count=total_usage.thoughts_token_count + batch_usage.thoughts_token_count,
                total_token_count=total_usage.total_token_count + batch_usage.total_token_count,
            )
            logger.info("Completed batch %s/%s.", batch_idx + 1, total_batches)

        final_obs, final_unresolved, filtered_irrelevant, duplicate_count = (
            apply_semantic_postprocessing(raw_observations, raw_unresolved)
        )
        elapsed_seconds = round(time.monotonic() - started_at, 2)

        return VisualAnalysisResult(
            job_id=manifest.job_id,
            frames_prefix=frames_prefix,
            extraction_start_seconds=frame_assets[0].entry.timestamp_seconds,
            extraction_end_seconds=frame_assets[-1].entry.timestamp_seconds,
            total_manifest_frames=len(frame_assets),
            analyzed_frame_count=len(selected_assets),
            skipped_redundant_frames=skipped_frames,
            filtered_irrelevant_count=filtered_irrelevant,
            consolidated_duplicate_count=duplicate_count,
            observations=final_obs,
            unresolved_observations=final_unresolved,
            model_used=model_used,
            media_resolution=self._media_resolution,
            thinking_level=self._thinking_level,
            processing_time_seconds=elapsed_seconds,
            api_usage=total_usage,
        )

    def analyze_s3_frames(
        self,
        *,
        job_id: str,
        frames_prefix: str | None = None,
        start_seconds: float | None = None,
        end_seconds: float | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
        mean_abs_diff_threshold: float = DEFAULT_MEAN_ABS_DIFF_THRESHOLD,
        max_block_diff_threshold: float = DEFAULT_MAX_BLOCK_DIFF_THRESHOLD,
        output_path: Path | None = None,
    ) -> VisualAnalysisResult:
        """Download frames_manifest.json + JPEGs temporarily from S3, analyze, and clean up."""
        started_at = time.monotonic()
        resolved_prefix = (frames_prefix or f"processed/{job_id}/frames/").rstrip("/") + "/"
        manifest_key = f"{resolved_prefix}frames_manifest.json"

        with tempfile.TemporaryDirectory(prefix="andaaz_se_visual_analysis_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            manifest_path = tmp_path / "frames_manifest.json"
            self._s3_service.download_file(manifest_key, manifest_path)
            if not manifest_path.exists() or manifest_path.stat().st_size <= 0:
                raise MissingFrameError("Downloaded frames_manifest.json is missing or empty.")

            manifest = FramesManifest.model_validate_json(
                manifest_path.read_text(encoding="utf-8")
            )
            if manifest.job_id != job_id:
                raise ValueError(
                    f"Manifest job_id '{manifest.job_id}' does not match requested '{job_id}'."
                )

            target_entries = select_manifest_frames(
                manifest,
                start_seconds=start_seconds,
                end_seconds=end_seconds,
            )

            frames_dir = tmp_path / "frames"
            frames_dir.mkdir(parents=True, exist_ok=True)
            assets: list[FrameAsset] = []
            for entry in target_entries:
                frame_key = entry.s3_key or f"{resolved_prefix}{entry.local_filename}"
                local_frame_path = frames_dir / entry.local_filename
                self._s3_service.download_file(frame_key, local_frame_path)
                if not local_frame_path.exists() or local_frame_path.stat().st_size <= 0:
                    raise MissingFrameError(
                        f"Downloaded frame '{entry.local_filename}' is missing or empty."
                    )
                assets.append(FrameAsset(entry=entry, local_path=local_frame_path))

            result = self.analyze_local_frames(
                manifest=manifest,
                frames_prefix=resolved_prefix,
                frame_assets=assets,
                batch_size=batch_size,
                mean_abs_diff_threshold=mean_abs_diff_threshold,
                max_block_diff_threshold=max_block_diff_threshold,
            )

        result = result.model_copy(
            update={"processing_time_seconds": round(time.monotonic() - started_at, 2)}
        )

        if output_path is not None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")

        return result

    def analyze_remaining_s3_video(
        self,
        *,
        existing_output_path: Path,
        output_path: Path | None = None,
        source_s3_key: str | None = None,
        interval_seconds: float | None = None,
        end_seconds: float | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
        mean_abs_diff_threshold: float = DEFAULT_MEAN_ABS_DIFF_THRESHOLD,
        max_block_diff_threshold: float = DEFAULT_MAX_BLOCK_DIFF_THRESHOLD,
        frame_extractor: FrameExtractionService | None = None,
    ) -> IncrementalVisualAnalysisSummary:
        """Extract only uncovered video frames locally from S3, analyze with v2 logic, merge, and validate."""
        if not existing_output_path.exists() or not existing_output_path.is_file():
            raise FileNotFoundError(f"Existing visual observations JSON not found: {existing_output_path}")

        existing = VisualAnalysisResult.model_validate_json(
            existing_output_path.read_text(encoding="utf-8")
        )
        started_at = time.monotonic()
        resolved_prefix = existing.frames_prefix.rstrip("/") + "/"
        manifest_key = f"{resolved_prefix}frames_manifest.json"
        extractor = frame_extractor or FrameExtractionService(
            s3_service=self._s3_service,
            app_settings=self._settings,
        )

        with tempfile.TemporaryDirectory(prefix="andaaz_se_visual_extend_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            resolved_source_key = (source_s3_key or "").strip()
            resolved_interval = interval_seconds
            resolved_duration: float | None = None

            if not resolved_source_key or resolved_interval is None:
                manifest_path = tmp_path / "existing_frames_manifest.json"
                self._s3_service.download_file(manifest_key, manifest_path)
                existing_manifest = FramesManifest.model_validate_json(
                    manifest_path.read_text(encoding="utf-8")
                )
                if existing_manifest.job_id != existing.job_id:
                    raise ValueError(
                        f"S3 manifest job_id '{existing_manifest.job_id}' != '{existing.job_id}'."
                    )
                if not resolved_source_key:
                    resolved_source_key = existing_manifest.source_s3_key
                if resolved_interval is None:
                    resolved_interval = existing_manifest.sampling_interval_seconds
                resolved_duration = existing_manifest.source_video_duration

            effective_interval = resolved_interval if resolved_interval is not None else 3.0
            next_start = round(existing.extraction_end_seconds + effective_interval, 3)
            target_end = end_seconds if end_seconds is not None else (resolved_duration or 99999.0)

            suffix = Path(resolved_source_key).suffix or ".mp4"
            local_video_path = tmp_path / f"source{suffix}"
            frames_dir = tmp_path / "remaining_frames"

            self._s3_service.download_file(resolved_source_key, local_video_path)
            remaining_manifest, frame_paths = extractor.extract_frames_from_local_video(
                job_id=existing.job_id,
                source_s3_key=resolved_source_key,
                video_path=local_video_path,
                frames_output_dir=frames_dir,
                start_seconds=next_start,
                end_seconds=target_end,
                interval_seconds=effective_interval,
            )

            assets = [
                FrameAsset(entry=entry, local_path=path)
                for entry, path in zip(remaining_manifest.frames, frame_paths, strict=True)
            ]
            remaining_result = self.analyze_local_frames(
                manifest=remaining_manifest,
                frames_prefix=resolved_prefix,
                frame_assets=assets,
                batch_size=batch_size,
                mean_abs_diff_threshold=mean_abs_diff_threshold,
                max_block_diff_threshold=max_block_diff_threshold,
            )

        remaining_elapsed = round(time.monotonic() - started_at, 2)
        remaining_result = remaining_result.model_copy(
            update={"processing_time_seconds": remaining_elapsed}
        )

        merged_result = validate_and_merge_visual_results(
            existing=existing,
            remaining=remaining_result,
            remaining_entries=remaining_manifest.frames,
            interval_seconds=effective_interval,
        )

        if output_path is not None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(merged_result.model_dump_json(indent=2), encoding="utf-8")

        expected_total = (
            int(
                round(
                    (
                        merged_result.extraction_end_seconds
                        - merged_result.extraction_start_seconds
                    )
                    / effective_interval
                )
            )
            + 1
        )
        return IncrementalVisualAnalysisSummary(
            merged_result=merged_result,
            remaining_result=remaining_result,
            expected_total_frames=expected_total,
            reused_frames_count=existing.total_manifest_frames,
            new_frames_count=remaining_manifest.total_frames_extracted,
        )
