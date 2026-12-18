"""Standalone CLI for Milestone 8 multimodal visual analysis of extracted video frames."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.visual_analysis_service import (  # noqa: E402
    DEFAULT_BATCH_SIZE,
    DEFAULT_INTER_BATCH_DELAY_SECONDS,
    DEFAULT_MAX_BLOCK_DIFF_THRESHOLD,
    DEFAULT_MEAN_ABS_DIFF_THRESHOLD,
    DEFAULT_MEDIA_RESOLUTION,
    DEFAULT_THINKING_LEVEL,
    VisualAnalysisService,
)

DEFAULT_JOB_ID = "c8f8835e-3333-493b-91e1-fa51f8c28723"
DEFAULT_OUTPUT_PATH = SCRIPTS_DIR / "output" / "paneer_lababdar_visual_observations_v2.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analyze extracted cooking video frames from S3 using Gemini multimodal vision."
    )
    parser.add_argument(
        "--job-id",
        default=DEFAULT_JOB_ID,
        help=f"Job ID for frame manifest lookup (default: {DEFAULT_JOB_ID}).",
    )
    parser.add_argument(
        "--prefix",
        default=None,
        help="S3 prefix containing frames_manifest.json (defaults to processed/{job_id}/frames/).",
    )
    parser.add_argument(
        "--start",
        type=float,
        default=None,
        help="Optional start timestamp in seconds.",
    )
    parser.add_argument(
        "--end",
        type=float,
        default=None,
        help="Optional end timestamp in seconds.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"Number of frames per Gemini API request (default: {DEFAULT_BATCH_SIZE}).",
    )
    parser.add_argument(
        "--mean-diff-threshold",
        type=float,
        default=DEFAULT_MEAN_ABS_DIFF_THRESHOLD,
        help=(
            "Max global mean pixel difference (0-255) to consider consecutive frames redundant "
            f"(default: {DEFAULT_MEAN_ABS_DIFF_THRESHOLD}; set <=0 with --max-block-diff-threshold 0 to disable)."
        ),
    )
    parser.add_argument(
        "--max-block-diff-threshold",
        type=float,
        default=DEFAULT_MAX_BLOCK_DIFF_THRESHOLD,
        help=(
            "Max 4x4-region mean pixel difference (0-255) to consider consecutive frames redundant "
            f"(default: {DEFAULT_MAX_BLOCK_DIFF_THRESHOLD})."
        ),
    )
    parser.add_argument(
        "--media-resolution",
        default=DEFAULT_MEDIA_RESOLUTION,
        help=f"Gemini mediaResolution setting (default: {DEFAULT_MEDIA_RESOLUTION}).",
    )
    parser.add_argument(
        "--thinking-level",
        default=DEFAULT_THINKING_LEVEL,
        help=f"Gemini thinkingConfig thinkingLevel (default: {DEFAULT_THINKING_LEVEL}).",
    )
    parser.add_argument(
        "--inter-batch-delay",
        type=float,
        default=DEFAULT_INTER_BATCH_DELAY_SECONDS,
        help=f"Seconds to pause between Gemini batch requests (default: {DEFAULT_INTER_BATCH_DELAY_SECONDS}).",
    )
    parser.add_argument(
        "--extend-from",
        type=Path,
        default=None,
        help=(
            "Optional existing VisualAnalysisResult JSON to extend (e.g. 0-90s v2 JSON); "
            "analyzes only remaining uncovered frames and merges into --output."
        ),
    )
    parser.add_argument(
        "--source-s3-key",
        default=None,
        help="Optional explicit source video S3 key when using --extend-from (otherwise read from S3 manifest).",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=None,
        help="Optional sampling interval in seconds when using --extend-from (defaults to S3 manifest interval).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Local JSON output path (default: {DEFAULT_OUTPUT_PATH}).",
    )

    args = parser.parse_args(argv)
    job_id = args.job_id.strip()
    prefix = args.prefix or f"processed/{job_id}/frames/"

    import logging
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    service = VisualAnalysisService(
        media_resolution=args.media_resolution,
        thinking_level=args.thinking_level,
        inter_batch_delay_seconds=args.inter_batch_delay,
    )
    if args.extend_from is not None:
        try:
            summary = service.analyze_remaining_s3_video(
                existing_output_path=args.extend_from,
                output_path=args.output,
                source_s3_key=args.source_s3_key,
                interval_seconds=args.interval,
                end_seconds=args.end,
                batch_size=args.batch_size,
                mean_abs_diff_threshold=args.mean_diff_threshold,
                max_block_diff_threshold=args.max_block_diff_threshold,
            )
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

        merged = summary.merged_result
        rem = summary.remaining_result
        rem_reqs = max(rem.api_usage.requests_made, 1)
        print(f"Job ID                  : {merged.job_id}")
        print(f"Model Used              : {merged.model_used}")
        print(f"Media Resolution        : {merged.media_resolution}")
        print(f"Thinking Level          : {merged.thinking_level}")
        print(f"Coverage Range (s)      : {merged.extraction_start_seconds} -> {merged.extraction_end_seconds}")
        print(f"Total Frames Expected   : {summary.expected_total_frames}")
        print(f"Existing Frames Reused  : {summary.reused_frames_count}")
        print(f"New Frames Extracted    : {summary.new_frames_count}")
        print(f"New Frames Analyzed     : {rem.analyzed_frame_count}")
        print(f"New Frames Skipped      : {len(rem.skipped_redundant_frames)}")
        print(f"Remaining Time (s)      : {rem.processing_time_seconds}")
        print(f"Merged Time (s)         : {merged.processing_time_seconds}")
        print(f"Merged Analyzed Frames  : {merged.analyzed_frame_count}")
        print(f"Merged Skipped Frames   : {len(merged.skipped_redundant_frames)}")
        print(f"Remaining Observations  : {len(rem.observations)} (+ {len(rem.unresolved_observations)} unresolved)")
        print(f"Merged Observations     : {len(merged.observations)} (+ {len(merged.unresolved_observations)} unresolved)")
        print(
            "Remaining API Usage     : "
            f"requests={rem.api_usage.requests_made}, "
            f"prompt_tokens={rem.api_usage.prompt_token_count} ({rem.api_usage.prompt_token_count / rem_reqs:.1f}/req), "
            f"output_tokens={rem.api_usage.candidates_token_count} ({rem.api_usage.candidates_token_count / rem_reqs:.1f}/req), "
            f"thoughts_tokens={rem.api_usage.thoughts_token_count} ({rem.api_usage.thoughts_token_count / rem_reqs:.1f}/req), "
            f"total_tokens={rem.api_usage.total_token_count} ({rem.api_usage.total_token_count / rem_reqs:.1f}/req)"
        )
        print(
            "Merged API Usage        : "
            f"requests={merged.api_usage.requests_made}, "
            f"prompt_tokens={merged.api_usage.prompt_token_count}, "
            f"output_tokens={merged.api_usage.candidates_token_count}, "
            f"thoughts_tokens={merged.api_usage.thoughts_token_count}, "
            f"total_tokens={merged.api_usage.total_token_count}"
        )
        print(f"Output saved to         : {args.output}")
        return 0

    try:
        result = service.analyze_s3_frames(
            job_id=job_id,
            frames_prefix=prefix,
            start_seconds=args.start,
            end_seconds=args.end,
            batch_size=args.batch_size,
            mean_abs_diff_threshold=args.mean_diff_threshold,
            max_block_diff_threshold=args.max_block_diff_threshold,
            output_path=args.output,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    reqs = max(result.api_usage.requests_made, 1)
    print(f"Job ID                  : {result.job_id}")
    print(f"Model Used              : {result.model_used}")
    print(f"Media Resolution        : {result.media_resolution}")
    print(f"Thinking Level          : {result.thinking_level}")
    print(f"Processing Time (s)     : {result.processing_time_seconds}")
    print(f"Manifest Frames         : {result.total_manifest_frames}")
    print(f"Analyzed Frame Count    : {result.analyzed_frame_count}")
    print(f"Skipped Redundant       : {len(result.skipped_redundant_frames)}")
    print(f"Filtered Irrelevant     : {result.filtered_irrelevant_count}")
    print(f"Consolidated Duplicates : {result.consolidated_duplicate_count}")
    print(f"Observations Count      : {len(result.observations)}")
    print(f"Unresolved Observations : {len(result.unresolved_observations)}")
    print(
        "API Usage               : "
        f"requests={result.api_usage.requests_made}, "
        f"prompt_tokens={result.api_usage.prompt_token_count} ({result.api_usage.prompt_token_count / reqs:.1f}/req), "
        f"output_tokens={result.api_usage.candidates_token_count} ({result.api_usage.candidates_token_count / reqs:.1f}/req), "
        f"thoughts_tokens={result.api_usage.thoughts_token_count} ({result.api_usage.thoughts_token_count / reqs:.1f}/req), "
        f"total_tokens={result.api_usage.total_token_count} ({result.api_usage.total_token_count / reqs:.1f}/req)"
    )
    print(f"Output saved to         : {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
