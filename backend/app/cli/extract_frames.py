"""CLI entry point for Milestone 7 video frame extraction (S3 + FFmpeg)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.frame_extraction_service import get_frame_extraction_service  # noqa: E402

DEFAULT_JOB_ID = "c8f8835e-3333-493b-91e1-fa51f8c28723"
DEFAULT_SOURCE_S3_KEY = (
    "uploads/7ac88403-9803-4de8-b80d-a68ef3d780c4/"
    "vidssave_com_Paneer_Lababdar_Recipe_without_Onion_and_Garlic_480P.mp4"
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract timestamped JPEG keyframes from an S3 cooking video."
    )
    parser.add_argument(
        "--job-id",
        default=DEFAULT_JOB_ID,
        help=f"Job ID under processed/{{job_id}}/frames/ (default: {DEFAULT_JOB_ID}).",
    )
    parser.add_argument(
        "--s3-key",
        default=DEFAULT_SOURCE_S3_KEY,
        help="Optional explicit source S3 key (defaults to Paneer Lababdar video; empty string resolves from DynamoDB).",
    )
    parser.add_argument(
        "--start",
        type=float,
        default=0.0,
        help="Extraction start timestamp in seconds (default: 0.0).",
    )
    parser.add_argument(
        "--end",
        type=float,
        default=90.0,
        help="Extraction end timestamp in seconds (default: 90.0).",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=3.0,
        help="Sampling interval in seconds (default: 3.0).",
    )
    args = parser.parse_args(argv)

    service = get_frame_extraction_service()
    try:
        result = service.extract_and_upload_frames(
            job_id=args.job_id.strip(),
            source_s3_key=args.s3_key.strip() or None,
            start_seconds=args.start,
            end_seconds=args.end,
            interval_seconds=args.interval,
        )
    except Exception as exc:
        print(json.dumps({"status": "error", "detail": str(exc)}), file=sys.stderr)
        return 1

    manifest = result["manifest"]
    summary = {
        "job_id": manifest.job_id,
        "source_s3_key": manifest.source_s3_key,
        "source_video_duration": manifest.source_video_duration,
        "extraction_start_seconds": manifest.extraction_start_seconds,
        "extraction_end_seconds": manifest.extraction_end_seconds,
        "sampling_interval_seconds": manifest.sampling_interval_seconds,
        "total_frames_extracted": manifest.total_frames_extracted,
        "total_frames_size_bytes": result["total_frames_size_bytes"],
        "frames_prefix": result["frames_prefix"],
        "manifest_s3_key": result["manifest_s3_key"],
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
