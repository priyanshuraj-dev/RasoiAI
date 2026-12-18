import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.frames import ExtractedFrameEntry, FramesManifest
from app.schemas.visual_analysis import (
    GeminiUsageMetadata,
    SkippedFrameInfo,
    UnresolvedVisualObservation,
    VisualAnalysisResult,
    VisualObservation,
)
from app.services.s3_service import S3ObjectNotFoundError, S3Service
from app.services.visual_analysis_service import (
    FrameAsset,
    MissingFrameError,
    MultimodalGenerationResult,
    UnsupportedVisionModelError,
    VisualAnalysisService,
    apply_semantic_postprocessing,
    call_gemini_vision_api,
    consolidate_frame_observations,
    validate_and_merge_visual_results,
    validate_batch_visual_response,
    validate_vision_model_name,
)

JOB_ID = "c8f8835e-3333-493b-91e1-fa51f8c28723"
SOURCE_S3_KEY = (
    "uploads/7ac88403-9803-4de8-b80d-a68ef3d780c4/"
    "vidssave_com_Paneer_Lababdar_Recipe_without_Onion_and_Garlic_480P.mp4"
)
FRAMES_PREFIX = f"processed/{JOB_ID}/frames/"


def make_test_settings() -> Settings:
    return Settings(
        _env_file=None,
        aws_access_key_id="test-key",
        aws_secret_access_key="test-secret",
        aws_region="ap-south-1",
        s3_bucket_name="andaaz-se-test-bucket",
        gemini_api_key="test-gemini-key",
        gemini_model="gemini-3-flash-preview",
    )


def make_manifest(timestamps: list[float]) -> FramesManifest:
    frames = [
        ExtractedFrameEntry(
            frame_id=f"frame_{int(ts):06d}",
            timestamp_seconds=ts,
            local_filename=f"frame_{int(ts):06d}.jpg",
            s3_key=f"{FRAMES_PREFIX}frame_{int(ts):06d}.jpg",
            width=640,
            height=360,
            file_size_bytes=4096,
        )
        for ts in timestamps
    ]
    return FramesManifest(
        job_id=JOB_ID,
        source_s3_key=SOURCE_S3_KEY,
        source_video_duration=366.8,
        extraction_start_seconds=timestamps[0],
        extraction_end_seconds=timestamps[-1] if timestamps[-1] > 0 else 3.0,
        sampling_interval_seconds=3.0,
        total_frames_extracted=len(frames),
        frames=frames,
    )


def make_assets(tmp_path: Path, timestamps: list[float]) -> tuple[FramesManifest, list[FrameAsset]]:
    manifest = make_manifest(timestamps)
    assets: list[FrameAsset] = []
    for entry in manifest.frames:
        frame_path = tmp_path / entry.local_filename
        frame_path.write_bytes(f"jpeg-{entry.frame_id}".encode("ascii"))
        assets.append(FrameAsset(entry=entry, local_path=frame_path))
    return manifest, assets


def test_observation_schema_validation_and_model_guard() -> None:
    valid_visual = VisualObservation(
        frame_id="frame_000021",
        timestamp_seconds=21.0,
        observation_type="ingredient",
        description="Red whole tomatoes on a white plate.",
        ingredient_name="Tomato",
        quantity=3,
        unit=None,
        visible_text=None,
        confidence="high",
        evidence_source="visual_object",
        needs_verification=False,
    )
    assert valid_visual.quantity == 3

    valid_overlay = VisualObservation(
        frame_id="frame_000042",
        timestamp_seconds=42.0,
        observation_type="text_overlay",
        description="Ingredient text card in bottom-right corner.",
        ingredient_name="Oil",
        quantity=1,
        unit="tbsp",
        visible_text="ऑयल / Oil / 1 tbsp",
        confidence="high",
        evidence_source="text_overlay",
        needs_verification=False,
    )
    assert valid_overlay.evidence_source == "text_overlay"

    for invalid_payload in (
        {**valid_visual.model_dump(), "extra_field": "unexpected"},
        {**valid_visual.model_dump(), "observation_type": "recipe_step"},
        {**valid_visual.model_dump(), "frame_id": "   "},
    ):
        try:
            VisualObservation.model_validate(invalid_payload)
            raise AssertionError("Expected ValidationError")
        except ValidationError:
            pass

    validate_vision_model_name("gemini-3-flash-preview")
    try:
        validate_vision_model_name("text-embedding-004")
        raise AssertionError("Expected UnsupportedVisionModelError")
    except UnsupportedVisionModelError:
        pass


