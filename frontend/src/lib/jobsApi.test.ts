import assert from "node:assert/strict";
import test from "node:test";
import { AuthenticationRequiredError } from "./authToken.ts";
import {
  createProcessingJob,
  fetchJobRecipe,
  fetchProcessingJob,
  startJobProcessing,
} from "./jobsApi.ts";
import { uploadVideoDirectToS3 } from "./s3Upload.ts";

const mockTokenProvider = async () => "mock-cognito-access-token";

class MockXmlHttpRequest {
  headers: Record<string, string> = {};
  upload: { onprogress: ((event: ProgressEvent<EventTarget>) => void) | null } = {
    onprogress: null,
  };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;
  status = 0;
  responseText = "";

  open() {}
  setRequestHeader(name: string, value: string) {
    this.headers[name] = value;
  }
  send() {}
  abort() {
    this.onabort?.();
  }
  emitLoad(status: number, responseText = "") {
    this.status = status;
    this.responseText = responseText;
    this.onload?.();
  }
  emitError() {
    this.onerror?.();
  }
}

test("createProcessingJob sends filename and s3_object_key and returns saved job", async () => {
  let capturedUrl = "";
  let capturedInit: RequestInit | undefined;

  const mockFetch: typeof fetch = async (input, init) => {
    capturedUrl = String(input);
    capturedInit = init;
    return new Response(
      JSON.stringify({
        job_id: "11111111-2222-3333-4444-555555555555",
        filename: "gajar-halwa.mp4",
        s3_object_key: "uploads/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/gajar-halwa.mp4",
        status: "uploaded",
        current_stage: "upload",
        created_at: "2026-12-17T13:30:00Z",
        updated_at: "2026-12-17T13:30:00Z",
      }),
      { status: 201, headers: { "Content-Type": "application/json" } }
    );
  };

  const job = await createProcessingJob(
    {
      filename: "gajar-halwa.mp4",
      s3_object_key: "uploads/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/gajar-halwa.mp4",
    },
    { fetchFn: mockFetch, getToken: mockTokenProvider }
  );

  assert.equal(capturedUrl, "http://localhost:8000/api/jobs");
  assert.equal(capturedInit?.method, "POST");
  assert.equal(
    (capturedInit?.headers as Record<string, string>)?.Authorization,
    "Bearer mock-cognito-access-token"
  );
  assert.equal(job.job_id, "11111111-2222-3333-4444-555555555555");
  assert.equal(job.status, "uploaded");
  assert.equal(job.current_stage, "upload");
});

