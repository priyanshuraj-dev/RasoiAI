"""Unit tests for the end-to-end Andaaz Se backend pipeline orchestrator."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError

from app.cli import run_pipeline
from app.core.config import Settings
from app.services.dynamodb_service import (
    DynamoDBService,
    InvalidStatusTransitionError,
    JobConflictError,
    JobNotFoundError,
)
from app.services.frame_extraction_service import FrameExtractionService
from app.services.pipeline_service import (
    PipelineExecutionResult,
    PipelineService,
    WhisperXTranscriptionError,
)
from app.services.preprocessing_service import PreprocessingService
from app.services.recipe_extraction_service import RecipeExtractionService
from app.services.s3_service import S3Service
from app.services.structured_recipe_service import StructuredRecipeService
from app.services.visual_analysis_service import VisualAnalysisService

_MINIMAL_JPEG_640X360 = (
    b"\xFF\xD8"
    b"\xFF\xC0\x00\x0B\x08\x01\x68\x02\x80\x01\x01\x11\x00"
    b"\xFF\xD9"
)


def _make_test_settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[arg-type]
        aws_access_key_id="test-key",
        aws_secret_access_key="test-secret",
        aws_region="ap-south-1",
        s3_bucket_name="andaaz-se-test-bucket",
        dynamodb_table_name="andaaz-se-jobs",
        gemini_api_key="test-gemini-key",
        gemini_model="gemini-3-flash-preview",
    )


class InMemoryS3Client:
    """Minimal S3 client double storing private objects in memory."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str | None]] = {}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str | None = None) -> None:
        self.objects[Key] = (Body, ContentType)

    def upload_file(
        self,
        *,
        Filename: str,
        Bucket: str,
        Key: str,
        ExtraArgs: dict[str, str] | None = None,
    ) -> None:
        ctype = (ExtraArgs or {}).get("ContentType")
        self.objects[Key] = (Path(Filename).read_bytes(), ctype)

    def download_file(self, *, Bucket: str, Key: str, Filename: str) -> None:
        if Key not in self.objects:
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "Not Found"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                "GetObject",
            )
        Path(Filename).parent.mkdir(parents=True, exist_ok=True)
        Path(Filename).write_bytes(self.objects[Key][0])


class InMemoryDynamoDBTable:
    """Minimal DynamoDB table double honoring conditional updates used by DynamoDBService."""

    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {}

    def get_item(self, *, Key: dict[str, Any], ConsistentRead: bool = False) -> dict[str, Any]:
        item = self.items.get(Key["job_id"])
        return {"Item": dict(item)} if item is not None else {}

    def update_item(
        self,
        *,
        Key: dict[str, Any],
        UpdateExpression: str,
        ConditionExpression: str,
        ExpressionAttributeValues: dict[str, Any],
        ExpressionAttributeNames: dict[str, str] | None = None,
        ReturnValues: str = "ALL_NEW",
    ) -> dict[str, Any]:
        job_id = Key["job_id"]
        item = self.items.get(job_id)
        if item is None:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

        if "#status = :expected_status" in ConditionExpression:
            expected = ExpressionAttributeValues[":expected_status"]
            if item.get("status") != expected:
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")

        names = ExpressionAttributeNames or {}
        set_part, _, remove_part = UpdateExpression.partition(" REMOVE ")
        set_body = set_part.removeprefix("SET ").strip()
        if set_body:
            for clause in set_body.split(","):
                lhs, rhs = [part.strip() for part in clause.split("=", 1)]
                attr_name = names.get(lhs, lhs)
                item[attr_name] = ExpressionAttributeValues[rhs]

        if remove_part.strip():
            for attr in remove_part.split(","):
                item.pop(attr.strip(), None)

        return {"Attributes": dict(item)}


