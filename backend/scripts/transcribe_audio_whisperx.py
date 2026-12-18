"""Isolated WhisperX transcription helper executed under backend/.venv-whisper.

Takes a temporary local WAV audio path, runs WhisperX without modifying existing
experiment scripts or algorithms, and writes a structured transcript JSON file.
"""

from __future__ import annotations

import argparse
import json
import sys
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


def transcribe_wav_file(
    *,
    wav_path: Path,
    job_id: str,
    audio_s3_key: str,
    model_name: str = "medium",
    language: str | None = None,
    batch_size: int = 1,
) -> dict[str, Any]:
    """Transcribe a local WAV file with WhisperX using existing segment normalization."""
    try:
        import whisperx  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "whisperx is not installed in this Python interpreter. "
            "Execute this script with backend/.venv-whisper/Scripts/python.exe."
        ) from exc

    if not wav_path.exists() or wav_path.stat().st_size <= 44:
        raise RuntimeError("Audio WAV file is missing or contains no samples.")

    audio_duration_seconds = measure_wav_duration_seconds(wav_path)
    started_total = time.perf_counter()
    captured_warnings: list[str] = []

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        t_load = time.perf_counter()
        model = whisperx.load_model(
            model_name,
            device="cpu",
            compute_type="int8",
            language=language,
        )
        model_load_seconds = round(time.perf_counter() - t_load, 3)

        t_transcribe = time.perf_counter()
        audio_array = whisperx.load_audio(str(wav_path))
        result = model.transcribe(audio_array, batch_size=batch_size, language=language)
        transcribe_seconds = round(time.perf_counter() - t_transcribe, 3)

        for w in caught:
            msg = f"{w.category.__name__}: {w.message}"
            if msg not in captured_warnings:
                captured_warnings.append(msg)

    raw_segments = result.get("segments", []) if isinstance(result, dict) else []
    detected_language = (
        result.get("language") if isinstance(result, dict) else None
    ) or language
    full_text, normalized_segments, mean_avg_logprob = summarize_segments(
        raw_segments if isinstance(raw_segments, list) else []
    )
    total_seconds = round(time.perf_counter() - started_total, 3)

    return {
        "job_id": job_id,
        "audio_s3_key": audio_s3_key,
        "audio_duration_seconds": audio_duration_seconds,
        "settings": {
            "model": model_name,
            "device": "cpu",
            "compute_type": "int8",
            "batch_size": batch_size,
            "language": language,
            "word_alignment": False,
            "speaker_diarization": False,
        },
        "detected_language": detected_language,
        "transcript": full_text,
        "segment_count": len(normalized_segments),
        "mean_avg_logprob": mean_avg_logprob,
        "segments": normalized_segments,
        "timing": {
            "model_load_seconds": model_load_seconds,
            "transcribe_seconds": transcribe_seconds,
            "total_execution_seconds": total_seconds,
        },
        "warnings": captured_warnings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Transcribe a local WAV file via WhisperX in .venv-whisper."
    )
    parser.add_argument("--wav", type=Path, required=True, help="Local WAV file path.")
    parser.add_argument("--output", type=Path, required=True, help="Output JSON file path.")
    parser.add_argument("--job-id", required=True, help="Associated DynamoDB job_id.")
    parser.add_argument("--audio-s3-key", required=True, help="Source audio S3 object key.")
    parser.add_argument(
        "--model",
        default="medium",
        help="WhisperX model name (default: medium).",
    )
    parser.add_argument(
        "--language",
        default=None,
        help="Optional language code; omit for automatic language detection.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=1,
        help="WhisperX batch size (default: 1).",
    )
    args = parser.parse_args(argv)

    try:
        payload = transcribe_wav_file(
            wav_path=args.wav,
            job_id=args.job_id.strip(),
            audio_s3_key=args.audio_s3_key.strip(),
            model_name=args.model.strip(),
            language=args.language.strip() if args.language else None,
            batch_size=args.batch_size,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
