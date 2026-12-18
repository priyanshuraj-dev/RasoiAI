"""End-to-end backend processing pipeline orchestrator for Andaaz Se."""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import BACKEND_DIR, Settings, settings
from app.services.dynamodb_service import (
    DynamoDBConfigurationError,
    DynamoDBService,
    DynamoDBServiceError,
    InvalidStatusTransitionError,
    JobConflictError,
    JobNotFoundError,
    get_dynamodb_service,
)
from app.services.frame_extraction_service import (
    FrameExtractionService,
    get_frame_extraction_service,
)
from app.services.fusion_service import RecipeFusionService
from app.services.preprocessing_service import (
    InvalidVideoError,
    PreprocessingService,
    get_preprocessing_service,
)
from app.services.recipe_extraction_service import (
    RecipeExtractionService,
    load_gemini_credentials,
)
from app.services.s3_service import S3Service, get_s3_service
from app.services.structured_recipe_service import StructuredRecipeService
from app.services.visual_analysis_service import VisualAnalysisService

SCRIPTS_DIR = BACKEND_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from correct_transcript_with_llm import (  # noqa: E402
    call_gemini_generate_content,
    run_transcript_correction,
)
from prepare_transcript_correction import build_context_correction_payload  # noqa: E402

logger = logging.getLogger(__name__)

_DEFAULT_WHISPER_PYTHON = BACKEND_DIR / ".venv-whisper" / "Scripts" / "python.exe"
_WHISPER_HELPER_SCRIPT = SCRIPTS_DIR / "transcribe_audio_whisperx.py"
_DEFAULT_WHISPER_MODEL = "medium"
_DEFAULT_FRAME_INTERVAL_SECONDS = 5.0
_DEFAULT_VISUAL_BATCH_SIZE = 8
_MAX_ERROR_MESSAGE_CHARS = 500
_WHISPERX_TIMEOUT_SECONDS = 3600

WhisperXRunner = Callable[..., dict[str, Any]]
CorrectionLlmCaller = Callable[[str, str], str]


class WhisperXTranscriptionError(RuntimeError):
    """Raised when isolated WhisperX transcription fails."""


@dataclass(frozen=True)
class PipelineExecutionResult:
    """Summary returned after end-to-end job processing completes."""

    job_id: str
    status: str
    recipe_title: str
    recipe_s3_key: str
    artifacts: dict[str, str]
    ingredient_count: int
    step_count: int
    verification_status: str


def _derive_recipe_title(filename: str, explicit_title: str | None = None) -> str:
    """Resolve explicit recipe title or format a clean fallback from the uploaded video filename."""
    if explicit_title and explicit_title.strip():
        return explicit_title.strip()
    stem = Path(filename).stem
    # Strip downloader site prefixes (e.g., 'vidssave.com ', 'vidssave_com_', 'y2mate.com - ', 'video_').
    stem = re.sub(
        r"^(?:[a-z0-9-]+\.(?:com|net|org|in|io|app|tv|me)\s*[-–—_|:\s]*|(?:vidssave_com|video|upload|download|clip)[_\-]+)",
        "",
        stem,
        flags=re.IGNORECASE,
    )
    # Strip trailing video resolution / encoding tags (whether separated or sole remaining token).
    stem = re.sub(
        r"(?:(?:^|[\s_\-\[\(]+)(?:240p|360p|480p|720p|1080p|1440p|2160p|4k|hd|uhd|fhd|h264|x264|webrip)[\]\)]*)+$",
        "",
        stem,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"[_\-]+", " ", stem)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .|:-")
    return cleaned or "Untitled Cooking Recipe"


def _format_safe_error(stage: str, exc: Exception) -> str:
    """Build a bounded, secret-free error message for DynamoDB error_message storage."""
    raw = str(exc).strip() or type(exc).__name__
    sanitized = re.sub(r"https?://\S+", "[redacted-url]", raw)
    msg = f"Stage '{stage}' failed ({type(exc).__name__}): {sanitized}"
    if len(msg) > _MAX_ERROR_MESSAGE_CHARS:
        return msg[: _MAX_ERROR_MESSAGE_CHARS - 3] + "..."
    return msg