def _fake_subprocess_runner(
    cmd: list[str],
    **kwargs: Any,
) -> subprocess.CompletedProcess[str]:
    """Simulate FFprobe metadata and FFmpeg WAV/JPEG output without real binaries."""
    exe = cmd[0]
    if exe == "ffprobe":
        probe_out = {
            "format": {"duration": "7.0"},
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 640,
                    "height": 360,
                    "avg_frame_rate": "30/1",
                    "duration": "7.0",
                },
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                },
            ],
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(probe_out), stderr="")

    if exe == "ffmpeg":
        out_path = Path(cmd[-1])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.suffix == ".wav":
            out_path.write_bytes(b"RIFF" + b"\x00" * 128)
        else:
            out_path.write_bytes(_MINIMAL_JPEG_640X360)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    raise AssertionError(f"Unexpected executable: {exe}")


def _build_mocked_pipeline(
    *,
    job_id: str = "job-e2e-001",
    initial_status: str = "uploaded",
    whisperx_runner: Any | None = None,
    vision_caller: Any | None = None,
) -> tuple[PipelineService, InMemoryS3Client, InMemoryDynamoDBTable]:
    settings = _make_test_settings()
    s3_client = InMemoryS3Client()
    source_key = "uploads/123e4567-e89b-12d3-a456-426614174000/Tofu_Masala_480P.mp4"
    s3_client.put_object(Bucket=settings.s3_bucket_name, Key=source_key, Body=b"fake-mp4-bytes")

    table = InMemoryDynamoDBTable()
    table.items[job_id] = {
        "job_id": job_id,
        "filename": "Tofu_Masala_480P.mp4",
        "s3_object_key": source_key,
        "status": initial_status,
        "current_stage": "upload",
        "created_at": "2026-12-18T00:00:00Z",
        "updated_at": "2026-12-18T00:00:00Z",
    }

    s3_service = S3Service(app_settings=settings, client=s3_client)  # type: ignore[arg-type]
    dynamo_service = DynamoDBService(app_settings=settings, table=table)

    preprocessing = PreprocessingService(
        s3_service=s3_service,
        dynamodb_service=dynamo_service,
        app_settings=settings,
        subprocess_runner=_fake_subprocess_runner,
    )
    frame_extraction = FrameExtractionService(
        s3_service=s3_service,
        dynamodb_service=dynamo_service,
        app_settings=settings,
        subprocess_runner=_fake_subprocess_runner,
    )

    def default_whisperx_runner(**kwargs: Any) -> dict[str, Any]:
        assert Path(kwargs["wav_path"]).exists()
        return {
            "job_id": kwargs["job_id"],
            "audio_s3_key": kwargs["audio_s3_key"],
            "audio_duration_seconds": 7.0,
            "settings": {"model": kwargs["model_name"]},
            "detected_language": "en",
            "transcript": "Heat 1 tbsp oil and sauté cubed tofu with 1/2 tsp turmeric powder.",
            "segment_count": 1,
            "segments": [
                {
                    "start": 0.5,
                    "end": 6.5,
                    "text": "Heat 1 tbsp oil and sauté cubed tofu with 1/2 tsp turmeric powder.",
                    "avg_logprob": -0.15,
                }
            ],
        }

    def fake_correction_caller(_sys: str, _prompt: str) -> str:
        return json.dumps(
            {
                "segment_id": 0,
                "original_raw_text": "Heat 1 tbsp oil and sauté cubed tofu with 1/2 tsp turmeric powder.",
                "corrected_text": "Heat 1 tbsp oil and sauté cubed tofu with 1/2 tsp turmeric powder.",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            }
        )

    def default_vision_caller(_sys: str, user_parts: list[dict[str, Any]]) -> str:
        # Respond strictly matching whichever frame IDs/timestamps were passed in this batch.
        prompt_texts = [p.get("text", "") for p in user_parts if "text" in p]
        obs: list[dict[str, Any]] = []
        if any("frame_000000" in t for t in prompt_texts):
            obs.append(
                {
                    "frame_id": "frame_000000",
                    "timestamp_seconds": 0.0,
                    "observation_type": "ingredient",
                    "description": "Text overlay: Oil - 1 tbsp; heating in pan.",
                    "ingredient_name": "Oil",
                    "quantity": 1,
                    "unit": "tbsp",
                    "visible_text": "Oil - 1 tbsp",
                    "confidence": "high",
                    "evidence_source": "text_overlay",
                    "needs_verification": False,
                }
            )
        if any("frame_000005" in t or "frame_000003" in t for t in prompt_texts):
            is_five = any("frame_000005" in t for t in prompt_texts)
            obs.append(
                {
                    "frame_id": "frame_000005" if is_five else "frame_000003",
                    "timestamp_seconds": 5.0 if is_five else 3.0,
                    "observation_type": "ingredient",
                    "description": "Cubed tofu added to sizzling pan.",
                    "ingredient_name": "Tofu",
                    "quantity": None,
                    "unit": None,
                    "visible_text": "Cubed Tofu",
                    "confidence": "high",
                    "evidence_source": "text_overlay",
                    "needs_verification": False,
                }
            )
        return json.dumps({"observations": obs, "unresolved_observations": []})

    visual_service = VisualAnalysisService(
        s3_service=s3_service,
        app_settings=settings,
        vision_caller=vision_caller or default_vision_caller,
        frame_comparator=lambda _a, _b: (25.0, 25.0),
    )

    def fake_audio_draft_caller(_sys: str, _prompt: str) -> str:
        return json.dumps(
            {
                "recipe_title": "Tofu Masala",
                "description": "Quick pan-sautéed tofu with oil and turmeric.",
                "servings": None,
                "preparation_time_minutes": None,
                "cooking_time_minutes": None,
                "ingredients": [
                    {
                        "name": "Oil",
                        "quantity": 1,
                        "unit": "tbsp",
                        "preparation": None,
                        "confidence": "high",
                        "source_segment_ids": [0],
                        "needs_verification": False,
                    },
                    {
                        "name": "Tofu",
                        "quantity": None,
                        "unit": None,
                        "preparation": "cubed",
                        "confidence": "high",
                        "source_segment_ids": [0],
                        "needs_verification": False,
                    },
                    {
                        "name": "Turmeric Powder",
                        "quantity": 0.5,
                        "unit": "tsp",
                        "preparation": None,
                        "confidence": "high",
                        "source_segment_ids": [0],
                        "needs_verification": False,
                    },
                ],
                "instructions": [
                    {
                        "step_number": 1,
                        "instruction": "Heat 1 tbsp oil and sauté cubed tofu with 1/2 tsp turmeric powder.",
                        "start_timestamp": 0.5,
                        "end_timestamp": 6.5,
                        "ingredients_used": ["Oil", "Tofu", "Turmeric Powder"],
                        "confidence": "high",
                        "source_segment_ids": [0],
                        "needs_verification": False,
                    }
                ],
                "visual_checkpoints": [
                    {
                        "description": "Sautéing cubed tofu in turmeric oil.",
                        "timestamp": 3.0,
                        "needs_visual_verification": True,
                    }
                ],
                "missing_information": ["Remaining cooking details and servings are not specified; partial audio transcript."],
                "uncertain_information": [],
                "completeness_status": "partial",
                "verification_status": "unverified",
            }
        )

    recipe_extraction = RecipeExtractionService(
        app_settings=settings,
        llm_caller=fake_audio_draft_caller,
    )

    def fake_final_recipe_caller(_sys: str, user_prompt: str) -> str:
        # Read prepared anchors dynamically from the prompt so step order/IDs match 1-to-1.
        marker = "PREPARED_EVIDENCE:\n"
        body = user_prompt.split(marker, 1)[1].split("\n\nPREVIOUS RESPONSE INVALID:", 1)[0]
        prepared_json = json.loads(body)
        anchors = prepared_json["event_anchors_chronological"]
        steps = [
            {
                "anchor_id": anchor["anchor_id"],
                "step_number": idx,
                "instruction": f"Step {idx}: {anchor['raw_summary']}",
                "stage": anchor["stage"],
                "ingredients_used": anchor["ingredients_used"],
                "intermediate_mixtures_used": anchor["intermediate_mixtures_used"],
            }
            for idx, anchor in enumerate(anchors, start=1)
        ]
        cp_anchors = [a for a in anchors if a.get("is_visual_checkpoint_candidate")]
        checkpoints = (
            [
                {
                    "anchor_id": cp_anchors[0]["anchor_id"],
                    "step_number": next(
                        i for i, a in enumerate(anchors, start=1) if a["anchor_id"] == cp_anchors[0]["anchor_id"]
                    ),
                    "description": "Visual confirmation of oil and tofu cooking in the pan.",
                    "timestamp": cp_anchors[0]["timestamp_start"],
                }
            ]
            if cp_anchors
            else []
        )
        return json.dumps(
            {
                "recipe_title": prepared_json["recipe_title"],
                "description": "Pan-sautéed cubed tofu cooked with oil and turmeric powder.",
                "numbered_instructions": steps,
                "visual_checkpoints": checkpoints,
                "missing_information": prepared_json["missing_information"],
                "additional_uncertainty_notes": [],
            }
        )

    structured_service = StructuredRecipeService(
        app_settings=settings,
        llm_caller=fake_final_recipe_caller,
    )

    pipeline = PipelineService(
        app_settings=settings,
        s3_service=s3_service,
        dynamodb_service=dynamo_service,
        preprocessing_service=preprocessing,
        frame_extraction_service=frame_extraction,
        visual_analysis_service=visual_service,
        recipe_extraction_service=recipe_extraction,
        structured_recipe_service=structured_service,
        whisperx_runner=whisperx_runner or default_whisperx_runner,
        correction_llm_caller=fake_correction_caller,
    )
    return pipeline, s3_client, table


