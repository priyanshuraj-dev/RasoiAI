# Andaaz Se — Planned AWS Architecture

> **Status:** Milestone 1 (Planning & Foundation). No AWS resources are provisioned or connected in this milestone.

## 1. Architectural Vision

**Andaaz Se** (*From memories to recipes*) transforms casual, multilingual home-cooking videos (Hindi, English, and Hinglish) into structured, beginner-friendly recipes with visual checkpoints.

Because video processing combines lightweight API/orchestration workloads with compute-intensive media & multimodal AI tasks, the target AWS architecture separates **control plane / API access** from **asynchronous media processing** and **agentic workflow orchestration**.

```
+-------------------+        +--------------------+        +--------------------+
|   AWS Amplify     | -----> | Amazon API Gateway | -----> |    AWS Lambda      |
| (Next.js Frontend)|        |   (HTTP / REST)    |        | (API & Presigners) |
+-------------------+        +--------------------+        +--------------------+
         |                                                           |
         | Direct presigned upload                                   v
         v                                                 +--------------------+
+-------------------+   S3 Event / SQS                     |  Amazon DynamoDB   |
|    Amazon S3      | -----------------------------------> | (Jobs, Metadata &  |
| (Raw Videos,      |                                      |  Recipes)          |
|  Audio & Frames)  |                                      +--------------------+
+-------------------+                                                ^
         |                                                           |
         | Heavy media & AI jobs                                     |
         v                                                           |
+--------------------------------------------------------------------+
|              AWS Lambda / ECS Fargate Workers                      |
|  - FFmpeg & OpenCV frame extraction                                |
|  - WhisperX timestamped transcription (Hindi / English / Hinglish) |
|  - Strands Agents + Multimodal AI alignment & recipe synthesis     |
+--------------------------------------------------------------------+
```

---

## 2. Planned Component Roles

### Amazon S3 (Object Storage)
- **Raw Video Storage:** Receives direct browser uploads via short-lived presigned URLs so large video payloads never bottleneck the API tier.
- **Derived Media Artifacts:** Stores extracted audio tracks, keyframe thumbnails, and visual checkpoint images partitioned by `user_id/job_id/`.
- **Lifecycle Policies:** Transitions raw source videos to infrequent-access or expires temporary intermediates after recipe generation completes.

### Amazon API Gateway (API Access)
- **Unified Entry Point:** Exposes REST/HTTP endpoints (e.g., upload initiation, job status polling, recipe retrieval, and `/api/health`) to the frontend.
- **Security & Throttling:** Enforces rate limiting, request validation, CORS policies, and future Amazon Cognito JWT authorizers.

### AWS Lambda (Lightweight Event-Driven Processing)
- **API Handlers:** Handles fast request/response operations such as generating S3 presigned upload URLs, querying recipe records, and returning job status.
- **Event Triggers:** Reacts to S3 `ObjectCreated` events to validate uploaded media metadata, initialize job records in DynamoDB, and dispatch processing tasks.

### ECS Fargate (Heavy Video-Processing Worker)
- **Long-Running Media Pipelines:** Runs containerized workers without Lambda's 15-minute execution limit or ephemeral storage constraints.
- **Media & Transcription Workloads:** Executes FFmpeg audio/frame extraction, OpenCV scene-change & visual checkpoint detection, and WhisperX multilingual speech transcription.
- **Scalability:** Scales task count dynamically based on queue depth (e.g., SQS backlog) while keeping idle compute cost low.

### Strands Agents (Agent Orchestration)
- **Multimodal Reasoning Pipeline:** Orchestrates specialized agents for:
  1. Cleaning and normalizing code-switched Hindi/English/Hinglish transcripts (e.g., converting colloquial *"andaaz se"* measurements into practical approximate quantities alongside traditional cues).
  2. Aligning timestamped spoken instructions with extracted keyframe visual events.
  3. Synthesizing structured recipe JSON (ingredients, equipment, prep/cook times, step-by-step instructions, sensory cues, and visual checkpoints).
- **Tool Integration:** Coordinates deterministic media tools (frame sampling, transcript windowing) with multimodal model calls and structured output validation.

### Amazon DynamoDB (Metadata & Recipes)
- **Job State Tracking:** Stores upload metadata, processing stage (`UPLOADED`, `TRANSCRIBING`, `EXTRACTING_FRAMES`, `SYNTHESIZING`, `COMPLETED`, `FAILED`), timestamps, and error diagnostics.
- **Structured Recipe Store:** Persists generated recipes, ingredient lists, bilingual/Hinglish notes, and S3 keys for visual checkpoint thumbnails using single-table or clean entity access patterns (`USER#...`, `RECIPE#...`, `JOB#...`).

### AWS Amplify (Frontend Hosting)
- **Next.js Hosting:** Builds, deploys, and serves the Next.js App Router frontend with CI/CD from the repository, edge caching, and environment-specific configuration.

### Amazon Cognito (Future Authentication)
- **Deferred Beyond Milestone 1:** Planned for user accounts, personal recipe collections, and private S3/DynamoDB access scoping when multi-user persistence is introduced.

---

## 3. Data Flow Summary (Future Milestones)

1. User selects a cooking video in the Next.js frontend hosted on **AWS Amplify**.
2. Frontend requests an upload slot via **Amazon API Gateway** -> **AWS Lambda**, receiving a presigned **Amazon S3** URL and creating a job entry in **Amazon DynamoDB**.
3. Browser uploads the video directly to **Amazon S3**.
4. **Amazon S3** triggers an **AWS Lambda** event handler that validates the object and queues a processing job for **ECS Fargate**.
5. **ECS Fargate** runs FFmpeg, OpenCV, and WhisperX, storing derived audio and keyframes back in **Amazon S3**.
6. **Strands Agents** orchestrates multimodal AI analysis over the aligned transcript and frames, writing the final structured recipe and visual checkpoint references to **Amazon DynamoDB**.
7. Frontend retrieves and renders the structured recipe via **Amazon API Gateway**.

---

## 4. Upload CORS & IAM Configuration (Milestone 2C -> Next Milestone)

- **Backend API CORS (`backend/app/main.py`):** Configured via `CORS_ORIGINS` (defaulting to `http://localhost:3000,http://127.0.0.1:3000`) so the Next.js client can call `POST /api/upload/presigned-url`.
- **S3 Bucket & IAM Alignment:**
  - Target bucket: `andaaz-se-videos-unique-id-620566329836-ap-south-1-an` in `ap-south-1`.
  - Backend IAM user (`andaaz-se-backend`) with policy `AndaazSeS3VideoAccess` signs private `PUT` presigned URLs (`ExpiresIn=300`, `signature_version=s3v4`, no `public-read` ACL) under `uploads/{uuid}/{sanitized_filename}`.
- **Required S3 Bucket CORS for Browser Direct Uploads (Next Milestone):**
  Before enabling browser-to-S3 `PUT` uploads in the frontend, ensure the S3 bucket CORS rules allow `PUT` requests with `Content-Type` from the frontend origin:

```json
[
  {
    "AllowedHeaders": ["Content-Type"],
    "AllowedMethods": ["PUT", "HEAD"],
    "AllowedOrigins": [
      "http://localhost:3000",
      "http://127.0.0.1:3000"
    ],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3000
  }
]
```