def run_whisperx_via_venv(
    *,
    wav_path: Path,
    job_id: str,
    audio_s3_key: str,
    model_name: str = _DEFAULT_WHISPER_MODEL,
    language: str | None = None,
    whisper_python_path: Path = _DEFAULT_WHISPER_PYTHON,
    helper_script_path: Path = _WHISPER_HELPER_SCRIPT,
) -> dict[str, Any]:
    """Execute WhisperX inside backend/.venv-whisper on a temporary WAV file."""
    if not whisper_python_path.exists():
        raise WhisperXTranscriptionError(
            f"WhisperX Python environment not found at '{whisper_python_path.name}'."
        )
    if not helper_script_path.exists():
        raise WhisperXTranscriptionError(
            f"WhisperX helper script not found: {helper_script_path.name}"
        )

    with tempfile.TemporaryDirectory(prefix="andaaz_se_whisper_out_") as out_dir:
        out_json_path = Path(out_dir) / "whisperx_output.json"
        cmd = [
            str(whisper_python_path),
            str(helper_script_path),
            "--wav",
            str(wav_path),
            "--output",
            str(out_json_path),
            "--job-id",
            job_id,
            "--audio-s3-key",
            audio_s3_key,
            "--model",
            model_name,
        ]
        if language:
            cmd.extend(["--language", language])

        proc = subprocess.run(
            cmd,
            cwd=str(BACKEND_DIR),
            capture_output=True,
            text=True,
            check=False,
            timeout=_WHISPERX_TIMEOUT_SECONDS,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
            raise WhisperXTranscriptionError(f"WhisperX subprocess failed: {err}")

        if not out_json_path.exists() or out_json_path.stat().st_size <= 0:
            raise WhisperXTranscriptionError("WhisperX produced no transcript JSON output.")

        payload = json.loads(out_json_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("segments"), list):
            raise WhisperXTranscriptionError("WhisperX JSON output is missing 'segments'.")
        return payload


class PipelineService:
    """Orchestrates all 10 Andaaz Se processing stages from uploaded job to stored final recipe."""

    def __init__(
        self,
        *,
        app_settings: Settings | None = None,
        s3_service: S3Service | None = None,
        dynamodb_service: DynamoDBService | None = None,
        preprocessing_service: PreprocessingService | None = None,
        frame_extraction_service: FrameExtractionService | None = None,
        visual_analysis_service: VisualAnalysisService | None = None,
        recipe_extraction_service: RecipeExtractionService | None = None,
        fusion_service: RecipeFusionService | None = None,
        structured_recipe_service: StructuredRecipeService | None = None,
        whisperx_runner: WhisperXRunner | None = None,
        correction_llm_caller: CorrectionLlmCaller | None = None,
    ) -> None:
        self._settings = app_settings or settings
        self._s3_service = s3_service or get_s3_service()
        self._dynamodb_service = dynamodb_service or get_dynamodb_service()
        self._preprocessing_service = preprocessing_service or PreprocessingService(
            s3_service=self._s3_service,
            dynamodb_service=self._dynamodb_service,
            app_settings=self._settings,
        )
        self._frame_extraction_service = frame_extraction_service or FrameExtractionService(
            s3_service=self._s3_service,
            dynamodb_service=self._dynamodb_service,
            app_settings=self._settings,
        )
        self._visual_analysis_service = visual_analysis_service or VisualAnalysisService(
            s3_service=self._s3_service,
            app_settings=self._settings,
        )
        self._recipe_extraction_service = recipe_extraction_service or RecipeExtractionService(
            app_settings=self._settings,
        )
        self._fusion_service = fusion_service or RecipeFusionService()
        self._structured_recipe_service = structured_recipe_service or StructuredRecipeService(
            app_settings=self._settings,
        )
        self._whisperx_runner = whisperx_runner or run_whisperx_via_venv
        self._correction_llm_caller = correction_llm_caller

    def _safe_mark_failed(self, job_id: str, stage: str, exc: Exception) -> None:
        try:
            self._dynamodb_service.fail_pipeline(
                job_id=job_id,
                stage=stage,
                error_message=_format_safe_error(stage, exc),
            )
        except Exception as db_exc:
            logger.warning(
                "Unable to persist pipeline failure in DynamoDB (%s).",
                type(db_exc).__name__,
            )

    def _resolve_correction_caller(self) -> tuple[str, CorrectionLlmCaller]:
        if self._correction_llm_caller is not None:
            model_name = (self._settings.gemini_model or "gemini-3-flash-preview").strip()
            return model_name, self._correction_llm_caller

        api_key, model_name = load_gemini_credentials(self._settings)

        def caller(system_instruction: str, user_prompt: str) -> str:
            return call_gemini_generate_content(
                api_key=api_key,
                model_name=model_name,
                system_instruction=system_instruction,
                user_prompt=user_prompt,
            )

        return model_name, caller

    def run_job(
        self,
        job_id: str,
        *,
        recipe_title: str | None = None,
        whisperx_model: str = _DEFAULT_WHISPER_MODEL,
        whisperx_language: str | None = None,
        frame_interval_seconds: float = _DEFAULT_FRAME_INTERVAL_SECONDS,
        visual_batch_size: int = _DEFAULT_VISUAL_BATCH_SIZE,
        locked_job: dict[str, Any] | None = None,
    ) -> PipelineExecutionResult:
        """Execute all processing stages end-to-end for a valid uploaded/queued job."""
        # Stage 1 & 2: Acquire atomic DynamoDB lock + download video + extract audio & metadata.
        # begin_preprocessing verifies status in {uploaded, queued}, blocking duplicates.
        preprocessed_job = self._preprocessing_service.preprocess_job(
            job_id,
            locked_job=locked_job,
        )

        source_s3_key = str(preprocessed_job.get("s3_object_key", "")).strip()
        audio_s3_key = str(preprocessed_job.get("audio_s3_key") or f"processed/{job_id}/audio.wav")
        metadata_s3_key = str(
            preprocessed_job.get("metadata_s3_key") or f"processed/{job_id}/metadata.json"
        )
        filename = str(preprocessed_job.get("filename") or f"{job_id}.mp4")
        video_metadata = preprocessed_job.get("video_metadata") or {}
        raw_duration = video_metadata.get("duration")

        resolved_title = _derive_recipe_title(filename, recipe_title)
        artifacts: dict[str, str] = {
            "source_video": source_s3_key,
            "audio": audio_s3_key,
            "metadata": metadata_s3_key,
        }
        current_stage = "transcription"

        try:
            with tempfile.TemporaryDirectory(prefix="andaaz_se_pipeline_") as tmp_dir:
                tmp_path = Path(tmp_dir)

                # Stage 3: WhisperX transcription (in isolated .venv-whisper via runner).
                current_stage = "transcription"
                self._dynamodb_service.update_pipeline_stage(
                    job_id=job_id,
                    stage=current_stage,
                    extra_attributes={"artifacts": dict(artifacts)},
                )
                local_wav_path = tmp_path / "audio.wav"
                self._s3_service.download_file(audio_s3_key, local_wav_path)
                whisperx_payload = self._whisperx_runner(
                    wav_path=local_wav_path,
                    job_id=job_id,
                    audio_s3_key=audio_s3_key,
                    model_name=whisperx_model,
                    language=whisperx_language,
                )
                if local_wav_path.exists():
                    local_wav_path.unlink(missing_ok=True)

                raw_transcript_key = f"processed/{job_id}/transcript_raw.json"
                self._s3_service.upload_json(whisperx_payload, raw_transcript_key)
                artifacts["transcript_raw"] = raw_transcript_key

                # Stage 4: Context preparation + LLM transcript correction.
                current_stage = "transcript_correction"
                self._dynamodb_service.update_pipeline_stage(
                    job_id=job_id,
                    stage=current_stage,
                    extra_attributes={"artifacts": dict(artifacts)},
                )
                context_payload = build_context_correction_payload(
                    whisperx_payload,
                    source_path=raw_transcript_key,
                )
                context_payload["metadata"]["job_id"] = job_id
                context_payload["metadata"]["recipe_title"] = resolved_title
                if resolved_title.lower() != "paneer lababdar":
                    context_payload["recipe_title_terms"] = {
                        "note": "No recipe-specific pre-seeded glossary used for arbitrary video titles.",
                        "terms": [],
                    }
                context_key = f"processed/{job_id}/transcript_context.json"
                self._s3_service.upload_json(context_payload, context_key)
                artifacts["transcript_context"] = context_key

                correction_model, correction_caller = self._resolve_correction_caller()
                corrected_transcript = run_transcript_correction(
                    context_payload,
                    model_name=correction_model,
                    llm_caller=correction_caller,
                )
                corrected_transcript_dict = corrected_transcript.model_dump(mode="json")
                corrected_key = f"processed/{job_id}/transcript_corrected.json"
                self._s3_service.upload_json(corrected_transcript_dict, corrected_key)
                artifacts["transcript_corrected"] = corrected_key

                # Stage 5a: Full-duration frame extraction to private S3.
                current_stage = "frame_extraction"
                self._dynamodb_service.update_pipeline_stage(
                    job_id=job_id,
                    stage=current_stage,
                    extra_attributes={"artifacts": dict(artifacts)},
                )
                if raw_duration is None or float(raw_duration) <= 0:
                    raise InvalidVideoError(
                        "Preprocessed video metadata is missing a positive duration for frame extraction."
                    )
                frame_extract_result = self._frame_extraction_service.extract_and_upload_frames(
                    job_id=job_id,
                    source_s3_key=source_s3_key,
                    start_seconds=0.0,
                    end_seconds=float(raw_duration),
                    interval_seconds=frame_interval_seconds,
                )
                frames_prefix = str(
                    frame_extract_result.get("frames_prefix") or f"processed/{job_id}/frames/"
                )
                manifest_key = str(
                    frame_extract_result.get("manifest_s3_key")
                    or f"{frames_prefix}frames_manifest.json"
                )
                artifacts["frames_manifest"] = manifest_key

                # Stage 5b: Batched Gemini multimodal visual analysis.
                current_stage = "visual_analysis"
                self._dynamodb_service.update_pipeline_stage(
                    job_id=job_id,
                    stage=current_stage,
                    extra_attributes={"artifacts": dict(artifacts)},
                )
                visual_result = self._visual_analysis_service.analyze_s3_frames(
                    job_id=job_id,
                    frames_prefix=frames_prefix,
                    batch_size=visual_batch_size,
                )
                visual_dict = visual_result.model_dump(mode="json")
                visual_key = f"processed/{job_id}/visual_observations.json"
                self._s3_service.upload_json(visual_dict, visual_key)
                artifacts["visual_observations"] = visual_key

                # Stage 6: Audio-derived recipe draft extraction.
                current_stage = "audio_recipe_draft"
                self._dynamodb_service.update_pipeline_stage(
                    job_id=job_id,
                    stage=current_stage,
                    extra_attributes={"artifacts": dict(artifacts)},
                )
                audio_draft = self._recipe_extraction_service.extract_recipe(
                    corrected_transcript_dict,
                    full_duration_mode=True,
                )
                audio_draft_dict = audio_draft.model_dump(mode="json")
                audio_draft_key = f"processed/{job_id}/audio_recipe_draft.json"
                self._s3_service.upload_json(audio_draft_dict, audio_draft_key)
                artifacts["audio_recipe_draft"] = audio_draft_key

                # Stage 7: Deterministic audio-video evidence fusion.
                current_stage = "evidence_fusion"
                self._dynamodb_service.update_pipeline_stage(
                    job_id=job_id,
                    stage=current_stage,
                    extra_attributes={"artifacts": dict(artifacts)},
                )
                fusion_result = self._fusion_service.fuse_data(
                    transcript_data=corrected_transcript_dict,
                    recipe_draft_data=audio_draft_dict,
                    visual_observations_data=visual_dict,
                )
                fusion_dict = fusion_result.model_dump(mode="json")
                fusion_key = f"processed/{job_id}/fusion.json"
                self._s3_service.upload_json(fusion_dict, fusion_key)
                artifacts["fusion"] = fusion_key

                # Stage 8: Hybrid final structured recipe generation (1 Gemini call + grounding).
                current_stage = "recipe_generation"
                self._dynamodb_service.update_pipeline_stage(
                    job_id=job_id,
                    stage=current_stage,
                    extra_attributes={"artifacts": dict(artifacts)},
                )
                final_recipe = self._structured_recipe_service.generate_recipe(
                    fusion_result,
                    recipe_title=resolved_title,
                )
                final_recipe_dict = final_recipe.model_dump(mode="json")

                # Stage 9: Upload final recipe JSON privately to S3.
                current_stage = "artifact_upload"
                final_recipe_key = f"processed/{job_id}/final_recipe.json"
                self._s3_service.upload_json(final_recipe_dict, final_recipe_key)
                artifacts["final_recipe"] = final_recipe_key

                # Stage 10: Persist completion & S3 key pointers in DynamoDB (keep item compact).
                current_stage = "completed"
                recipe_summary = {
                    "recipe_title": final_recipe.recipe_title,
                    "verification_status": final_recipe.verification_status,
                    "ingredient_count": len(final_recipe.ingredients),
                    "intermediate_mixture_count": len(final_recipe.intermediate_mixtures),
                    "step_count": len(final_recipe.numbered_instructions),
                    "recipe_s3_key": final_recipe_key,
                }
                self._dynamodb_service.complete_pipeline(
                    job_id=job_id,
                    recipe_s3_key=final_recipe_key,
                    artifacts=artifacts,
                    recipe_summary=recipe_summary,
                )

                return PipelineExecutionResult(
                    job_id=job_id,
                    status="completed",
                    recipe_title=final_recipe.recipe_title,
                    recipe_s3_key=final_recipe_key,
                    artifacts=artifacts,
                    ingredient_count=len(final_recipe.ingredients),
                    step_count=len(final_recipe.numbered_instructions),
                    verification_status=final_recipe.verification_status,
                )
        except (DynamoDBConfigurationError, JobConflictError, JobNotFoundError, InvalidStatusTransitionError):
            raise
        except Exception as exc:
            self._safe_mark_failed(job_id, current_stage, exc)
            raise


def get_pipeline_service() -> PipelineService:
    """Return a PipelineService wired to application settings and default AWS services."""
    return PipelineService(app_settings=settings)