def test_end_to_end_pipeline_succeeds_and_stores_s3_artifacts() -> None:
    pipeline, s3_client, table = _build_mocked_pipeline(job_id="job-e2e-001")

    result = pipeline.run_job("job-e2e-001", recipe_title="Tofu Masala")

    assert result.job_id == "job-e2e-001"
    assert result.status == "completed"
    assert result.recipe_title == "Tofu Masala"
    assert result.recipe_s3_key == "processed/job-e2e-001/final_recipe.json"
    assert result.ingredient_count == 3
    assert result.step_count >= 1

    # Verify private S3 artifacts exist and final_recipe parses cleanly
    expected_artifact_keys = {
        "source_video",
        "audio",
        "metadata",
        "transcript_raw",
        "transcript_context",
        "transcript_corrected",
        "frames_manifest",
        "visual_observations",
        "audio_recipe_draft",
        "fusion",
        "final_recipe",
    }
    assert expected_artifact_keys.issubset(result.artifacts.keys())
    for key in result.artifacts.values():
        assert key in s3_client.objects

    final_payload = json.loads(s3_client.objects[result.recipe_s3_key][0].decode("utf-8"))
    assert final_payload["recipe_title"] == "Tofu Masala"
    assert [i["name"] for i in final_payload["ingredients"]] == ["Oil", "Tofu", "Turmeric Powder"]

    # Verify DynamoDB item stays compact with S3 key pointers & completed status
    job_item = table.items["job-e2e-001"]
    assert job_item["status"] == "completed"
    assert job_item["current_stage"] == "completed"
    assert job_item["recipe_s3_key"] == "processed/job-e2e-001/final_recipe.json"
    assert "completed_at" in job_item
    assert "error_message" not in job_item
    assert "numbered_instructions" not in job_item  # Large recipe stays in S3, not DynamoDB


