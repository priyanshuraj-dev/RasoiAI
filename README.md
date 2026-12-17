# Andaaz Se

**From memories to recipes.**

Andaaz Se is an AI-powered multimodal recipe extraction application that preserves traditional home-cooking knowledge by turning casual Hindi, English, and Hinglish cooking videos into structured, beginner-friendly recipes with visual checkpoints.

> **Current Status:** Milestone 3A (DynamoDB Job Management). Videos upload directly from the browser to Amazon S3, register persistent processing jobs in DynamoDB (`andaaz-se-jobs`) after `HeadObject` verification, and support status lookup/transitions. Background media processing, transcription, and AI synthesis remain pending.

---

## Repository Structure

```text
.
├── frontend/               # Next.js (App Router) + TypeScript + Tailwind CSS
├── backend/                # Python FastAPI service
├── infrastructure/         # Reserved for future AWS IaC definitions
├── docs/                   # Architecture and planning documentation
│   └── aws-architecture.md
├── PROJECT.md              # Project roadmap, stack, and milestones
├── README.md               # Local setup and run instructions
└── .gitignore
```

---

## Prerequisites

- **Node.js** 20+ and **npm**
- **Python** 3.11+ and **pip**

---

## Running the Backend (FastAPI)

1. Navigate to the backend directory:

   ```bash
   cd backend
   ```

2. Create and activate a virtual environment:

   **Windows (PowerShell):**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

   **macOS / Linux:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

3. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

4. (Optional) Copy `.env.example` to `.env` if you want to customize ports or CORS origins:

   ```bash
   cp .env.example .env
   ```

5. Start the development server:

   ```bash
   uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
   ```

6. Verify the health endpoint at [http://localhost:8000/api/health](http://localhost:8000/api/health):

   ```json
   {
     "status": "ok",
     "message": "Andaaz Se backend is running"
   }
   ```

---

## Running the Frontend (Next.js)

1. Open a second terminal and navigate to the frontend directory:

   ```bash
   cd frontend
   ```

2. Install dependencies:

   ```bash
   npm install
   ```

3. (Optional) Copy `.env.example` to `.env.local` if your backend runs on a non-default URL:

   ```bash
   cp .env.example .env.local
   ```

4. Start the development server:

   ```bash
   npm run dev
   ```

5. Open [http://localhost:3000](http://localhost:3000) in your browser. The footer includes a live backend status indicator that verifies communication with `GET /api/health`.

---

## Production Build Check (Frontend)

```bash
cd frontend
npm run build
```

---

## Documentation

- [PROJECT.md](./PROJECT.md) — Overview, planned features, tech stack, and milestone tracker.
- [docs/aws-architecture.md](./docs/aws-architecture.md) — Planned AWS services and Strands Agents orchestration architecture.
