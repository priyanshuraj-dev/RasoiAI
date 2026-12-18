"""Evaluation comparison script for Milestone 8 v1 vs Milestone 8.1 v2 visual observations."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.schemas.visual_analysis import UnresolvedVisualObservation, VisualObservation  # noqa: E402
from app.services.visual_analysis_service import (  # noqa: E402
    canonical_ingredient_key,
    is_irrelevant_observation,
    is_irrelevant_unresolved,
)

V1_DEFAULT_PATH = SCRIPTS_DIR / "output" / "paneer_lababdar_visual_observations.json"
V2_DEFAULT_PATH = SCRIPTS_DIR / "output" / "paneer_lababdar_visual_observations_v2.json"


def summarize_visual_output(data: dict[str, Any], *, baseline_duration_s: float | None = None) -> dict[str, Any]:
    """Compute exact quality, redundancy, and token metrics for a visual analysis JSON payload."""
    raw_obs = data.get("observations", [])
    raw_unres = data.get("unresolved_observations", [])

    irrelevant_obs = 0
    relevant_obs = 0
    frame_ing_counts: Counter[tuple[str, str]] = Counter()
    utensil_qty_violations = 0
    unlabeled_high_spice = 0

    for item in raw_obs:
        obs = VisualObservation.model_construct(**item)
        if is_irrelevant_observation(obs):
            irrelevant_obs += 1
        else:
            relevant_obs += 1

        key = canonical_ingredient_key(item.get("ingredient_name"))
        if key and item.get("observation_type") in {"ingredient", "text_overlay", "utensil"}:
            frame_ing_counts[(str(item.get("frame_id")), key)] += 1

        if item.get("observation_type") in {"utensil", "action", "cooking_state"} and (
            item.get("quantity") is not None or item.get("unit") is not None
        ):
            utensil_qty_violations += 1

        blob = f"{item.get('ingredient_name') or ''} {item.get('description') or ''}".lower()
        sources = item.get("evidence_sources") or [item.get("evidence_source")]
        if (
            "text_overlay" not in sources
            and any(tok in blob for tok in ("cumin", "peppercorn", "caraway", "mustard"))
            and item.get("confidence") == "high"
        ):
            unlabeled_high_spice += 1

    duplicate_same_frame_ingredients = sum(max(0, c - 1) for c in frame_ing_counts.values())

    irrelevant_unres = sum(
        1
        for item in raw_unres
        if is_irrelevant_unresolved(UnresolvedVisualObservation.model_construct(**item))
    )

    usage = data.get("api_usage", {})
    reqs = int(usage.get("requests_made") or 0)
    prompt_toks = int(usage.get("prompt_token_count") or 0)
    cand_toks = int(usage.get("candidates_token_count") or 0)
    thought_toks = int(usage.get("thoughts_token_count") or 0)
    total_toks = int(usage.get("total_token_count") or 0)
    divisor = max(reqs, 1)

    return {
        "analyzed_frame_count": int(data.get("analyzed_frame_count") or 0),
        "skipped_redundant_frames": len(data.get("skipped_redundant_frames", [])),
        "total_observations": len(raw_obs),
        "relevant_cooking_observations": relevant_obs,
        "irrelevant_observations": irrelevant_obs,
        "irrelevant_unresolved": irrelevant_unres,
        "duplicate_same_frame_ingredients": duplicate_same_frame_ingredients,
        "utensil_or_non_ing_quantity_violations": utensil_qty_violations,
        "unlabeled_high_conf_spice_observations": unlabeled_high_spice,
        "unresolved_observations": len(raw_unres),
        "requests_made": reqs,
        "prompt_token_count": prompt_toks,
        "candidates_token_count": cand_toks,
        "thoughts_token_count": thought_toks,
        "total_token_count": total_toks,
        "prompt_tokens_per_request": round(prompt_toks / divisor, 1),
        "candidates_tokens_per_request": round(cand_toks / divisor, 1),
        "thoughts_tokens_per_request": round(thought_toks / divisor, 1),
        "total_tokens_per_request": round(total_toks / divisor, 1),
        "processing_time_seconds": data.get("processing_time_seconds") or baseline_duration_s,
    }


def main() -> int:
    v1_data = json.loads(V1_DEFAULT_PATH.read_text(encoding="utf-8"))
    v2_data = json.loads(V2_DEFAULT_PATH.read_text(encoding="utf-8"))

    v1 = summarize_visual_output(v1_data, baseline_duration_s=249.0)
    v2 = summarize_visual_output(v2_data)

    report = {
        "v1_baseline": v1,
        "v2_optimized": v2,
        "deltas": {
            "total_observations": v2["total_observations"] - v1["total_observations"],
            "irrelevant_observations": v2["irrelevant_observations"] - v1["irrelevant_observations"],
            "duplicate_same_frame_ingredients": (
                v2["duplicate_same_frame_ingredients"] - v1["duplicate_same_frame_ingredients"]
            ),
            "total_token_count": v2["total_token_count"] - v1["total_token_count"],
            "token_reduction_percent": round(
                (1.0 - (v2["total_token_count"] / max(v1["total_token_count"], 1))) * 100.0,
                1,
            ),
        },
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
