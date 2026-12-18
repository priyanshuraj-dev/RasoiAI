"""Local CLI entrypoint for running the end-to-end Andaaz Se backend pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.pipeline_service import get_pipeline_service  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    """Execute all end-to-end processing stages for an uploaded DynamoDB job_id."""
    parser = argparse.ArgumentParser(
        description="Run the complete end-to-end recipe extraction pipeline for an Andaaz Se job."
    )
    parser.add_argument("job_id", help="DynamoDB job_id to process (must have status uploaded or queued).")
    parser.add_argument(
        "--title",
        default=None,
        help="Optional recipe title (defaults to a cleaned title derived from the video filename).",
    )
    parser.add_argument(
        "--whisper-model",
        default="medium",
        help="WhisperX model name executed inside backend/.venv-whisper (default: medium).",
    )
    parser.add_argument(
        "--language",
        default=None,
        help="Optional WhisperX language code (default: auto-detect).",
    )
    parser.add_argument(
        "--frame-interval",
        type=float,
        default=5.0,
        help="Video keyframe sampling interval in seconds (default: 5.0).",
    )
    parser.add_argument(
        "--visual-batch-size",
        type=int,
        default=8,
        help="Number of keyframes per Gemini visual analysis batch (default: 8).",
    )
    args = parser.parse_args(argv)

    service = get_pipeline_service()
    try:
        result = service.run_job(
            args.job_id.strip(),
            recipe_title=args.title.strip() if args.title else None,
            whisperx_model=args.whisper_model.strip(),
            whisperx_language=args.language.strip() if args.language else None,
            frame_interval_seconds=args.frame_interval,
            visual_batch_size=args.visual_batch_size,
        )
    except Exception as exc:
        print(json.dumps({"status": "error", "detail": str(exc)}), file=sys.stderr)
        return 1

    print(json.dumps(asdict(result), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