def test_invalid_quantities_are_rejected() -> None:
    base = {
        "frame_id": "frame_000042",
        "timestamp_seconds": 42.0,
        "observation_type": "ingredient",
        "description": "Liquid oil visible in pan.",
        "ingredient_name": "Oil",
        "visible_text": None,
        "confidence": "medium",
        "evidence_source": "visual_object",
        "needs_verification": True,
    }

    for bad_qty in (
        0,
        -2,
        -0.5,
        True,
        float("nan"),
        "",
        "   ",
        "0",
        "-1",
        "unknown",
        "unclear",
        "n/a",
        "many",
        "banana",
        [1],
        {"amount": 2},
    ):
        try:
            VisualObservation.model_validate({**base, "quantity": bad_qty})
            raise AssertionError(f"Expected ValidationError for quantity={bad_qty!r}")
        except ValidationError:
            pass

    # Qualitative expression paired with a guessed measurement unit on visual_object must still fail.
    try:
        VisualObservation.model_validate({**base, "quantity": "some", "unit": "tbsp"})
        raise AssertionError("Expected ValidationError for qualitative quantity paired with visual_object tbsp")
    except ValidationError as exc:
        assert "text_overlay" in str(exc)

    # Inferring volume/weight/container measurement units from visual_object alone is forbidden.
    try:
        VisualObservation.model_validate({**base, "quantity": 1, "unit": "tbsp"})
        raise AssertionError("Expected ValidationError for visual_object tbsp without text_overlay")
    except ValidationError as exc:
        assert "text_overlay" in str(exc)

    # Fractional quantities inferred without text_overlay must also be rejected in batch safeguard.
    manifest, assets = make_assets(Path(tempfile.mkdtemp()), [24.0])
    bad_fraction = json.dumps(
        {
            "observations": [{**base, "frame_id": "frame_000024", "timestamp_seconds": 24.0, "quantity": "1/2"}],
            "unresolved_observations": [],
        }
    )
    try:
        validate_batch_visual_response(bad_fraction, assets)
        raise AssertionError("Expected ValueError for visual_object fractional quantity")
    except ValueError as exc:
        assert "fractional" in str(exc).lower()


def test_text_overlay_handling_rules() -> None:
    # text_overlay type must use evidence_source='text_overlay' and non-empty visible_text.
    try:
        VisualObservation(
            frame_id="frame_000021",
            timestamp_seconds=21.0,
            observation_type="text_overlay",
            description="Overlay card",
            visible_text="Tomato 3",
            confidence="high",
            evidence_source="visual_object",
            needs_verification=False,
        )
        raise AssertionError("Expected ValidationError for mismatched evidence_source")
    except ValidationError:
        pass

    try:
        VisualObservation(
            frame_id="frame_000021",
            timestamp_seconds=21.0,
            observation_type="text_overlay",
            description="Overlay card",
            visible_text="   ",
            confidence="high",
            evidence_source="text_overlay",
            needs_verification=False,
        )
        raise AssertionError("Expected ValidationError for empty visible_text")
    except ValidationError:
        pass

    # visual_object must not smuggle overlay text in visible_text.
    try:
        VisualObservation(
            frame_id="frame_000021",
            timestamp_seconds=21.0,
            observation_type="ingredient",
            description="Tomatoes on plate",
            ingredient_name="Tomato",
            visible_text="Tomato 3",
            confidence="high",
            evidence_source="visual_object",
            needs_verification=False,
        )
        raise AssertionError("Expected ValidationError for visible_text on visual_object")
    except ValidationError:
        pass

    exact_overlay = VisualObservation(
        frame_id="frame_000087",
        timestamp_seconds=87.0,
        observation_type="text_overlay",
        description="Overlay naming seed ingredient and spoon measurement.",
        ingredient_name="Melon Seeds",
        quantity=2,
        unit="tbs",
        visible_text="खरबूज बीज / Melon Seeds / 2 tbs",
        confidence="high",
        evidence_source="text_overlay",
        needs_verification=False,
    )
    assert exact_overlay.visible_text == "खरबूज बीज / Melon Seeds / 2 tbs"


def test_uncertain_observations_and_retry_behavior(tmp_path: Path) -> None:
    try:
        VisualObservation(
            frame_id="frame_000081",
            timestamp_seconds=81.0,
            observation_type="ingredient",
            description="Unclear pale substance in spoon.",
            confidence="low",
            evidence_source="visual_object",
            needs_verification=False,
        )
        raise AssertionError("Expected ValidationError when low confidence has needs_verification=False")
    except ValidationError:
        pass

    try:
        UnresolvedVisualObservation(
            frame_id="frame_000075",
            timestamp_seconds=75.0,
            description="Motion-blurred utensil stirring pan.",
            reason="Motion blur prevents exact ingredient identification.",
            needs_verification=False,
        )
        raise AssertionError("Expected ValidationError when unresolved observation disables verification")
    except ValidationError:
        pass

    manifest, assets = make_assets(tmp_path, [75.0])
    attempts = 0

    def flaky_vision(_: str, __: list[dict[str, object]]) -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return "{malformed json"
        return json.dumps(
            {
                "observations": [
                    {
                        "frame_id": "frame_000075",
                        "timestamp_seconds": 75.0,
                        "observation_type": "action",
                        "description": "Stirring contents in dark pan with wooden spatula (motion blur).",
                        "ingredient_name": None,
                        "quantity": None,
                        "unit": None,
                        "visible_text": None,
                        "confidence": "low",
                        "evidence_source": "visual_object",
                        "needs_verification": True,
                    }
                ],
                "unresolved_observations": [
                    {
                        "frame_id": "frame_000075",
                        "timestamp_seconds": 75.0,
                        "description": "Blurred pan contents during stirring.",
                        "visible_text": None,
                        "possible_interpretations": ["chopped red vegetable pieces"],
                        "reason": "Significant motion blur prevents verifying every piece.",
                        "confidence": "low",
                        "needs_verification": True,
                    }
                ],
            }
        )

    service = VisualAnalysisService(
        s3_service=S3Service(app_settings=make_test_settings(), client=MagicMock()),
        app_settings=make_test_settings(),
        vision_caller=flaky_vision,
    )
    result = service.analyze_local_frames(
        manifest=manifest,
        frames_prefix=FRAMES_PREFIX,
        frame_assets=assets,
    )
    assert attempts == 2
    assert len(result.observations) == 1
    assert result.observations[0].needs_verification is True
    assert len(result.unresolved_observations) == 1