test("fetchProcessingJob retrieves job status by job_id and handles 404", async () => {
  const okFetch: typeof fetch = async (input, init) => {
    assert.equal(
      String(input),
      "http://localhost:8000/api/jobs/11111111-2222-3333-4444-555555555555"
    );
    assert.equal(
      (init?.headers as Record<string, string>)?.Authorization,
      "Bearer mock-cognito-access-token"
    );
    return new Response(
      JSON.stringify({
        job_id: "11111111-2222-3333-4444-555555555555",
        filename: "gajar-halwa.mp4",
        s3_object_key: "uploads/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/gajar-halwa.mp4",
        status: "queued",
        current_stage: "queue",
        created_at: "2026-12-17T13:30:00Z",
        updated_at: "2026-12-17T13:31:00Z",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  const job = await fetchProcessingJob("11111111-2222-3333-4444-555555555555", {
    fetchFn: okFetch,
    getToken: mockTokenProvider,
  });
  assert.equal(job.status, "queued");

  const notFoundFetch: typeof fetch = async () =>
    new Response(JSON.stringify({ detail: "Processing job was not found." }), {
      status: 404,
      headers: { "Content-Type": "application/json" },
    });

  await assert.rejects(
    () =>
      fetchProcessingJob("00000000-0000-0000-0000-000000000000", {
        fetchFn: notFoundFetch,
        getToken: mockTokenProvider,
      }),
    /Processing job was not found/
  );
});

test("job registration runs only after S3 upload succeeds and preserves object_key for retry", async () => {
  const file = new File(["video-data"], "halwa.mp4", { type: "video/mp4" });
  const callLog: string[] = [];

  const mockFetch: typeof fetch = async (input) => {
    const url = String(input);
    callLog.push(url);

    if (url.endsWith("/api/upload/presigned-url")) {
      return new Response(
        JSON.stringify({
          upload_url: "https://bucket.s3.ap-south-1.amazonaws.com/uploads/u1/halwa.mp4",
          object_key: "uploads/123e4567-e89b-12d3-a456-426614174000/halwa.mp4",
          required_headers: { "Content-Type": "video/mp4" },
          expires_in: 300,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }

    // Simulate transient DynamoDB failure on first POST /api/jobs, then success on retry.
    const jobAttempts = callLog.filter((item) => item.endsWith("/api/jobs")).length;
    if (jobAttempts === 1) {
      return new Response(
        JSON.stringify({ detail: "Unable to create the processing job right now." }),
        { status: 502, headers: { "Content-Type": "application/json" } }
      );
    }

    return new Response(
      JSON.stringify({
        job_id: "aaaaaaaa-1111-2222-3333-bbbbbbbbbbbb",
        filename: "halwa.mp4",
        s3_object_key: "uploads/123e4567-e89b-12d3-a456-426614174000/halwa.mp4",
        status: "uploaded",
        current_stage: "upload",
        created_at: "2026-12-17T13:35:00Z",
        updated_at: "2026-12-17T13:35:00Z",
      }),
      { status: 201, headers: { "Content-Type": "application/json" } }
    );
  };

  // 1. If S3 upload fails, /api/jobs is never called
  const failingXhr = new MockXmlHttpRequest();
  const failedUpload = uploadVideoDirectToS3({
    file,
    filename: "halwa.mp4",
    contentType: "video/mp4",
    fetchFn: mockFetch,
    getToken: mockTokenProvider,
    createXhr: () => failingXhr as unknown as XMLHttpRequest,
  });
  await new Promise((r) => setTimeout(r, 10));
  failingXhr.emitError();
  await assert.rejects(failedUpload);
  assert.equal(callLog.filter((u) => u.endsWith("/api/jobs")).length, 0);

  // 2. S3 upload succeeds -> returns objectKey -> POST /api/jobs fails once -> retry succeeds without re-uploading
  const okXhr = new MockXmlHttpRequest();
  const uploadPromise = uploadVideoDirectToS3({
    file,
    filename: "halwa.mp4",
    contentType: "video/mp4",
    fetchFn: mockFetch,
    getToken: mockTokenProvider,
    createXhr: () => okXhr as unknown as XMLHttpRequest,
  });
  await new Promise((r) => setTimeout(r, 10));
  okXhr.emitLoad(200);
  const uploadResult = await uploadPromise;
  assert.equal(
    uploadResult.objectKey,
    "uploads/123e4567-e89b-12d3-a456-426614174000/halwa.mp4"
  );

  await assert.rejects(
    () =>
      createProcessingJob(
        { filename: "halwa.mp4", s3_object_key: uploadResult.objectKey },
        { fetchFn: mockFetch, getToken: mockTokenProvider }
      ),
    /Unable to create the processing job/
  );

  const retriedJob = await createProcessingJob(
    { filename: "halwa.mp4", s3_object_key: uploadResult.objectKey },
    { fetchFn: mockFetch, getToken: mockTokenProvider }
  );
  assert.equal(retriedJob.job_id, "aaaaaaaa-1111-2222-3333-bbbbbbbbbbbb");
  assert.equal(callLog.filter((u) => u.endsWith("/api/upload/presigned-url")).length, 2);
  assert.equal(callLog.filter((u) => u.endsWith("/api/jobs")).length, 2);
});

test("startJobProcessing triggers backend pipeline and handles 409 conflict cleanly", async () => {
  const requests: Array<{ url: string; method?: string; body?: string; auth?: string }> = [];

  const mockFetch: typeof fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input.toString();
    requests.push({
      url,
      method: init?.method,
      body: typeof init?.body === "string" ? init.body : undefined,
      auth: (init?.headers as Record<string, string>)?.Authorization,
    });

    if (requests.length === 1) {
      return new Response(
        JSON.stringify({
          job_id: "job-xyz",
          filename: "dal-tadka.mp4",
          s3_object_key: "uploads/u1/dal-tadka.mp4",
          status: "processing",
          current_stage: "preprocessing",
          created_at: "2026-12-18T00:00:00Z",
          updated_at: "2026-12-18T00:01:00Z",
        }),
        { status: 202 }
      );
    }

    return new Response(
      JSON.stringify({ detail: "Job cannot start preprocessing from status 'processing'." }),
      { status: 409 }
    );
  };

  const started = await startJobProcessing(
    "job-xyz",
    { recipe_title: "  Dal Tadka  " },
    { fetchFn: mockFetch, getToken: mockTokenProvider }
  );

  assert.equal(started.status, "processing");
  assert.equal(started.current_stage, "preprocessing");
  assert.equal(requests[0]?.method, "POST");
  assert.equal(requests[0]?.auth, "Bearer mock-cognito-access-token");
  assert.ok(requests[0]?.url.endsWith("/api/jobs/job-xyz/process"));
  assert.equal(requests[0]?.body, JSON.stringify({ recipe_title: "Dal Tadka" }));

  await assert.rejects(
    () =>
      startJobProcessing("job-xyz", undefined, {
        fetchFn: mockFetch,
        getToken: mockTokenProvider,
      }),
    /Job cannot start preprocessing from status 'processing'/
  );
});

test("fetchJobRecipe retrieves structured recipe or surfaces not-ready errors", async () => {
  let attempt = 0;

  const mockFetch: typeof fetch = async (input, init) => {
    attempt += 1;
    const url = typeof input === "string" ? input : input.toString();
    assert.ok(url.endsWith("/api/jobs/job-xyz/recipe"));
    assert.equal(
      (init?.headers as Record<string, string>)?.Authorization,
      "Bearer mock-cognito-access-token"
    );

    if (attempt === 1) {
      return new Response(
        JSON.stringify({ detail: "Structured recipe is not available yet (current status: 'processing')." }),
        { status: 409 }
      );
    }

    return new Response(
      JSON.stringify({
        job_id: "job-xyz",
        recipe_title: "Dal Tadka",
        description: "Comforting tempered yellow lentils.",
        preparation_time: null,
        cooking_time: "20 minutes",
        servings: "3",
        ingredients: [
          {
            ingredient_id: "ing_1",
            name: "Toor Dal",
            original_names: ["तुअर दाल"],
            forms: [],
            quantity: 1,
            unit: "cup",
            quantity_status: "exact",
            quantity_provenance: "Spoken segment seg_0",
            evidence_status: "corroborated",
            confidence: "high",
            needs_verification: false,
            uncertainty_note: null,
            evidence_refs: [],
          },
        ],
        intermediate_mixtures: [],
        numbered_instructions: [
          {
            step_number: 1,
            instruction: "Rinse and pressure cook the lentils until soft.",
            stage: "cooking",
            timestamp_start: 2,
            timestamp_end: 14,
            timestamp_precision: "segment_level",
            timestamp_note: "Audio segment range",
            ingredients_used: ["Toor Dal"],
            intermediate_mixtures_used: [],
            consolidated_event_ids: ["evt_1"],
            evidence_status: "audio_only",
            confidence: "high",
            needs_verification: false,
            evidence_refs: [],
          },
        ],
        visual_checkpoints: [],
        substitutions: [],
        missing_information: ["Exact water volume was not stated."],
        uncertainty_notes: [],
        verification_status: "partially_verified",
        source_coverage_note: "Full audio and visual frames processed.",
        model_used: "gemini-3-flash-preview",
      }),
      { status: 200 }
    );
  };

  await assert.rejects(
    () =>
      fetchJobRecipe("job-xyz", {
        fetchFn: mockFetch,
        getToken: mockTokenProvider,
      }),
    /Structured recipe is not available yet/
  );

  const recipe = await fetchJobRecipe("job-xyz", {
    fetchFn: mockFetch,
    getToken: mockTokenProvider,
  });
  assert.equal(recipe.recipe_title, "Dal Tadka");
  assert.equal(recipe.ingredients.length, 1);
  assert.equal(recipe.numbered_instructions[0]?.step_number, 1);
  assert.equal(recipe.missing_information.length, 1);
});

test("jobsApi endpoints raise AuthenticationRequiredError on HTTP 401", async () => {
  const unauthFetch: typeof fetch = async () =>
    new Response(JSON.stringify({ detail: "Authentication credentials were missing or malformed." }), {
      status: 401,
      headers: { "Content-Type": "application/json" },
    });

  await assert.rejects(
    () =>
      createProcessingJob(
        {
          filename: "halwa.mp4",
          s3_object_key: "uploads/123e4567-e89b-12d3-a456-426614174000/halwa.mp4",
        },
        { fetchFn: unauthFetch, getToken: mockTokenProvider }
      ),
    AuthenticationRequiredError
  );

  await assert.rejects(
    () =>
      fetchProcessingJob("job-xyz", {
        fetchFn: unauthFetch,
        getToken: mockTokenProvider,
      }),
    AuthenticationRequiredError
  );

  await assert.rejects(
    () =>
      startJobProcessing("job-xyz", undefined, {
        fetchFn: unauthFetch,
        getToken: mockTokenProvider,
      }),
    AuthenticationRequiredError
  );

  await assert.rejects(
    () =>
      fetchJobRecipe("job-xyz", {
        fetchFn: unauthFetch,
        getToken: mockTokenProvider,
      }),
    AuthenticationRequiredError
  );
});