def test_prevents_duplicate_processing_and_invalid_job_statuses() -> None:
    pipeline, _, table = _build_mocked_pipeline(job_id="job-e2e-002", initial_status="uploaded")
    pipeline.run_job("job-e2e-002", recipe_title="Tofu Masala")
    assert table.items["job-e2e-002"]["status"] == "completed"

    # Re-running the same completed job must be rejected cleanly
    with pytest.raises(InvalidStatusTransitionError):
        pipeline.run_job("job-e2e-002")

    # Already processing or failed jobs must also be rejected
    table.items["job-proc"] = {**table.items["job-e2e-002"], "job_id": "job-proc", "status": "processing"}
    with pytest.raises(InvalidStatusTransitionError):
        pipeline.run_job("job-proc")

    table.items["job-fail"] = {**table.items["job-e2e-002"], "job_id": "job-fail", "status": "failed"}
    with pytest.raises(InvalidStatusTransitionError):
        pipeline.run_job("job-fail")

    # Nonexistent job raises JobNotFoundError
    with pytest.raises(JobNotFoundError):
        pipeline.run_job("nonexistent-job-id")


def test_stage_failure_records_failed_stage_error_and_cleans_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def failing_whisperx(**_kwargs: Any) -> dict[str, Any]:
        raise WhisperXTranscriptionError("WhisperX model crashed with https://secret.url/token=123")

    pipeline, _, table = _build_mocked_pipeline(
        job_id="job-e2e-fail",
        initial_status="queued",
        whisperx_runner=failing_whisperx,
    )

    with pytest.raises(WhisperXTranscriptionError):
        pipeline.run_job("job-e2e-fail")

    assert list(tmp_path.iterdir()) == []

    job_item = table.items["job-e2e-fail"]
    assert job_item["status"] == "failed"
    assert job_item["current_stage"] == "transcription"
    assert "failed_at" in job_item
    assert "[redacted-url]" in job_item["error_message"]
    assert "token=123" not in job_item["error_message"]