def test_timestamp_preservation_and_no_fabricated_timestamps(tmp_path: Path) -> None:
    manifest, assets = make_assets(tmp_path, [21.0, 24.0])

    # Reject altered timestamp on known frame_id.
    fabricated_ts_payload = json.dumps(
        {
            "observations": [
                {
                    "frame_id": "frame_000021",
                    "timestamp_seconds": 22.5,
                    "observation_type": "utensil",
                    "description": "White plate on cutting board.",
                    "confidence": "high",
                    "evidence_source": "visual_object",
                    "needs_verification": False,
                }
            ],
            "unresolved_observations": [],
        }
    )
    try:
        validate_batch_visual_response(fabricated_ts_payload, assets)
        raise AssertionError("Expected ValueError for fabricated timestamp 22.5")
    except ValueError as exc:
        assert "timestamp mismatch" in str(exc).lower()

    # Reject unknown / fabricated frame_id.
    fabricated_frame_payload = json.dumps(
        {
            "observations": [
                {
                    "frame_id": "frame_000999",
                    "timestamp_seconds": 999.0,
                    "observation_type": "utensil",
                    "description": "Hallucinated frame.",
                    "confidence": "high",
                    "evidence_source": "visual_object",
                    "needs_verification": False,
                }
            ],
            "unresolved_observations": [],
        }
    )
    try:
        validate_batch_visual_response(fabricated_frame_payload, assets)
        raise AssertionError("Expected ValueError for unknown frame_id")
    except ValueError as exc:
        assert "unknown" in str(exc).lower()


def test_missing_frame_handling_and_temp_cleanup(tmp_path: Path) -> None:
    test_settings = make_test_settings()
    mock_s3 = MagicMock()
    manifest = make_manifest([0.0, 3.0])

    # 1. Missing local frame raises MissingFrameError
    missing_local_assets = [
        FrameAsset(entry=manifest.frames[0], local_path=tmp_path / "does_not_exist.jpg")
    ]
    service = VisualAnalysisService(
        s3_service=S3Service(app_settings=test_settings, client=mock_s3),
        app_settings=test_settings,
        vision_caller=lambda _, __: '{"observations": [], "unresolved_observations": []}',
    )
    try:
        service.analyze_local_frames(
            manifest=manifest,
            frames_prefix=FRAMES_PREFIX,
            frame_assets=missing_local_assets,
        )
        raise AssertionError("Expected MissingFrameError")
    except MissingFrameError:
        pass

    # 2. Missing S3 frame file raises S3ObjectNotFoundError and cleans temp directory
    def fake_download(**kwargs: object) -> None:
        key = str(kwargs["Key"])
        filename = Path(str(kwargs["Filename"]))
        if key.endswith("frames_manifest.json"):
            filename.write_text(manifest.model_dump_json(), encoding="utf-8")
            return
        raise ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "Not Found"}},
            "GetObject",
        )

    mock_s3.download_file.side_effect = fake_download
    created_temp_dirs: list[Path] = []
    real_temp_dir = tempfile.TemporaryDirectory

    def tracking_temp_dir(*args: object, **kwargs: object):
        ctx = real_temp_dir(*args, **kwargs)  # type: ignore[arg-type]
        created_temp_dirs.append(Path(ctx.name))
        return ctx

    with patch(
        "app.services.visual_analysis_service.tempfile.TemporaryDirectory",
        side_effect=tracking_temp_dir,
    ):
        try:
            service.analyze_s3_frames(job_id=JOB_ID, frames_prefix=FRAMES_PREFIX)
            raise AssertionError("Expected S3ObjectNotFoundError")
        except S3ObjectNotFoundError:
            pass

    assert len(created_temp_dirs) == 1
    assert not created_temp_dirs[0].exists()


