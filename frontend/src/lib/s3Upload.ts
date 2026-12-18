import {
  buildFastApiHttpError,
  getApiBaseUrl,
} from "./api.ts";
import {
  resolveAccessToken,
  type CognitoTokenProvider,
} from "./authToken.ts";

export interface PresignedUrlRequestPayload {
  filename: string;
  content_type: string;
  file_size: number;
}

export interface PresignedUrlResponsePayload {
  upload_url: string;
  object_key: string;
  required_headers: Record<string, string>;
  expires_in: number;
}

export interface UploadProgressInfo {
  loadedBytes: number;
  totalBytes: number;
  percent: number;
}

export type UploadPhase =
  | "idle"
  | "preparing"
  | "uploading"
  | "success"
  | "cancelled"
  | "error";

export class UploadCancelledError extends Error {
  constructor(message = "Upload cancelled.") {
    super(message);
    this.name = "UploadCancelledError";
  }
}

export class PresignedUrlExpiredError extends Error {
  constructor(
    message = "The upload link expired before the transfer completed. Please retry to get a fresh upload link."
  ) {
    super(message);
    this.name = "PresignedUrlExpiredError";
  }
}

export async function requestPresignedUploadUrl(
  payload: PresignedUrlRequestPayload,
  options?: {
    signal?: AbortSignal;
    fetchFn?: typeof fetch;
    getToken?: CognitoTokenProvider;
  }
): Promise<PresignedUrlResponsePayload> {
  if (options?.signal?.aborted) {
    throw new UploadCancelledError();
  }

  const fetchImpl = options?.fetchFn ?? fetch;
  const accessToken = await resolveAccessToken(options?.getToken);

  if (options?.signal?.aborted) {
    throw new UploadCancelledError();
  }

  let response: Response;
  try {
    response = await fetchImpl(`${getApiBaseUrl()}/api/upload/presigned-url`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        Authorization: `Bearer ${accessToken}`,
      },
      body: JSON.stringify(payload),
      signal: options?.signal,
    });
  } catch (error) {
    if (
      error instanceof DOMException &&
      error.name === "AbortError"
    ) {
      throw new UploadCancelledError();
    }
    throw new Error(
      "Could not reach the Andaaz Se backend to prepare the upload. Make sure the backend server is running."
    );
  }

  if (!response.ok) {
    let parsedBody: unknown = null;
    try {
      parsedBody = await response.json();
    } catch {
      parsedBody = null;
    }

    const fallback = `Unable to prepare video upload (HTTP ${response.status}).`;
    throw buildFastApiHttpError(response.status, parsedBody, fallback);
  }

  const data = (await response.json()) as PresignedUrlResponsePayload;
  if (!data.upload_url || !data.object_key) {
    throw new Error("Received an incomplete upload response from the backend.");
  }

  return data;
}

export function parseS3PutErrorMessage(status: number, responseText: string): Error {
  const lowerBody = responseText.toLowerCase();
  if (
    status === 403 &&
    (lowerBody.includes("request has expired") ||
      lowerBody.includes("expiredtoken") ||
      lowerBody.includes("expired"))
  ) {
    return new PresignedUrlExpiredError();
  }

  if (status === 403) {
    return new Error(
      "Amazon S3 rejected the upload request. Please verify bucket permissions and Content-Type configuration, then retry."
    );
  }

  return new Error(`Direct upload to storage failed (HTTP ${status}). Please try again.`);
}

export function uploadFileWithPresignedPut(params: {
  file: File;
  uploadUrl: string;
  requiredHeaders: Record<string, string>;
  signal?: AbortSignal;
  onProgress?: (progress: UploadProgressInfo) => void;
  createXhr?: () => XMLHttpRequest;
}): Promise<void> {
  const { file, uploadUrl, requiredHeaders, signal, onProgress, createXhr } = params;

  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new UploadCancelledError());
      return;
    }

    const xhr = createXhr ? createXhr() : new XMLHttpRequest();
    let settled = false;

    const cleanup = () => {
      signal?.removeEventListener("abort", handleAbortSignal);
    };

    const handleAbortSignal = () => {
      if (settled) return;
      xhr.abort();
    };

    signal?.addEventListener("abort", handleAbortSignal, { once: true });

    if (xhr.upload) {
      xhr.upload.onprogress = (event: ProgressEvent<EventTarget>) => {
        if (settled) return;
        const total = event.lengthComputable && event.total > 0 ? event.total : file.size;
        if (total <= 0) return;

        const percent = Math.min(100, Math.max(0, Math.round((event.loaded / total) * 100)));
        onProgress?.({
          loadedBytes: event.loaded,
          totalBytes: total,
          percent,
        });
      };
    }

    xhr.onload = () => {
      if (settled) return;
      settled = true;
      cleanup();

      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.({
          loadedBytes: file.size,
          totalBytes: file.size,
          percent: 100,
        });
        resolve();
        return;
      }

      reject(parseS3PutErrorMessage(xhr.status, xhr.responseText ?? ""));
    };

    xhr.onerror = () => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(
        new Error(
          "Upload interrupted by a network error or blocked S3 CORS policy. Check your connection and S3 CORS settings, then retry."
        )
      );
    };

    xhr.onabort = () => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new UploadCancelledError());
    };

    xhr.open("PUT", uploadUrl, true);

    for (const [headerName, headerValue] of Object.entries(requiredHeaders)) {
      const normalizedHeader = headerName.toLowerCase();
      if (normalizedHeader === "x-amz-acl" || normalizedHeader === "authorization") {
        continue;
      }
      xhr.setRequestHeader(headerName, headerValue);
    }

    xhr.send(file);
  });
}

export interface DirectS3UploadResult {
  objectKey: string;
  expiresIn: number;
}

export async function uploadVideoDirectToS3(params: {
  file: File;
  filename: string;
  contentType: string;
  signal?: AbortSignal;
  onPhaseChange?: (phase: "preparing" | "uploading") => void;
  onProgress?: (progress: UploadProgressInfo) => void;
  fetchFn?: typeof fetch;
  createXhr?: () => XMLHttpRequest;
  getToken?: CognitoTokenProvider;
}): Promise<DirectS3UploadResult> {
  const {
    file,
    filename,
    contentType,
    signal,
    onPhaseChange,
    onProgress,
    fetchFn,
    createXhr,
    getToken,
  } = params;

  onPhaseChange?.("preparing");
  const presigned = await requestPresignedUploadUrl(
    {
      filename,
      content_type: contentType,
      file_size: file.size,
    },
    { signal, fetchFn, getToken }
  );

  onPhaseChange?.("uploading");
  onProgress?.({
    loadedBytes: 0,
    totalBytes: file.size,
    percent: 0,
  });

  await uploadFileWithPresignedPut({
    file,
    uploadUrl: presigned.upload_url,
    requiredHeaders: presigned.required_headers,
    signal,
    onProgress,
    createXhr,
  });

  return {
    objectKey: presigned.object_key,
    expiresIn: presigned.expires_in,
  };
}