def test_concurrent_lock_conflict_aborts_without_processing() -> None:
    settings = _make_test_settings()
    s3_client = InMemoryS3Client()
    table = InMemoryDynamoDBTable()
    table.items["job-race"] = {
        "job_id": "job-race",
        "filename": "Tofu_Masala.mp4",
        "s3_object_key": "uploads/123e4567-e89b-12d3-a456-426614174000/Tofu_Masala.mp4",
        "status": "uploaded",
        "current_stage": "upload",
    }

    # Flip status concurrently right inside update_item to simulate a racing worker
    original_update = table.update_item

    def racing_update(**kwargs: Any) -> dict[str, Any]:
        table.items["job-race"]["status"] = "processing"
        return original_update(**kwargs)

    table.update_item = racing_update  # type: ignore[method-assign]
    pipeline = PipelineService(
        app_settings=settings,
        s3_service=S3Service(app_settings=settings, client=s3_client),  # type: ignore[arg-type]
        dynamodb_service=DynamoDBService(app_settings=settings, table=table),
    )

    with pytest.raises(JobConflictError):
        pipeline.run_job("job-race")


def test_run_pipeline_cli_outputs_json_and_handles_errors(capsys: pytest.CaptureFixture[str]) -> None:
    fake_result = PipelineExecutionResult(
        job_id="job-cli-001",
        status="completed",
        recipe_title="Tofu Masala",
        recipe_s3_key="processed/job-cli-001/final_recipe.json",
        artifacts={"final_recipe": "processed/job-cli-001/final_recipe.json"},
        ingredient_count=3,
        step_count=1,
        verification_status="partially_verified",
    )

    with patch("app.cli.run_pipeline.get_pipeline_service") as mock_get_svc:
        mock_svc = mock_get_svc.return_value
        mock_svc.run_job.return_value = fake_result
        exit_code = run_pipeline.main(["job-cli-001", "--title", "Tofu Masala", "--whisper-model", "small"])

    assert exit_code == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["recipe_s3_key"] == "processed/job-cli-001/final_recipe.json"

    with patch("app.cli.run_pipeline.get_pipeline_service") as mock_get_svc:
        mock_get_svc.return_value.run_job.side_effect = InvalidStatusTransitionError("Already completed")
        err_code = run_pipeline.main(["job-cli-001"])

    assert err_code == 1
    assert "Already completed" in capsys.readouterr().err


