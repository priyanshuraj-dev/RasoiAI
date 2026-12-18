"""Standalone CLI for Milestone 6 structured recipe extraction from corrected transcripts."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.recipe_extraction_service import RecipeExtractionService  # noqa: E402

DEFAULT_INPUT_PATH = SCRIPTS_DIR / "output" / "paneer_lababdar_corrected_transcript_v2.json"
DEFAULT_OUTPUT_PATH = SCRIPTS_DIR / "output" / "paneer_lababdar_recipe_draft.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract a conservative structured recipe draft JSON from a corrected transcript."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT_PATH,
        help=f"Input corrected transcript JSON (default: {DEFAULT_INPUT_PATH}).",
    )
    parser.add_argument(
        "--extend-from",
        type=Path,
        default=None,
        help="Optional existing 0-90s recipe draft JSON to combine with full-duration transcript.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output recipe draft JSON (default: {DEFAULT_OUTPUT_PATH}).",
    )
    args = parser.parse_args(argv)

    service = RecipeExtractionService()
    try:
        if args.extend_from is not None:
            draft = service.extract_full_recipe_from_files(
                existing_draft_path=args.extend_from,
                full_transcript_path=args.input,
                output_path=args.output,
            )
        else:
            draft = service.extract_recipe_from_file(args.input, args.output)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(f"Recipe Title        : {draft.recipe_title}")
    print(f"Completeness Status : {draft.completeness_status}")
    print(f"Verification Status : {draft.verification_status}")
    print(f"Ingredients         : {len(draft.ingredients)}")
    print(f"Instructions        : {len(draft.instructions)}")
    print(f"Visual Checkpoints  : {len(draft.visual_checkpoints)}")
    print(f"Uncertain Items     : {len(draft.uncertain_information)}")
    print(f"Missing Info Items  : {len(draft.missing_information)}")
    print(f"Output saved to     : {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