def test_redundant_consecutive_frame_filtering_and_s3_flow(tmp_path: Path) -> None:
    test_settings = make_test_settings()
    mock_s3 = MagicMock()
    manifest = make_manifest([6.0, 9.0, 12.0, 21.0])

    def fake_download(**kwargs: object) -> None:
        key = str(kwargs["Key"])
        filename = Path(str(kwargs["Filename"]))
        if key.endswith("frames_manifest.json"):
            filename.write_text(manifest.model_dump_json(), encoding="utf-8")
        elif "000006" in key or "000009" in key or "000012" in key:
            filename.write_bytes(b"static-presenter-bytes")
        else:
            filename.write_bytes(b"tomato-plate-bytes")

    mock_s3.download_file.side_effect = fake_download
    batches_received: list[int] = []

    def fake_vision(_: str, parts: list[dict[str, object]]) -> str:
        image_parts = [p for p in parts if "inlineData" in p]
        batches_received.append(len(image_parts))
        return json.dumps(
            {
                "observations": [
                    {
                        "frame_id": "frame_000021",
                        "timestamp_seconds": 21.0,
                        "observation_type": "text_overlay",
                        "description": "Tomato overlay visible.",
                        "ingredient_name": "Tomato",
                        "quantity": 3,
                        "unit": None,
                        "visible_text": "टमाटर / Tomato / 3",
                        "confidence": "high",
                        "evidence_source": "text_overlay",
                        "needs_verification": False,
                    }
                ],
                "unresolved_observations": [],
            }
        )

    output_file = tmp_path / "visual_obs.json"
    service = VisualAnalysisService(
        s3_service=S3Service(app_settings=test_settings, client=mock_s3),
        app_settings=test_settings,
        vision_caller=fake_vision,
        frame_comparator=lambda a, b: (
            (1.0, 2.0) if a.read_bytes() == b.read_bytes() else (45.0, 90.0)
        ),
    )

    result = service.analyze_s3_frames(
        job_id=JOB_ID,
        frames_prefix=FRAMES_PREFIX,
        batch_size=4,
        output_path=output_file,
    )

    assert result.total_manifest_frames == 4
    assert result.analyzed_frame_count == 2  # frame_000006 and frame_000021 only
    assert [s.frame_id for s in result.skipped_redundant_frames] == ["frame_000009", "frame_000012"]
    assert batches_received == [2]
    assert output_file.exists()
    mock_s3.upload_file.assert_not_called()
    mock_s3.put_object.assert_not_called()


def test_utensil_quantity_rejected_and_same_frame_deduplication() -> None:
    # 1. Utensil observations must reject quantities and units.
    try:
        VisualObservation(
            frame_id="frame_000042",
            timestamp_seconds=42.0,
            observation_type="utensil",
            description="A black kadai on a stove.",
            quantity=1,
            confidence="high",
            evidence_source="visual_object",
            needs_verification=False,
        )
        raise AssertionError("Expected ValidationError for utensil with quantity")
    except ValidationError as exc:
        assert "utensil" in str(exc)

    # 2. Same-frame ingredient + overlay consolidate with distinct evidence references,
    #    while different timestamps stay separate.
    obs_list = [
        VisualObservation(
            frame_id="frame_000081",
            timestamp_seconds=81.0,
            observation_type="text_overlay",
            description="On-screen card showing Cashews 10.",
            ingredient_name="cashews",
            quantity="10",
            unit=None,
            visible_text="काजू\nCashews\n10",
            confidence="high",
            evidence_source="text_overlay",
            needs_verification=False,
        ),
        VisualObservation(
            frame_id="frame_000081",
            timestamp_seconds=81.0,
            observation_type="ingredient",
            description="A small bowl containing whole cashews held over the pan.",
            ingredient_name="cashews",
            confidence="high",
            evidence_source="visual_object",
            needs_verification=False,
        ),
        VisualObservation(
            frame_id="frame_000084",
            timestamp_seconds=84.0,
            observation_type="ingredient",
            description="Cashews in the pan with chopped tomatoes.",
            ingredient_name="cashews",
            confidence="high",
            evidence_source="visual_object",
            needs_verification=False,
        ),
    ]

    consolidated, dup_count = consolidate_frame_observations(obs_list)
    assert dup_count == 1
    assert len(consolidated) == 2  # 81s consolidated + 84s preserved separately
    at_81 = consolidated[0]
    assert at_81.frame_id == "frame_000081"
    assert at_81.observation_type == "ingredient"
    assert at_81.quantity == "10"
    assert at_81.visible_text == "काजू\nCashews\n10"
    assert set(at_81.evidence_sources) == {"text_overlay", "visual_object"}
    assert len(at_81.evidence_references) == 2
    assert consolidated[1].frame_id == "frame_000084"


def test_irrelevant_filtering_and_ambiguous_spice_demotion() -> None:
    observations = [
        VisualObservation(
            frame_id="frame_000000",
            timestamp_seconds=0.0,
            observation_type="action",
            description="A woman in a red shirt is speaking to the camera in a kitchen setting.",
            confidence="high",
            evidence_source="visual_object",
            needs_verification=False,
        ),
        VisualObservation(
            frame_id="frame_000027",
            timestamp_seconds=27.0,
            observation_type="text_overlay",
            description="Website watermark logo in top right corner.",
            visible_text="NishaMadhulika.com",
            confidence="high",
            evidence_source="text_overlay",
            needs_verification=False,
        ),
        VisualObservation(
            frame_id="frame_000048",
            timestamp_seconds=48.0,
            observation_type="ingredient",
            description="Small brown cumin seeds held in a bowl over the pan.",
            ingredient_name="cumin seeds",
            confidence="high",
            evidence_source="visual_object",
            needs_verification=False,
        ),
        VisualObservation(
            frame_id="frame_000054",
            timestamp_seconds=54.0,
            observation_type="text_overlay",
            description="On-screen cinnamon ingredient card.",
            ingredient_name="Cinnamon",
            quantity="1",
            unit="inch stick",
            visible_text="दालचीनी\nCinnamon\n1 inch stick",
            confidence="high",
            evidence_source="text_overlay",
            needs_verification=False,
        ),
    ]
    unresolved = [
        UnresolvedVisualObservation(
            frame_id="frame_000000",
            timestamp_seconds=0.0,
            description="Contents of the four glass jars on the top shelf.",
            possible_interpretations=["spices"],
            reason="Too far away to read.",
            needs_verification=True,
        )
    ]

    kept_obs, kept_unres, filtered_count, _ = apply_semantic_postprocessing(observations, unresolved)
    assert filtered_count == 3  # presenter + watermark + background top-shelf jars
    assert len(kept_obs) == 1
    assert kept_obs[0].ingredient_name == "Cinnamon"
    assert len(kept_unres) == 1
    assert kept_unres[0].frame_id == "frame_000048"
    assert kept_unres[0].confidence == "low"
    assert kept_unres[0].needs_verification is True


