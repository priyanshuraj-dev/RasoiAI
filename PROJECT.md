# Andaaz Se — Project Documentation

**Tagline:** *From memories to recipes.*

## 1. Project Overview

**Andaaz Se** is an AI-powered multimodal recipe extraction application designed to preserve traditional home-cooking knowledge. Users upload casual cooking videos where family members or home cooks explain dishes in Hindi, English, or Hinglish, and the application converts those unstructured kitchen stories into structured, beginner-friendly recipes complete with visual checkpoints.

---

## 2. Features Planned

1. **Timestamped Speech Transcription:** Extract accurate, timestamped transcripts from Hindi, English, and code-switched Hinglish narration.
2. **Relevant Keyframe Extraction:** Sample and detect visually meaningful cooking transitions (heating oil, tempering spices, simmering, texture changes).
3. **Speech-to-Visual Alignment:** Synchronize spoken instructions and colloquial measurements (*"andaaz se"*) with the exact visual events in the video.
4. **Multimodal Cooking Understanding:** Interpret culinary actions, equipment, heat levels, and ingredient transformations using multimodal AI.
5. **Structured Recipe Generation:** Produce clear ingredient lists (with practical beginner approximations alongside spoken cues) and step-by-step instructions.
6. **Visual Checkpoints:** Surface visual and sensory checkpoints for every cooking stage so beginners know what each step should look, smell, and sound like.

---

## 3. Technology Stack

### Frontend
- **Framework:** Next.js (App Router)
- **Language:** TypeScript
- **Styling:** Tailwind CSS

### Backend
- **Language:** Python
- **Framework:** FastAPI + Uvicorn

### Planned AWS & AI Stack (Later Milestones)
- **AWS Open-Source:** Strands Agents (agentic workflow orchestration)
- **AWS Cloud Services:**
  - Amazon S3 (raw video, audio, and extracted frame storage)
  - AWS Lambda (API handlers, presigned URL generation, S3 event triggers)
  - Amazon API Gateway (REST/HTTP API access and throttling)
  - Amazon DynamoDB (job state, metadata, and structured recipes)
  - ECS Fargate (containerized heavy video-processing workers)
  - AWS Amplify (frontend hosting and CI/CD)
  - Amazon Cognito (authentication when multi-user accounts are added)
- **Supporting Media & AI Libraries:**
  - FFmpeg
  - OpenCV
  - WhisperX
  - Multimodal AI model

---

## 4. Architecture

Andaaz Se uses a decoupled monorepo architecture:
- `frontend/` hosts the Next.js App Router web client.
- `backend/` hosts the modular FastAPI API service (`app/core`, `app/routers`, `app/services`).
- `docs/` contains system architecture documentation, including [docs/aws-architecture.md](./docs/aws-architecture.md).
- `infrastructure/` is reserved for future Infrastructure as Code definitions.

In future milestones, lightweight API and presigned upload orchestration will run via Amazon API Gateway and AWS Lambda, heavy video/audio/AI processing will run on ECS Fargate orchestrated by Strands Agents, media artifacts will reside in Amazon S3, and recipe/job metadata will be persisted in Amazon DynamoDB.

---

## 5. Completed Milestones

### Milestone 1 — Initial Project Setup & Foundation (Completed)
- Initialized monorepo structure (`frontend/`, `backend/`, `infrastructure/`, `docs/`, `README.md`, `PROJECT.md`, `.gitignore`).
- Built responsive Next.js + TypeScript + Tailwind CSS landing page with a warm Indian culinary aesthetic across all 7 core sections (Navbar, Hero, UI-only Video Upload Preview, How It Works, Interactive Sample Recipe with Visual Checkpoints, Why Andaaz Se, and Footer with live backend status indicator).
- Built modular FastAPI backend with environment-driven configuration, CORS middleware, and `GET /api/health`.
- Documented planned AWS architecture in [docs/aws-architecture.md](./docs/aws-architecture.md).
- Verified frontend build, backend startup, health endpoint, and frontend-backend CORS communication.

### Milestone 2A — Video Selection and Preview (Completed)
- Separated video validation and formatting logic into `frontend/src/lib/videoValidation.ts` (format/MIME/extension checks, configurable `NEXT_PUBLIC_MAX_VIDEO_SIZE_MB` defaulting to `500` MB, file size/duration formatting, and browser `<video>` metadata playability probing).
- Built reusable upload UI components (`frontend/src/components/upload/VideoDropzone.tsx` and `frontend/src/components/upload/VideoPreviewCard.tsx`) and integrated them into `frontend/src/components/UploadShowcase.tsx`.
- Implemented click-to-browse, drag-and-drop, embedded `<video>` preview via browser `URL.createObjectURL`, duration/size/resolution display, change/remove controls, and guaranteed `URL.revokeObjectURL` cleanup on file change, validation error, or component unmount.
- Added Node unit tests for validation and formatting in `frontend/src/lib/videoValidation.test.ts`.

**Implementation Decisions (Milestone 2A):**
- Validated both MIME type and file extension (with an extension fallback when the OS leaves `.mov` `file.type` empty) to reject disguised or unsupported files early.
- Added an offscreen `<video preload="metadata">` probe before rendering the preview card so corrupt or non-video files fail cleanly with an alert and never leave stale object URLs.
- Handled WebM containers that report `Infinity` duration on `loadedmetadata` by seeking to resolve duration before failing.

