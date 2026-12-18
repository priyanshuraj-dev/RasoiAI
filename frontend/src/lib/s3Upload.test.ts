import assert from "node:assert/strict";
import test from "node:test";
import { AuthenticationRequiredError } from "./authToken.ts";
import {
  PresignedUrlExpiredError,
  requestPresignedUploadUrl,
  UploadCancelledError,
  uploadVideoDirectToS3,
  type UploadProgressInfo,
} from "./s3Upload.ts";

const mockTokenProvider = async () => "mock-cognito-access-token";

class MockXmlHttpRequest {
  method = "";
  url = "";
  asyncFlag = true;
  headers: Record<string, string> = {};
  sentBody: unknown = null;
  status = 0;
  responseText = "";
  aborted = false;

  upload: { onprogress: ((event: ProgressEvent<EventTarget>) => void) | null } = {
    onprogress: null,
  };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;

  open(method: string, url: string, asyncFlag = true) {
    this.method = method;
    this.url = url;
    this.asyncFlag = asyncFlag;
  }

  setRequestHeader(name: string, value: string) {
    this.headers[name] = value;
  }

  send(body: unknown) {
    this.sentBody = body;
  }

  abort() {
    this.aborted = true;
    this.onabort?.();
  }

  emitProgress(loaded: number, total: number) {
    this.upload.onprogress?.({
      lengthComputable: true,
      loaded,
      total,
    } as ProgressEvent<EventTarget>);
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

test("requestPresignedUploadUrl posts metadata and extracts backend error messages", async () => {
  let capturedUrl = "";
  let capturedInit: RequestInit | undefined;

  const okFetch: typeof fetch = async (input, init) => {
    capturedUrl = String(input);
    capturedInit = init;
    return new Response(
      JSON.stringify({
        upload_url: "https://example-bucket.s3.ap-south-1.amazonaws.com/signed",
        object_key: "uploads/uuid-1/halwa.mp4",
        required_headers: { "Content-Type": "video/mp4" },
        expires_in: 300,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  const payload = await requestPresignedUploadUrl(
    { filename: "halwa.mp4", content_type: "video/mp4", file_size: 2048 },
    { fetchFn: okFetch, getToken: mockTokenProvider }
  );

  assert.equal(capturedUrl, "http://localhost:8000/api/upload/presigned-url");
  assert.equal(capturedInit?.method, "POST");
  assert.equal(
    (capturedInit?.headers as Record<string, string>)?.Authorization,
    "Bearer mock-cognito-access-token"
  );
  assert.equal(
    capturedInit?.body,
    JSON.stringify({ filename: "halwa.mp4", content_type: "video/mp4", file_size: 2048 })
  );
  assert.equal(payload.object_key, "uploads/uuid-1/halwa.mp4");

  const errorFetch: typeof fetch = async () =>
    new Response(JSON.stringify({ detail: "Storage unavailable" }), {
      status: 503,
      headers: { "Content-Type": "application/json" },
    });

  await assert.rejects(
    () =>
      requestPresignedUploadUrl(
        { filename: "halwa.mp4", content_type: "video/mp4", file_size: 2048 },
        { fetchFn: errorFetch, getToken: mockTokenProvider }
      ),
    /Storage unavailable/
  );

  const unauthFetch: typeof fetch = async () =>
    new Response(JSON.stringify({ detail: "Unauthorized" }), {
      status: 401,
      headers: { "Content-Type": "application/json" },
    });

  await assert.rejects(
    () =>
      requestPresignedUploadUrl(
        { filename: "halwa.mp4", content_type: "video/mp4", file_size: 2048 },
        { fetchFn: unauthFetch, getToken: mockTokenProvider }
      ),
    AuthenticationRequiredError
  );
});

test("uploadVideoDirectToS3 sends raw File via PUT with required headers and tracks progress", async () => {
  const file = new File(["video-bytes"], "tadka.mp4", { type: "video/mp4" });
  const mockXhr = new MockXmlHttpRequest();
  const phases: string[] = [];
  const progressEvents: UploadProgressInfo[] = [];

  let backendAuthHeader: string | undefined;
  const mockFetch: typeof fetch = async (_input, init) => {
    backendAuthHeader = (init?.headers as Record<string, string>)?.Authorization;
    return new Response(
      JSON.stringify({
        upload_url: "https://andaaz-se-bucket.s3.ap-south-1.amazonaws.com/uploads/abc/tadka.mp4?X-Amz-Signature=123",
        object_key: "uploads/abc/tadka.mp4",
        required_headers: {
          "Content-Type": "video/mp4",
          "x-amz-acl": "public-read",
          Authorization: "Bearer should-never-reach-s3",
        },
        expires_in: 300,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  const uploadPromise = uploadVideoDirectToS3({
    file,
    filename: "tadka.mp4",
    contentType: "video/mp4",
    onPhaseChange: (phase) => phases.push(phase),
    onProgress: (progress) => progressEvents.push(progress),
    fetchFn: mockFetch,
    getToken: mockTokenProvider,
    createXhr: () => mockXhr as unknown as XMLHttpRequest,
  });

  // Allow presigned fetch promise microtask to settle and open XHR.
  await new Promise((resolve) => setTimeout(resolve, 10));

  assert.equal(backendAuthHeader, "Bearer mock-cognito-access-token");
  assert.equal(mockXhr.method, "PUT");
  assert.match(mockXhr.url, /^https:\/\/andaaz-se-bucket\.s3\.ap-south-1\.amazonaws\.com\//);
  assert.deepEqual(mockXhr.headers, { "Content-Type": "video/mp4" });
  assert.equal("Authorization" in mockXhr.headers, false);
  assert.equal(mockXhr.sentBody, file);

  mockXhr.emitProgress(5, 10);
  mockXhr.emitLoad(200);

  const result = await uploadPromise;
  assert.deepEqual(phases, ["preparing", "uploading"]);
  assert.deepEqual(result, {
    objectKey: "uploads/abc/tadka.mp4",
    expiresIn: 300,
  });
  assert.equal(progressEvents[0]?.percent, 0);
  assert.equal(progressEvents[1]?.percent, 50);
  assert.equal(progressEvents[2]?.percent, 100);
});

test("uploadVideoDirectToS3 surfaces expired presigned URLs, network errors, and cancellation", async () => {
  const file = new File(["video-bytes"], "chai.webm", { type: "video/webm" });
  const mockFetch: typeof fetch = async () =>
    new Response(
      JSON.stringify({
        upload_url: "https://example.s3.ap-south-1.amazonaws.com/signed",
        object_key: "uploads/def/chai.webm",
        required_headers: { "Content-Type": "video/webm" },
        expires_in: 300,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );

  // 1. Expired presigned URL (S3 403 XML)
  const expiredXhr = new MockXmlHttpRequest();
  const expiredPromise = uploadVideoDirectToS3({
    file,
    filename: "chai.webm",
    contentType: "video/webm",
    fetchFn: mockFetch,
    getToken: mockTokenProvider,
    createXhr: () => expiredXhr as unknown as XMLHttpRequest,
  });
  await new Promise((resolve) => setTimeout(resolve, 10));
  expiredXhr.emitLoad(
    403,
    "<Error><Code>AccessDenied</Code><Message>Request has expired</Message></Error>"
  );
  await assert.rejects(expiredPromise, PresignedUrlExpiredError);

  // 2. Network / CORS failure
  const networkXhr = new MockXmlHttpRequest();
  const networkPromise = uploadVideoDirectToS3({
    file,
    filename: "chai.webm",
    contentType: "video/webm",
    fetchFn: mockFetch,
    getToken: mockTokenProvider,
    createXhr: () => networkXhr as unknown as XMLHttpRequest,
  });
  await new Promise((resolve) => setTimeout(resolve, 10));
  networkXhr.emitError();
  await assert.rejects(networkPromise, /CORS|network/i);

  // 3. User cancellation via AbortController
  const cancelXhr = new MockXmlHttpRequest();
  const controller = new AbortController();
  const cancelPromise = uploadVideoDirectToS3({
    file,
    filename: "chai.webm",
    contentType: "video/webm",
    signal: controller.signal,
    fetchFn: mockFetch,
    getToken: mockTokenProvider,
    createXhr: () => cancelXhr as unknown as XMLHttpRequest,
  });
  await new Promise((resolve) => setTimeout(resolve, 10));
  controller.abort();
  assert.equal(cancelXhr.aborted, true);
  await assert.rejects(cancelPromise, UploadCancelledError);
});