def test_gemini_api_sends_media_resolution_and_thinking_config() -> None:
    captured: dict[str, object] = {}

    class DummyResponse:
        status_code = 200
        text = ""

        @staticmethod
        def json() -> dict[str, object]:
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": '{"observations": [], "unresolved_observations": []}'}]
                        }
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 500,
                    "candidatesTokenCount": 50,
                    "thoughtsTokenCount": 0,
                    "totalTokenCount": 550,
                },
            }

    class DummyClient:
        def __init__(self, **_: object) -> None:
            pass

        def __enter__(self) -> "DummyClient":
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def post(self, url: str, headers: dict[str, str], json: dict[str, object]) -> DummyResponse:
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return DummyResponse()

    with patch("app.services.visual_analysis_service.httpx.Client", DummyClient):
        result = call_gemini_vision_api(
            api_key="test-key",
            model_name="gemini-3-flash-preview",
            system_instruction="sys",
            user_parts=[{"text": "hi"}],
            media_resolution="MEDIA_RESOLUTION_MEDIUM",
            thinking_level="low",
        )

    sent_body = captured["json"]
    assert isinstance(sent_body, dict)
    gen_cfg = sent_body["generationConfig"]
    assert gen_cfg["mediaResolution"] == "MEDIA_RESOLUTION_MEDIUM"
    assert gen_cfg["thinkingConfig"] == {"thinkingLevel": "low"}
    assert result.usage is not None
    assert result.usage.total_token_count == 550


def test_validate_and_merge_visual_results_rejects_gaps_resets_and_duplicates() -> None:
    existing = VisualAnalysisResult(
        job_id=JOB_ID,
        frames_prefix=FRAMES_PREFIX,
        extraction_start_seconds=0.0,
        extraction_end_seconds=6.0,
        total_manifest_frames=3,
        analyzed_frame_count=2,
        skipped_redundant_frames=[
            SkippedFrameInfo(
                frame_id="frame_000003",
                timestamp_seconds=3.0,
                similar_to_frame_id="frame_000000",
                similar_to_timestamp_seconds=0.0,
                mean_abs_diff=1.0,
                max_block_diff=2.0,
                reason="Near identical",
            )
        ],
        observations=[
            VisualObservation(
                frame_id="frame_000006",
                timestamp_seconds=6.0,
                observation_type="action",
                description="Stirring tomatoes.",
                confidence="high",
                evidence_source="visual_object",
                needs_verification=False,
            )
        ],
        unresolved_observations=[],
        model_used="gemini-3-flash-preview",
        media_resolution="MEDIA_RESOLUTION_MEDIUM",
        thinking_level="low",
        processing_time_seconds=5.0,
        api_usage=GeminiUsageMetadata(requests_made=1, prompt_token_count=100, candidates_token_count=40, total_token_count=140),
    )

    rem_entries = make_manifest([9.0, 12.0]).frames
    remaining = VisualAnalysisResult(
        job_id=JOB_ID,
        frames_prefix=FRAMES_PREFIX,
        extraction_start_seconds=9.0,
        extraction_end_seconds=12.0,
        total_manifest_frames=2,
        analyzed_frame_count=2,
        skipped_redundant_frames=[],
        observations=[
            VisualObservation(
                frame_id="frame_000009",
                timestamp_seconds=9.0,
                observation_type="ingredient",
                description="Paneer cubes added.",
                ingredient_name="Paneer",
                confidence="high",
                evidence_source="visual_object",
                needs_verification=False,
            )
        ],
        unresolved_observations=[],
        model_used="gemini-3-flash-preview",
        media_resolution="MEDIA_RESOLUTION_MEDIUM",
        thinking_level="low",
        processing_time_seconds=4.5,
        api_usage=GeminiUsageMetadata(requests_made=1, prompt_token_count=120, candidates_token_count=50, total_token_count=170),
    )

    merged = validate_and_merge_visual_results(
        existing=existing,
        remaining=remaining,
        remaining_entries=rem_entries,
        interval_seconds=3.0,
    )
    assert merged.total_manifest_frames == 5
    assert merged.analyzed_frame_count == 4
    assert merged.extraction_start_seconds == 0.0
    assert merged.extraction_end_seconds == 12.0
    assert [o.timestamp_seconds for o in merged.observations] == [6.0, 9.0]
    assert merged.api_usage.requests_made == 2
    assert merged.api_usage.total_token_count == 310
    assert merged.processing_time_seconds == 9.5

    # Reject gap at boundary (starts at 12.0s instead of 9.0s).
    try:
        validate_and_merge_visual_results(
            existing=existing,
            remaining=remaining.model_copy(update={"extraction_start_seconds": 12.0, "observations": []}),
            remaining_entries=make_manifest([12.0]).frames,
            interval_seconds=3.0,
        )
        raise AssertionError("Expected ValueError for missing boundary range")
    except ValueError:
        pass

    # Reject timestamp reset (segment-relative frame_000000 instead of 9.0s).
    reset_entry = ExtractedFrameEntry(
        frame_id="frame_000000",
        timestamp_seconds=0.0,
        local_filename="frame_000000.jpg",
        s3_key=f"{FRAMES_PREFIX}frame_000000.jpg",
        width=640,
        height=360,
        file_size_bytes=4096,
    )
    try:
        validate_and_merge_visual_results(
            existing=existing,
            remaining=remaining,
            remaining_entries=[reset_entry],
            interval_seconds=3.0,
        )
        raise AssertionError("Expected ValueError for timestamp reset")
    except ValueError:
        pass

    # Reject missing internal frame step (9.0s -> 15.0s, skipping 12.0s).
    try:
        validate_and_merge_visual_results(
            existing=existing,
            remaining=remaining.model_copy(update={"extraction_end_seconds": 15.0}),
            remaining_entries=make_manifest([9.0, 15.0]).frames,
            interval_seconds=3.0,
        )
        raise AssertionError("Expected ValueError for missing timestamp inside remaining range")
    except ValueError:
        pass