### Milestone 2C — Backend S3 Integration & Presigned URL Generation (Completed)
- Added `boto3` to `backend/requirements.txt` and extended `backend/app/core/config.py` (`Settings`) and `backend/.env.example` with AWS credentials, region (`ap-south-1`), bucket name, presigned URL expiry (`300s`), and `500 MB` upload size limit.
- Created reusable `S3Service` in `backend/app/services/s3_service.py` using `boto3` with `s3v4` signatures, UUID-prefixed object keys (`uploads/{uuid}/{sanitized_filename}`), `Content-Type` signing, and no `public-read` ACL.
- Created request/response validation schemas in `backend/app/schemas/upload.py` and implemented `POST /api/upload/presigned-url` in `backend/app/routers/upload.py`.
- Added mocked unit and endpoint tests in `backend/tests/test_presigned_upload.py` and documented required S3 bucket CORS configuration in [docs/aws-architecture.md](./docs/aws-architecture.md).

### Milestone 2D — Direct Browser-to-S3 Video Upload (Completed)
- Extended `frontend/src/lib/videoValidation.ts` to expose canonical MIME types (`video/mp4`, `video/quicktime`, `video/webm`) alongside format labels so presign and S3 `PUT` headers match even when desktop browsers omit `file.type` for `.mov` files.
- Configured regional `ap-south-1` S3 endpoint (`https://s3.ap-south-1.amazonaws.com`) and virtual-hosted addressing in `backend/app/services/s3_service.py` so presigned URLs target `{bucket}.s3.ap-south-1.amazonaws.com` directly without `307` redirects.
- Created `frontend/src/lib/s3Upload.ts` implementing `POST /api/upload/presigned-url` requests and direct browser-to-S3 HTTP `PUT` uploads via `XMLHttpRequest` with real upload progress reporting, `AbortController`-backed cancellation, exact `required_headers` forwarding (excluding any ACL header), and expired-URL / CORS / network error handling.
- Integrated upload states (`preparing`, `uploading`, `success`, `cancelled`, `error`), progress percentage bar, duplicate-upload locking, **Cancel Upload** control, and retained `object_key` state into `frontend/src/components/UploadShowcase.tsx` and `frontend/src/components/upload/VideoPreviewCard.tsx`.
- Added mocked unit tests for presigned request and XHR direct upload behavior in `frontend/src/lib/s3Upload.test.ts`.

### Milestone 3A — DynamoDB Integration & Video Processing Job Management (Completed)
- Configured `DYNAMODB_TABLE_NAME=andaaz-se-jobs` in `backend/app/core/config.py` and `backend/.env.example`.
- Added `S3Service.verify_object_exists` (`HeadObject`) in `backend/app/services/s3_service.py` to confirm uploaded videos actually exist and are non-empty in S3 before registering jobs.
- Created `DynamoDBService` in `backend/app/services/dynamodb_service.py` using `boto3` (`table.put_item` with `attribute_not_exists(job_id)`, partition-key `table.get_item` without `Scan`, and conditional `table.update_item` status transitions).
- Created job schemas (`backend/app/schemas/jobs.py`) enforcing `uploads/{uuid}/{sanitized_filename}` object keys, matching extensions, extensible job fields, and strict status transitions (`uploaded`, `queued`, `processing`, `completed`, `failed`), and implemented `POST /api/jobs`, `GET /api/jobs/{job_id}`, and `PATCH /api/jobs/{job_id}/status` in `backend/app/routers/jobs.py`.
- Created `frontend/src/lib/jobsApi.ts` and updated `frontend/src/components/UploadShowcase.tsx` to register jobs after S3 upload succeeds, display Job ID/status/stage, allow status refresh via `GET /api/jobs/{job_id}`, and preserve `s3_object_key` for retry if job registration fails.
- Added mocked backend tests (`backend/tests/test_jobs.py`) and frontend tests (`frontend/src/lib/jobsApi.test.ts`).

### Milestone 4A — S3 Video Download & FFmpeg Audio Extraction (Completed)
- Extended `backend/app/services/s3_service.py` with `download_file`, `upload_file`, and `upload_json` helpers for temporary-file S3 transfers without exposing credentials or public-read ACLs.
- Extended `backend/app/services/dynamodb_service.py` and `backend/app/schemas/jobs.py` with conditional preprocessing lifecycle methods (`begin_preprocessing`, `complete_preprocessing`, `fail_preprocessing`), `VideoMetadata`, and `Decimal` conversion for DynamoDB numeric fields.
- Created `backend/app/services/preprocessing_service.py` (`PreprocessingService`) using `tempfile.TemporaryDirectory`, `ffprobe` stream inspection, `ffmpeg` mono 16 kHz `pcm_s16le` WAV extraction, empty-audio/no-audio-stream validation, and S3 uploads to `processed/{job_id}/audio.wav` and `processed/{job_id}/metadata.json`.
- Added local CLI entry point (`backend/app/cli/preprocess.py`) and development-only `POST /api/jobs/{job_id}/preprocess` endpoint in `backend/app/routers/jobs.py`.
- Verified with 26 mocked/unit tests (`backend/tests/test_preprocessing.py`) and live AWS integration testing against cooking-video job `683c8169-a4b1-4d47-b43a-b3a7d0856ffb`.

**Remaining Limitations (After Milestone 4A):**
- Audio transcription (WhisperX), keyframe extraction (OpenCV), and AI recipe synthesis (Strands Agents) are not yet implemented; processed jobs remain at `status: "processing"`, `current_stage: "preprocessing"`.
- Preprocessing currently runs synchronously via CLI or the development-only endpoint rather than asynchronous SQS/ECS Fargate workers.

---

## 6. Pending Milestones

- **Milestone 4B:** WhisperX timestamped transcription (Hindi/English/Hinglish) and OpenCV keyframe extraction.
- **Milestone 4C / 5:** Multimodal speech-to-visual alignment and structured recipe synthesis with Strands Agents, plus SQS/Lambda/ECS Fargate workers, Amplify, and Cognito authentication.
