"""Standalone CLI for hybrid evidence-grounded structured recipe generation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = SCRIPTS_DIR / "output"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.schemas.fusion import FusionResult  # noqa: E402
from app.services.structured_recipe_service import (  # noqa: E402
    StructuredRecipeService,
)

DEFAULT_FUSION_PATH = OUTPUT_DIR / "paneer_lababdar_fusion_full_v1.json"
DEFAULT_OUTPUT_PATH = OUTPUT_DIR / "paneer_lababdar_final_recipe_v1.json"
DEFAULT_TITLE = "Paneer Lababdar"


def main(argv: list[str] | None = None) -> int:
    """Run hybrid evidence preparation + single-request Gemini recipe generation."""
    parser = argparse.ArgumentParser(
        description=(
            "Generate a structured, beginner-friendly recipe from fused audio-video evidence "
            "using deterministic Python normalization plus a single Gemini generation call."
        )
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_FUSION_PATH,
        help=f"Input FusionResult JSON path (default: {DEFAULT_FUSION_PATH}).",
    )
    parser.add_argument(
        "--title",
        type=str,
        default=DEFAULT_TITLE,
        help=f"Recipe title (default: {DEFAULT_TITLE!r}).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Output structured recipe JSON path (default: {DEFAULT_OUTPUT_PATH}).",
    )
    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help="Only run deterministic Python evidence preparation without calling Gemini.",
    )
    args = parser.parse_args(argv)

    service = StructuredRecipeService()
    if args.prepare_only:
        fusion = FusionResult.model_validate_json(args.input.read_text(encoding="utf-8"))
        prepared = service.prepare_evidence(fusion, recipe_title=args.title)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(prepared.model_dump_json(indent=2), encoding="utf-8")
        print(f"Prepared evidence saved to: {args.output}")
        print(f"  Ingredients: {len(prepared.ingredients)}")
        print(f"  Intermediate mixtures: {len(prepared.intermediate_mixtures)}")
        print(f"  Event anchors: {len(prepared.event_anchors)}")
        print(f"  Substitutions: {len(prepared.substitutions)}")
        return 0

    recipe = service.generate_from_file(
        fusion_path=args.input,
        output_path=args.output,
        recipe_title=args.title,
    )
    print(f"Generated structured recipe saved to: {args.output}")
    print(f"  Title: {recipe.recipe_title}")
    print(f"  Model used: {recipe.model_used}")
    print(f"  Ingredients: {len(recipe.ingredients)}")
    print(f"  Intermediate mixtures: {len(recipe.intermediate_mixtures)}")
    print(f"  Numbered instructions: {len(recipe.numbered_instructions)}")
    print(f"  Visual checkpoints: {len(recipe.visual_checkpoints)}")
    print(f"  Substitutions: {len(recipe.substitutions)}")
    print(f"  Uncertainty notes: {len(recipe.uncertainty_notes)}")
    print(f"  Verification status: {recipe.verification_status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