def test_analyze_remaining_s3_video_reuses_existing_and_preserves_timestamps() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        existing_path = tmp_path / "existing_v2.json"
        output_path = tmp_path / "full_v1.json"

        existing = VisualAnalysisResult(
            job_id=JOB_ID,
            frames_prefix=FRAMES_PREFIX,
            extraction_start_seconds=0.0,
            extraction_end_seconds=90.0,
            total_manifest_frames=31,
            analyzed_frame_count=30,
            skipped_redundant_frames=[],
            observations=[
                VisualObservation(
                    frame_id="frame_000087",
                    timestamp_seconds=87.0,
                    observation_type="ingredient",
                    description="Melon seeds",
                    ingredient_name="melon seeds",
                    quantity=2,
                    unit="tbs",
                    visible_text="खरबूज बीज\nMelon Seeds\n2 tbs",
                    confidence="high",
                    evidence_source="text_overlay",
                    needs_verification=False,
                )
            ],
            unresolved_observations=[],
            model_used="gemini-3-flash-preview",
            media_resolution="MEDIA_RESOLUTION_MEDIUM",
            thinking_level="low",
            processing_time_seconds=20.0,
            api_usage=GeminiUsageMetadata(requests_made=10, prompt_token_count=1000, candidates_token_count=200, total_token_count=1200),
        )
        existing_path.write_text(existing.model_dump_json(indent=2), encoding="utf-8")

        s3_manifest = make_manifest([float(t) for t in range(0, 91, 3)])

        class FakeS3Service:
            def download_file(self, key: str, dest: Path) -> None:
                dest.parent.mkdir(parents=True, exist_ok=True)
                if key.endswith("frames_manifest.json"):
                    dest.write_text(s3_manifest.model_dump_json(), encoding="utf-8")
                else:
                    dest.write_bytes(b"fake-video-bytes")

        captured_start_end: list[tuple[float, float]] = []

        class FakeExtractor:
            def extract_frames_from_local_video(
                self,
                *,
                job_id: str,
                source_s3_key: str,
                video_path: Path,
                frames_output_dir: Path,
                start_seconds: float = 0.0,
                end_seconds: float = 90.0,
                interval_seconds: float = 3.0,
            ) -> tuple[FramesManifest, list[Path]]:
                captured_start_end.append((start_seconds, end_seconds))
                frames_output_dir.mkdir(parents=True, exist_ok=True)
                manifest = make_manifest([93.0, 96.0])
                paths: list[Path] = []
                for idx, entry in enumerate(manifest.frames):
                    p = frames_output_dir / entry.local_filename
                    p.write_bytes(f"frame-{idx}".encode("ascii"))
                    paths.append(p)
                return manifest, paths

        def fake_vision_caller(_sys: str, _parts: list[dict[str, object]]) -> MultimodalGenerationResult:
            payload = {
                "observations": [
                    {
                        "frame_id": "frame_000093",
                        "timestamp_seconds": 93.0,
                        "observation_type": "action",
                        "description": "Stirring tomatoes and cashews in the pan.",
                        "ingredient_name": None,
                        "quantity": None,
                        "unit": None,
                        "visible_text": None,
                        "confidence": "high",
                        "evidence_source": "visual_object",
                        "needs_verification": False,
                    }
                ],
                "unresolved_observations": [
                    {
                        "frame_id": "frame_000096",
                        "timestamp_seconds": 96.0,
                        "description": "Small white spice powder in bowl.",
                        "visible_text": None,
                        "possible_interpretations": ["salt", "sugar"],
                        "reason": "White powder without label.",
                        "confidence": "low",
                        "needs_verification": True,
                    }
                ],
            }
            return MultimodalGenerationResult(
                raw_text=json.dumps(payload),
                usage=GeminiUsageMetadata(
                    requests_made=1,
                    prompt_token_count=300,
                    candidates_token_count=90,
                    total_token_count=390,
                ),
            )

        service = VisualAnalysisService(
            s3_service=FakeS3Service(),  # type: ignore[arg-type]
            app_settings=make_test_settings(),
            vision_caller=fake_vision_caller,
            frame_comparator=lambda _a, _b: (20.0, 40.0),
        )
        summary = service.analyze_remaining_s3_video(
            existing_output_path=existing_path,
            output_path=output_path,
            frame_extractor=FakeExtractor(),  # type: ignore[arg-type]
        )

        assert captured_start_end == [(93.0, 366.8)]
        assert summary.expected_total_frames == 33
        assert summary.reused_frames_count == 31
        assert summary.new_frames_count == 2
        merged = summary.merged_result
        assert merged.extraction_start_seconds == 0.0
        assert merged.extraction_end_seconds == 96.0
        assert [o.frame_id for o in merged.observations] == ["frame_000087", "frame_000093"]
        assert [u.frame_id for u in merged.unresolved_observations] == ["frame_000096"]
        assert merged.api_usage.requests_made == 11
        assert output_path.exists()


