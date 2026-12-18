"""Controlled WhisperX small vs medium comparison on the first 90s of audio.

Uses backend/.venv-whisper and reuses existing AWS download and segment helpers
without modifying FastAPI, application services, DynamoDB, S3, or test_whisperx.py.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
import warnings
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from compare_whisperx_languages import (  # noqa: E402
    measure_wav_duration_seconds,
    summarize_segments,
)
from test_whisperx import DEFAULT_OUTPUT_DIR, fetch_audio_from_aws  # noqa: E402

DEFAULT_JOB_ID = "c8f8835e-3333-493b-91e1-fa51f8c28723"
CLIP_DURATION_SECONDS = 90


def extract_first_n_seconds_wav(
    source_wav: Path,
    clipped_wav: Path,
    duration_seconds: int = CLIP_DURATION_SECONDS,
) -> float:
    """Slice the first N seconds of WAV audio via FFmpeg preserving codec and sample rate."""
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(source_wav),
        "-t",
        str(duration_seconds),
        "-c",
        "copy",
        str(clipped_wav),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "Unknown FFmpeg error").strip()
        raise RuntimeError(f"FFmpeg failed to slice first {duration_seconds}s: {err}")

    if not clipped_wav.exists() or clipped_wav.stat().st_size <= 44:
        raise RuntimeError("Sliced 90s WAV file is missing or empty.")

    return measure_wav_duration_seconds(clipped_wav)


def run_model_experiment(
    *,
    model_name: str,
    job_id: str,
    audio_s3_key: str,
    clip_duration_seconds: float,
    audio_array: Any,
) -> dict[str, Any]:
    """Load the exact requested WhisperX model on cpu/int8 and transcribe with language=None."""
    import whisperx  # type: ignore[import-not-found]

    captured_warnings: list[str] = []
    errors: list[str] = []

    detected_language: str | None = None
    segments: list[dict[str, Any]] = []
    full_text = ""
    mean_avg_logprob: float | None = None
    model_load_seconds = 0.0
    transcribe_seconds = 0.0

    start_total = time.perf_counter()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            t_load = time.perf_counter()
            model = whisperx.load_model(
                model_name,
                device="cpu",
                compute_type="int8",
                language=None,
            )
            model_load_seconds = round(time.perf_counter() - t_load, 3)

            t_transcribe = time.perf_counter()
            result = model.transcribe(audio_array, batch_size=1, language=None)
            transcribe_seconds = round(time.perf_counter() - t_transcribe, 3)

            if isinstance(result, dict):
                detected_language = result.get("language")
                raw_segments = result.get("segments", [])
                if isinstance(raw_segments, list):
                    full_text, segments, mean_avg_logprob = summarize_segments(raw_segments)
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")

        for w in caught:
            msg = f"{w.category.__name__}: {w.message}"
            if msg not in captured_warnings:
                captured_warnings.append(msg)

    total_seconds = round(time.perf_counter() - start_total, 3)

    return {
        "experiment": f"model_{model_name}_90s",
        "job_id": job_id,
        "audio_s3_key": audio_s3_key,
        "clip_duration_seconds": clip_duration_seconds,
        "settings": {
            "model": model_name,
            "device": "cpu",
            "compute_type": "int8",
            "batch_size": 1,
            "language": None,
            "word_alignment": False,
            "speaker_diarization": False,
        },
        "detected_language": detected_language,
        "transcript": full_text,
        "segment_count": len(segments),
        "mean_avg_logprob": mean_avg_logprob,
        "segments": segments,
        "timing": {
            "model_load_seconds": model_load_seconds,
            "transcribe_seconds": transcribe_seconds,
            "total_execution_seconds": total_seconds,
        },
        "warnings": captured_warnings,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare WhisperX small vs medium on the first 90 seconds of S3 audio."
    )
    parser.add_argument(
        "--job-id",
        default=DEFAULT_JOB_ID,
        help=f"DynamoDB job_id to evaluate (default: {DEFAULT_JOB_ID}).",
    )
    args = parser.parse_args(argv)
    job_id = args.job_id.strip()

    try:
        import whisperx  # type: ignore[import-not-found]
    except ImportError as exc:
        print(
            f"ERROR: Run this script using backend/.venv-whisper/Scripts/python.exe ({exc})",
            file=sys.stderr,
        )
        return 1

    with tempfile.TemporaryDirectory(prefix="andaaz_se_90s_compare_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        full_wav = tmp_path / "full_audio.wav"
        clipped_wav = tmp_path / "clip_90s.wav"

        print(f"[1/4] Fetching job {job_id} from DynamoDB and downloading audio from S3...")
        audio_s3_key = fetch_audio_from_aws(job_id, full_wav)
        full_duration = measure_wav_duration_seconds(full_wav)
        print(f"      Downloaded {audio_s3_key} (full duration: {full_duration}s)")

        print(f"[2/4] Slicing first {CLIP_DURATION_SECONDS}s using FFmpeg (-c copy)...")
        clip_duration = extract_first_n_seconds_wav(full_wav, clipped_wav, CLIP_DURATION_SECONDS)
        print(
            f"      Clip ready ({clipped_wav.stat().st_size} bytes, actual duration: {clip_duration}s)"
        )

        audio_array = whisperx.load_audio(str(clipped_wav))

        print("[3/4] Running Experiment A (model='small', cpu, int8, batch_size=1, language=None)...")
        exp_small = run_model_experiment(
            model_name="small",
            job_id=job_id,
            audio_s3_key=audio_s3_key,
            clip_duration_seconds=clip_duration,
            audio_array=audio_array,
        )

        print("[4/4] Running Experiment B (model='medium', cpu, int8, batch_size=1, language=None)...")
        exp_medium = run_model_experiment(
            model_name="medium",
            job_id=job_id,
            audio_s3_key=audio_s3_key,
            clip_duration_seconds=clip_duration,
            audio_array=audio_array,
        )

    DEFAULT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_small = DEFAULT_OUTPUT_DIR / "medium_comparison_small_90s.json"
    out_medium = DEFAULT_OUTPUT_DIR / "medium_comparison_medium_90s.json"
    out_small.write_text(json.dumps(exp_small, indent=2, ensure_ascii=False), encoding="utf-8")
    out_medium.write_text(json.dumps(exp_medium, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\nComparison Report (First 90s)")
    print("=" * 72)
    for label, res, path in [
        ("Experiment A (small) ", exp_small, out_small),
        ("Experiment B (medium)", exp_medium, out_medium),
    ]:
        print(f"{label}:")
        print(f"  Detected language : {res['detected_language']}")
        print(f"  Segments          : {res['segment_count']}")
        print(f"  Mean avg_logprob  : {res['mean_avg_logprob']}")
        print(f"  Model load (s)    : {res['timing']['model_load_seconds']}")
        print(f"  Transcribe (s)    : {res['timing']['transcribe_seconds']}")
        print(f"  Total time (s)    : {res['timing']['total_execution_seconds']}")
        print(f"  Errors            : {res['errors'] or 'None'}")
        print(f"  Warnings count    : {len(res['warnings'])}")
        print(f"  Output JSON       : {path}")
        print(f"  Transcript        : {res['transcript']}")
        print("-" * 72)

    return 0 if not exp_small["errors"] and not exp_medium["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
