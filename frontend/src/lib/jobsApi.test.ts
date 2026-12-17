import assert from "node:assert/strict";
import test from "node:test";
import { createProcessingJob, fetchProcessingJob } from "./jobsApi.ts";
import { uploadVideoDirectToS3 } from "./s3Upload.ts";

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
    { fetchFn: mockFetch }
  );

  assert.equal(capturedUrl, "http://localhost:8000/api/jobs");
  assert.equal(capturedInit?.method, "POST");
  assert.equal(job.job_id, "11111111-2222-3333-4444-555555555555");
  assert.equal(job.status, "uploaded");
  assert.equal(job.current_stage, "upload");
});

test("fetchProcessingJob retrieves job status by job_id and handles 404", async () => {
  const okFetch: typeof fetch = async (input) => {
    assert.equal(
      String(input),
      "http://localhost:8000/api/jobs/11111111-2222-3333-4444-555555555555"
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
        { fetchFn: mockFetch }
      ),
    /Unable to create the processing job/
  );

  const retriedJob = await createProcessingJob(
    { filename: "halwa.mp4", s3_object_key: uploadResult.objectKey },
    { fetchFn: mockFetch }
  );
  assert.equal(retriedJob.job_id, "aaaaaaaa-1111-2222-3333-bbbbbbbbbbbb");
  assert.equal(callLog.filter((u) => u.endsWith("/api/upload/presigned-url")).length, 2);
  assert.equal(callLog.filter((u) => u.endsWith("/api/jobs")).length, 2);
});