def test_qualitative_quantities_normalize_safely_and_support_bilingual_hindi_hinglish() -> None:
    overlay_base = {
        "frame_id": "frame_000040",
        "timestamp_seconds": 40.0,
        "observation_type": "ingredient",
        "description": "Overlay label for seasoning.",
        "ingredient_name": "Salt",
        "unit": None,
        "visible_text": "Salt / नमक",
        "confidence": "high",
        "evidence_source": "text_overlay",
        "needs_verification": False,
    }

    # 1. Numeric and null quantities remain intact
    for num_qty in (3, 1.5, "1/2", "2-3", None):
        obs = VisualObservation.model_validate({**overlay_base, "quantity": num_qty})
        assert obs.quantity == num_qty
        assert obs.quantity_note is None

    # 2. Qualitative English, Hindi, Hinglish, and bilingual expressions normalize to quantity=None + quantity_note
    qualitative_samples = [
        "to taste",
        "as needed",
        "a pinch",
        "some",
        "a little",
        "as required",
        "handful",
        "a few",
        "for garnish",
        "स्वादानुसार",
        "स्वाद अनुसार",
        "चुटकी भर",
        "जरूरत के अनुसार",
        "थोड़ा सा",
        "swad anusar",
        "thoda sa",
        "zaroorat ke anusar",
        "chutki bhar",
        "to taste / स्वादानुसार",
    ]
    for expr in qualitative_samples:
        obs = VisualObservation.model_validate({**overlay_base, "quantity": expr})
        assert obs.quantity is None
        assert obs.quantity_note == expr

    # Qualitative expression placed in unit when quantity=None also normalizes cleanly
    unit_expr_obs = VisualObservation.model_validate(
        {**overlay_base, "quantity": None, "unit": "as needed"}
    )
    assert unit_expr_obs.quantity is None
    assert unit_expr_obs.unit is None
    assert unit_expr_obs.quantity_note == "as needed"

    # Numeric quantity with 'pinch' unit on text_overlay remains numeric
    numeric_pinch = VisualObservation.model_validate(
        {**overlay_base, "quantity": 1, "unit": "pinch", "visible_text": "1 pinch salt"}
    )
    assert numeric_pinch.quantity == 1
    assert numeric_pinch.unit == "pinch"
    assert numeric_pinch.quantity_note is None

    # Utensil/action/cooking_state must still reject qualitative quantities/notes
    for non_ing_type in ("utensil", "action", "cooking_state"):
        try:
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000040",
                    "timestamp_seconds": 40.0,
                    "observation_type": non_ing_type,
                    "description": "Cooking pan on stove.",
                    "ingredient_name": None,
                    "quantity": "to taste",
                    "unit": None,
                    "visible_text": None,
                    "confidence": "high",
                    "evidence_source": "visual_object",
                    "needs_verification": False,
                }
            )
            raise AssertionError(f"Expected ValidationError for {non_ing_type} with qualitative quantity")
        except ValidationError:
            pass


def test_analyze_batch_accepts_qualitative_quantity_without_retries() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        _, assets = make_assets(Path(tmp), [40.0, 45.0])
        call_count = 0

        def fake_vision_caller(_sys: str, _parts: list[dict[str, object]]) -> MultimodalGenerationResult:
            nonlocal call_count
            call_count += 1
            payload = {
                "observations": [
                    {
                        "frame_id": "frame_000040",
                        "timestamp_seconds": 40.0,
                        "observation_type": "ingredient",
                        "description": "Overlay reads Salt - to taste.",
                        "ingredient_name": "Salt",
                        "quantity": "to taste",
                        "unit": None,
                        "visible_text": "Salt - to taste",
                        "confidence": "high",
                        "evidence_source": "text_overlay",
                        "needs_verification": False,
                    }
                ],
                "unresolved_observations": [],
            }
            return MultimodalGenerationResult(
                raw_text=json.dumps(payload),
                usage=GeminiUsageMetadata(
                    requests_made=1,
                    prompt_token_count=120,
                    candidates_token_count=45,
                    total_token_count=165,
                ),
            )

        service = VisualAnalysisService(
            s3_service=MagicMock(spec=S3Service),
            app_settings=make_test_settings(),
            vision_caller=fake_vision_caller,
        )
        batch_resp, _, usage = service.analyze_batch(assets)

        assert call_count == 1
        assert usage.requests_made == 1
        assert len(batch_resp.observations) == 1
        obs = batch_resp.observations[0]
        assert obs.quantity is None
        assert obs.quantity_note == "to taste"