def test_pipeline_uses_default_5s_frame_interval_and_visual_batch_size_8() -> None:
    observed_batches: list[int] = []

    def tracking_vision_caller(_sys: str, user_parts: list[dict[str, Any]]) -> str:
        frame_texts = [
            p["text"] for p in user_parts if "text" in p and p["text"].startswith("FRAME frame_id=")
        ]
        observed_batches.append(len(frame_texts))
        obs = []
        for idx, line in enumerate(frame_texts):
            parts = dict(tok.split("=", 1) for tok in line.removeprefix("FRAME ").split())
            obs.append(
                {
                    "frame_id": parts["frame_id"],
                    "timestamp_seconds": float(parts["timestamp_seconds"]),
                    "observation_type": "ingredient",
                    "description": f"Text overlay: Oil - 1 tbsp #{idx}",
                    "ingredient_name": "Oil",
                    "quantity": 1,
                    "unit": "tbsp",
                    "visible_text": "Oil - 1 tbsp",
                    "confidence": "high",
                    "evidence_source": "text_overlay",
                    "needs_verification": False,
                }
            )
        return json.dumps({"observations": obs, "unresolved_observations": []})

    pipeline, s3_client, _ = _build_mocked_pipeline(
        job_id="job-defaults-001",
        vision_caller=tracking_vision_caller,
    )

    # Simulate a 50-second video -> at 5.0s interval: 11 frames -> 2 visual batches (8 + 3)
    # Patch ffprobe to report 50.0s duration and check frame count + batch sizing + MEDIA_RESOLUTION_MEDIUM
    def fifty_sec_runner(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        res = _fake_subprocess_runner(cmd, **kwargs)
        if cmd[0] == "ffprobe":
            probe = json.loads(res.stdout)
            probe["format"]["duration"] = "50.0"
            probe["streams"][0]["duration"] = "50.0"
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(probe), stderr="")
        return res

    pipeline._preprocessing_service._runner = fifty_sec_runner
    pipeline._frame_extraction_service._runner = fifty_sec_runner

    result = pipeline.run_job("job-defaults-001", recipe_title="Tofu Masala")
    manifest = json.loads(s3_client.objects[result.artifacts["frames_manifest"]][0].decode("utf-8"))
    visual = json.loads(s3_client.objects[result.artifacts["visual_observations"]][0].decode("utf-8"))

    assert manifest["sampling_interval_seconds"] == 5.0
    assert manifest["total_frames_extracted"] == 10  # 0, 5, ..., 45 (50.0s EOF skipped safely)
    assert observed_batches == [8, 2]
    assert visual["media_resolution"] == "MEDIA_RESOLUTION_MEDIUM"

    # Also verify CLI defaults call run_job with frame_interval_seconds=5.0, visual_batch_size=8
    with patch("app.cli.run_pipeline.get_pipeline_service") as mock_get_svc:
        mock_get_svc.return_value.run_job.return_value = PipelineExecutionResult(
            job_id="job-cli-def",
            status="completed",
            recipe_title="Tofu Masala",
            recipe_s3_key="processed/job-cli-def/final_recipe.json",
            artifacts={},
            ingredient_count=1,
            step_count=1,
            verification_status="partially_verified",
        )
        assert run_pipeline.main(["job-cli-def"]) == 0
        call_kwargs = mock_get_svc.return_value.run_job.call_args.kwargs
        assert call_kwargs["frame_interval_seconds"] == 5.0
        assert call_kwargs["visual_batch_size"] == 8


def test_pipeline_calls_recipe_extraction_with_full_duration_mode() -> None:
    pipeline, _, _ = _build_mocked_pipeline(job_id="job-fulldur-001")
    with patch.object(
        pipeline._recipe_extraction_service,
        "extract_recipe",
        wraps=pipeline._recipe_extraction_service.extract_recipe,
    ) as spy_extract:
        pipeline.run_job("job-fulldur-001", recipe_title="Tofu Masala")

    assert spy_extract.call_count == 1
    assert spy_extract.call_args.kwargs.get("full_duration_mode") is True
