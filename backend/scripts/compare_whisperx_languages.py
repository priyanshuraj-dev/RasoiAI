"""Controlled WhisperX language comparison experiment (uses backend/.venv-whisper).

Reuses AWS download helper logic from test_whisperx.py without modifying
FastAPI routes, backend services, DynamoDB records, or S3 objects.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import warnings
import wave
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from test_whisperx import DEFAULT_OUTPUT_DIR, fetch_audio_from_aws  # noqa: E402

DEFAULT_JOB_ID = "c8f8835e-3333-493b-91e1-fa51f8c28723"
MIN_AUDIO_DURATION_SECONDS = 30.0


def measure_wav_duration_seconds(wav_path: Path) -> float:
    """Measure exact duration of a PCM WAV file using Python's wave module."""
    with wave.open(str(wav_path), "rb") as wav_file:
        frame_rate = wav_file.getframerate()
        frame_count = wav_file.getnframes()
        if frame_rate <= 0:
            raise RuntimeError("Invalid WAV sample rate (<= 0).")
        return round(frame_count / float(frame_rate), 3)


def summarize_segments(raw_segments: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]], float | None]:
    """Normalize segment records and compute average logprob across segments if available."""
    normalized: list[dict[str, Any]] = []
    logprobs: list[float] = []
    text_parts: list[str] = []

    for seg in raw_segments:
        if not isinstance(seg, dict):
            continue
        seg_text = str(seg.get("text", "")).strip()
        if seg_text:
            text_parts.append(seg_text)

        entry: dict[str, Any] = {
            "start": seg.get("start"),
            "end": seg.get("end"),
            "text": seg_text,
        }
        if "avg_logprob" in seg and seg["avg_logprob"] is not None:
            logprob_val = float(seg["avg_logprob"])
            entry["avg_logprob"] = logprob_val
            logprobs.append(logprob_val)
        normalized.append(entry)

    mean_logprob = round(sum(logprobs) / len(logprobs), 4) if logprobs else None
    return " ".join(text_parts).strip(), normalized, mean_logprob


def run_single_experiment(
    *,
    experiment_name: str,
    job_id: str,
    audio_s3_key: str,
    audio_duration_seconds: float,
    audio_array: Any,
    language: str | None,
) -> dict[str, Any]:
    """Run one controlled WhisperX pass (small, cpu, int8, batch_size=1)."""
    import whisperx  # type: ignore[import-not-found]

    captured_warnings: list[str] = []
    errors: list[str] = []

    start_total = time.perf_counter()
    detected_language: str | None = None
    segments: list[dict[str, Any]] = []
    full_text = ""
    mean_avg_logprob: float | None = None
    model_load_seconds = 0.0
    transcribe_seconds = 0.0

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            t_load_start = time.perf_counter()
            model = whisperx.load_model(
                "small",
                device="cpu",
                compute_type="int8",
                language=language,
            )
            model_load_seconds = round(time.perf_counter() - t_load_start, 3)

            t_transcribe_start = time.perf_counter()
            result = model.transcribe(audio_array, batch_size=1, language=language)
            transcribe_seconds = round(time.perf_counter() - t_transcribe_start, 3)

            if isinstance(result, dict):
                detected_language = result.get("language") or language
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
        "experiment": experiment_name,
        "job_id": job_id,
        "audio_s3_key": audio_s3_key,
        "audio_duration_seconds": audio_duration_seconds,
        "settings": {
            "model": "small",
            "device": "cpu",
            "compute_type": "int8",
            "batch_size": 1,
            "requested_language": language,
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
        description="Run controlled WhisperX forced-hi vs auto-language comparison."
    )
    parser.add_argument(
        "--job-id",
        default=DEFAULT_JOB_ID,
        help=f"DynamoDB job_id to test (default: {DEFAULT_JOB_ID}).",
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

    with tempfile.TemporaryDirectory(prefix="andaaz_se_compare_") as tmp_dir:
        wav_path = Path(tmp_dir) / "audio.wav"
        print(f"[1/4] Retrieving job {job_id} from DynamoDB and downloading audio from S3...")
        audio_s3_key = fetch_audio_from_aws(job_id, wav_path)
        wav_size_bytes = wav_path.stat().st_size
        actual_duration = measure_wav_duration_seconds(wav_path)
        print(f"      Audio key: {audio_s3_key}")
        print(f"      WAV size:  {wav_size_bytes} bytes | Actual duration: {actual_duration}s")

        if actual_duration <= MIN_AUDIO_DURATION_SECONDS:
            print(
                f"ERROR: Audio duration ({actual_duration}s) is not greater than {MIN_AUDIO_DURATION_SECONDS}s.",
                file=sys.stderr,
            )
            return 1

        print("      Duration check passed (> 30s). Loading audio array...")
        audio_array = whisperx.load_audio(str(wav_path))

        print("[2/4] Running Experiment A: Forced Hindi (language='hi')...")
        exp_a = run_single_experiment(
            experiment_name="forced_hi",
            job_id=job_id,
            audio_s3_key=audio_s3_key,
            audio_duration_seconds=actual_duration,
            audio_array=audio_array,
            language="hi",
        )

        print("[3/4] Running Experiment B: Automatic language detection (language=None)...")
        exp_b = run_single_experiment(
            experiment_name="auto_language",
            job_id=job_id,
            audio_s3_key=audio_s3_key,
            audio_duration_seconds=actual_duration,
            audio_array=audio_array,
            language=None,
        )

    DEFAULT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_a = DEFAULT_OUTPUT_DIR / f"{job_id}_forced_hi.json"
    out_b = DEFAULT_OUTPUT_DIR / f"{job_id}_auto_language.json"
    out_a.write_text(json.dumps(exp_a, indent=2, ensure_ascii=False), encoding="utf-8")
    out_b.write_text(json.dumps(exp_b, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n[4/4] Comparison Report")
    print("=" * 72)
    for label, res, path in [
        ("Experiment A (Forced 'hi')", exp_a, out_a),
        ("Experiment B (Auto None)  ", exp_b, out_b),
    ]:
        print(f"{label}:")
        print(f"  Detected language : {res['detected_language']}")
        print(f"  Segments          : {res['segment_count']}")
        print(f"  Mean avg_logprob  : {res['mean_avg_logprob']}")
        print(f"  Total time (s)    : {res['timing']['total_execution_seconds']}")
        print(f"  Errors            : {res['errors'] or 'None'}")
        print(f"  Warnings count    : {len(res['warnings'])}")
        print(f"  Output JSON       : {path}")
        preview = res["transcript"][:280] + ("..." if len(res["transcript"]) > 280 else "")
        print(f"  Transcript preview: {preview}")
        print("-" * 72)

    return 0 if not exp_a["errors"] and not exp_b["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
