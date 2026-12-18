"""Standalone CLI for Milestone 9 deterministic audio-video evidence fusion."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = SCRIPTS_DIR / "output"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.fusion_service import RecipeFusionService  # noqa: E402

DEFAULT_TRANSCRIPT_PATH = OUTPUT_DIR / "paneer_lababdar_corrected_transcript_v2.json"
DEFAULT_RECIPE_DRAFT_PATH = OUTPUT_DIR / "paneer_lababdar_recipe_draft.json"
DEFAULT_VISUAL_PATH = OUTPUT_DIR / "paneer_lababdar_visual_observations_v2.json"
DEFAULT_V2_PATH = OUTPUT_DIR / "paneer_lababdar_fusion_v2.json"
DEFAULT_OUTPUT_PATH = OUTPUT_DIR / "paneer_lababdar_fusion_v3.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fuse corrected audio transcript, audio recipe draft, and visual frame observations."
    )
    parser.add_argument(
        "--from-v2",
        type=Path,
        default=None,
        help="Optional existing fusion v2 JSON path to audit and upgrade directly to v3.",
    )
    parser.add_argument(
        "--transcript",
        type=Path,
        default=DEFAULT_TRANSCRIPT_PATH,
        help=f"Corrected transcript JSON path (default: {DEFAULT_TRANSCRIPT_PATH}).",
    )
    parser.add_argument(
        "--recipe-draft",
        type=Path,
        default=DEFAULT_RECIPE_DRAFT_PATH,
        help=f"Audio-derived recipe draft JSON path (default: {DEFAULT_RECIPE_DRAFT_PATH}).",
    )
    parser.add_argument(
        "--visual",
        type=Path,
        default=DEFAULT_VISUAL_PATH,
        help=f"Visual observations JSON path (default: {DEFAULT_VISUAL_PATH}).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output fusion JSON path (default: {DEFAULT_OUTPUT_PATH}).",
    )
    args = parser.parse_args(argv)

    service = RecipeFusionService()
    try:
        if args.from_v2 is not None:
            result = service.refine_from_v2_file(
                v2_path=args.from_v2,
                output_path=args.output,
            )
        else:
            result = service.fuse_from_files(
                transcript_path=args.transcript,
                recipe_draft_path=args.recipe_draft,
                visual_observations_path=args.visual,
                output_path=args.output,
            )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    s = result.fusion_summary
    print(f"Job ID                   : {result.job_id}")
    print(f"Verification Status      : {result.verification_status}")
    print(
        f"Ingredients              : {s.total_ingredients} "
        f"(corroborated={s.corroborated_ingredients}, "
        f"multi_source_not_temporally_aligned={s.multi_source_not_temporally_aligned_ingredients}, "
        f"audio_only={s.audio_only_ingredients}, "
        f"visual_only={s.visual_only_ingredients}, conflicting={s.conflicting_ingredients}, "
        f"uncertain={s.uncertain_ingredients})"
    )
    print(
        f"Cooking Events           : {s.total_cooking_events} "
        f"(corroborated={s.corroborated_events}, "
        f"multi_source_not_temporally_aligned={s.multi_source_not_temporally_aligned_events}, "
        f"audio_only={s.audio_only_events}, "
        f"visual_only={s.visual_only_events}, uncertain={s.uncertain_events})"
    )
    print(f"Conflicts                : {s.total_conflicts}")
    print(f"Unresolved Items         : {s.total_unresolved_items}")
    print(f"Output saved to          : {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