def test_qualitative_visual_quantity_flows_through_fusion_and_structured_recipe() -> None:
    from app.services.fusion_service import RecipeFusionService
    from app.services.structured_recipe_service import StructuredRecipeService

    transcript_data = {
        "job_id": JOB_ID,
        "recipe_title": "Jeera Aloo",
        "segments": [
            {
                "segment_id": 0,
                "start": 0.0,
                "end": 15.0,
                "original_raw_text": "नमक डालें और मिलाएं।",
                "corrected_text": "नमक डालें और मिलाएं।",
                "corrections": [],
                "uncertain_terms": [],
                "quantity_changes": [],
                "needs_manual_review": False,
            }
        ],
    }
    draft_data = {
        "recipe_title": "Jeera Aloo",
        "description": "Simple spiced potatoes.",
        "servings": None,
        "preparation_time_minutes": None,
        "cooking_time_minutes": None,
        "ingredients": [
            {
                "name": "नमक",
                "quantity": None,
                "unit": None,
                "preparation": None,
                "confidence": "high",
                "source_segment_ids": [0],
                "needs_verification": False,
            }
        ],
        "instructions": [
            {
                "step_number": 1,
                "instruction": "नमक डालकर मिलाएं।",
                "start_timestamp": 0.0,
                "end_timestamp": 15.0,
                "ingredients_used": ["नमक"],
                "confidence": "high",
                "source_segment_ids": [0],
                "needs_verification": False,
            }
        ],
        "visual_checkpoints": [],
        "missing_information": [],
        "uncertain_information": [],
        "completeness_status": "partial",
        "verification_status": "partially_verified",
    }
    visual_result = VisualAnalysisResult(
        job_id=JOB_ID,
        frames_prefix=FRAMES_PREFIX,
        extraction_start_seconds=0.0,
        extraction_end_seconds=45.0,
        total_manifest_frames=2,
        analyzed_frame_count=2,
        observations=[
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000040",
                    "timestamp_seconds": 40.0,
                    "observation_type": "ingredient",
                    "description": "Salt text overlay reading 'Salt - to taste'.",
                    "ingredient_name": "Salt",
                    "quantity": "to taste",
                    "unit": None,
                    "visible_text": "Salt - to taste",
                    "confidence": "high",
                    "evidence_source": "text_overlay",
                    "needs_verification": False,
                }
            ),
            VisualObservation.model_validate(
                {
                    "frame_id": "frame_000045",
                    "timestamp_seconds": 45.0,
                    "observation_type": "ingredient",
                    "description": "Pinch of asafoetida shown in spoon.",
                    "ingredient_name": "Asafoetida",
                    "quantity": "chutki bhar",
                    "unit": None,
                    "visible_text": None,
                    "confidence": "medium",
                    "evidence_source": "visual_object",
                    "needs_verification": True,
                }
            ),
        ],
        unresolved_observations=[],
        model_used="gemini-3-flash-preview",
    )

    fusion = RecipeFusionService().fuse_data(
        transcript_data=transcript_data,
        recipe_draft_data=draft_data,
        visual_observations_data=visual_result.model_dump(mode="json"),
    )

    salt_fused = next(i for i in fusion.ingredients if i.canonical_name == "Salt")
    assert salt_fused.quantity is None
    assert salt_fused.quantity_note == "to taste"
    assert salt_fused.quantity_source == "visual_text_overlay"

    hing_fused = next(i for i in fusion.ingredients if i.canonical_name == "Asafoetida")
    assert hing_fused.quantity is None
    assert hing_fused.quantity_note == "chutki bhar"
    assert hing_fused.quantity_source == "visual_object"

    def fake_recipe_llm(_sys: str, user_prompt: str) -> str:
        payload = json.loads(user_prompt.split("PREPARED_EVIDENCE:\n", 1)[1])
        anchors = payload["event_anchors_chronological"]
        return json.dumps(
            {
                "recipe_title": "Jeera Aloo",
                "description": "Grounded spiced potato recipe.",
                "numbered_instructions": [
                    {
                        "anchor_id": anchor["anchor_id"],
                        "step_number": idx,
                        "instruction": f"Step {idx}: {anchor['raw_summary']}",
                        "stage": anchor["stage"],
                        "ingredients_used": anchor["ingredients_used"],
                        "intermediate_mixtures_used": anchor["intermediate_mixtures_used"],
                    }
                    for idx, anchor in enumerate(anchors, start=1)
                ],
                "visual_checkpoints": [],
                "missing_information": [],
                "additional_uncertainty_notes": [],
            }
        )

    recipe = StructuredRecipeService(
        app_settings=make_test_settings(),
        llm_caller=fake_recipe_llm,
    ).generate_recipe(fusion, recipe_title="Jeera Aloo")

    salt_out = next(i for i in recipe.ingredients if i.name == "Salt")
    assert salt_out.quantity is None
    assert salt_out.quantity_note == "to taste"
    assert salt_out.quantity_status == "approximate"
    assert not any("Salt" in msg and "Quantities are not specified" in msg for msg in recipe.missing_information)

    hing_out = next(i for i in recipe.ingredients if i.name == "Asafoetida")
    assert hing_out.quantity is None
    assert hing_out.quantity_note == "chutki bhar"
    assert hing_out.quantity_status == "uncertain"
    assert hing_out.needs_verification is True
