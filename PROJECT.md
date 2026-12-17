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

---

## 6. Pending Milestones

- **Milestone 2:** Direct video upload flow (UI integration + backend upload endpoint / S3 presigned URLs).
- **Milestone 3:** Media preprocessing & timestamped transcription (FFmpeg, OpenCV keyframe extraction, WhisperX Hindi/English/Hinglish transcription).
- **Milestone 4:** Multimodal speech-to-visual alignment and structured recipe synthesis with Strands Agents.
- **Milestone 5:** Persistence & AWS cloud deployment (DynamoDB, S3, Lambda, API Gateway, ECS Fargate, Amplify, and Cognito authentication).
