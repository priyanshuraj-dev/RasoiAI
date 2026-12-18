"""Standalone WhisperX smoke test script (uses backend/.venv-whisper).

Experiment only: retrieves an existing DynamoDB job's `audio_s3_key`, downloads
its WAV audio to a temporary directory via the existing backend S3/DynamoDB
services (invoked via backend/.venv), runs WhisperX `small` (`cpu`, `int8`,
`batch_size=1`, `language="hi"`), saves the transcript JSON locally, and cleans
up the downloaded WAV file.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_JOB_ID = "683c8169-a4b1-4d47-b43a-b3a7d0856ffb"
BACKEND_DIR = Path(__file__).resolve().parents[1]
BACKEND_VENV_PYTHON = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent / "output"


def fetch_audio_from_aws(job_id: str, wav_destination: Path) -> str:
    """Reuse existing backend DynamoDBService and S3Service via backend/.venv."""
    if not BACKEND_VENV_PYTHON.exists():
        raise RuntimeError(
            f"Expected backend Python environment at {BACKEND_VENV_PYTHON}, but it was not found."
        )

    helper_code = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from app.services.dynamodb_service import DynamoDBService\n"
        "from app.services.s3_service import S3Service\n"
        "job_id, dest = sys.argv[1], Path(sys.argv[2])\n"
        "job = DynamoDBService().get_job(job_id, consistent_read=True)\n"
        "audio_s3_key = job.get('audio_s3_key')\n"
        "if not audio_s3_key:\n"
        "    raise RuntimeError(f'Job {job_id} has no audio_s3_key in DynamoDB.')\n"
        "S3Service().download_file(audio_s3_key, dest)\n"
        "print(json.dumps({'audio_s3_key': audio_s3_key}))\n"
    )

    proc = subprocess.run(
        [str(BACKEND_VENV_PYTHON), "-c", helper_code, job_id, str(wav_destination)],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        err_detail = (proc.stderr or proc.stdout or "Unknown AWS download failure.").strip()
        raise RuntimeError(f"Failed to retrieve/download S3 audio: {err_detail}")

    try:
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise RuntimeError("Unexpected output from AWS audio download helper.") from exc

    audio_s3_key = str(payload.get("audio_s3_key", "")).strip()
    if not audio_s3_key:
        raise RuntimeError("Retrieved audio_s3_key was empty.")

    if not wav_destination.exists() or wav_destination.stat().st_size <= 0:
        raise RuntimeError("Downloaded WAV file is missing or empty.")

    return audio_s3_key


def run_whisperx_smoke_test(
    *,
    job_id: str,
    language: str,
    output_path: Path,
) -> dict[str, object]:
    """Download job audio temporarily, transcribe with WhisperX small, and save JSON."""
    try:
        import whisperx  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "whisperx is not installed in this Python interpreter. "
            "Run this script using backend/.venv-whisper/Scripts/python.exe."
        ) from exc

    with tempfile.TemporaryDirectory(prefix="andaaz_se_whisperx_") as tmp_dir:
        wav_path = Path(tmp_dir) / "audio.wav"
        print(f"[1/4] Fetching job {job_id} and downloading S3 audio...")
        audio_s3_key = fetch_audio_from_aws(job_id, wav_path)
        print(f"      Downloaded {audio_s3_key} ({wav_path.stat().st_size} bytes)")

        print("[2/4] Loading WhisperX model (small, cpu, int8)...")
        try:
            model = whisperx.load_model(
                "small",
                device="cpu",
                compute_type="int8",
                language=language,
            )
        except Exception as exc:
            raise RuntimeError(f"Failed to load WhisperX small model: {exc}") from exc

        print(f"[3/4] Transcribing audio (batch_size=1, language={language})...")
        try:
            audio = whisperx.load_audio(str(wav_path))
            result = model.transcribe(audio, batch_size=1, language=language)
        except Exception as exc:
            raise RuntimeError(f"WhisperX transcription failed: {exc}") from exc

    # Verify temporary WAV file has been cleaned up with the temp directory.
    if wav_path.exists():
        wav_path.unlink(missing_ok=True)

    segments = result.get("segments", []) if isinstance(result, dict) else []
    detected_language = (
        result.get("language") if isinstance(result, dict) else None
    ) or language
    transcript_text = " ".join(
        str(seg.get("text", "")).strip()
        for seg in segments
        if isinstance(seg, dict) and seg.get("text")
    ).strip()

    output_payload: dict[str, object] = {
        "job_id": job_id,
        "audio_s3_key": audio_s3_key,
        "model": "small",
        "device": "cpu",
        "compute_type": "int8",
        "batch_size": 1,
        "requested_language": language,
        "detected_language": detected_language,
        "text": transcript_text,
        "segments": segments,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(output_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print("[4/4] Transcription complete.")
    print(f"      Detected language: {detected_language}")
    print(f"      Transcript text:   {transcript_text or '(empty)'}")
    print(f"      Saved JSON output: {output_path}")
    return output_payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Standalone WhisperX smoke test using extracted S3 WAV audio."
    )
    parser.add_argument(
        "--job-id",
        default=DEFAULT_JOB_ID,
        help=f"DynamoDB job_id to transcribe (default: {DEFAULT_JOB_ID}).",
    )
    parser.add_argument(
        "--language",
        default="hi",
        help="Language code passed to WhisperX (default: hi).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional output JSON path.",
    )
    args = parser.parse_args(argv)

    output_path = args.output or (DEFAULT_OUTPUT_DIR / f"{args.job_id}_transcript.json")
    try:
        run_whisperx_smoke_test(
            job_id=args.job_id.strip(),
            language=args.language.strip(),
            output_path=output_path,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
