import { extractFastApiErrorMessage, getApiBaseUrl } from "./api.ts";

export type JobStatus =
  | "uploaded"
  | "queued"
  | "processing"
  | "completed"
  | "failed";

export interface ProcessingJob {
  job_id: string;
  filename: string;
  s3_object_key: string;
  status: JobStatus;
  current_stage: string;
  created_at: string;
  updated_at: string;
}

export interface CreateJobPayload {
  filename: string;
  s3_object_key: string;
}

export async function createProcessingJob(
  payload: CreateJobPayload,
  options?: {
    signal?: AbortSignal;
    fetchFn?: typeof fetch;
  }
): Promise<ProcessingJob> {
  const fetchImpl = options?.fetchFn ?? fetch;

  let response: Response;
  try {
    response = await fetchImpl(`${getApiBaseUrl()}/api/jobs`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(payload),
      signal: options?.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new Error(
      "Could not reach the Andaaz Se backend to register the processing job."
    );
  }

  if (!response.ok) {
    let parsedBody: unknown = null;
    try {
      parsedBody = await response.json();
    } catch {
      parsedBody = null;
    }

    throw new Error(
      extractFastApiErrorMessage(
        parsedBody,
        `Unable to register processing job (HTTP ${response.status}).`
      )
    );
  }

  const job = (await response.json()) as ProcessingJob;
  if (!job.job_id || !job.status) {
    throw new Error("Received an incomplete job record from the backend.");
  }
  return job;
}

export async function fetchProcessingJob(
  jobId: string,
  options?: {
    signal?: AbortSignal;
    fetchFn?: typeof fetch;
  }
): Promise<ProcessingJob> {
  const fetchImpl = options?.fetchFn ?? fetch;

  let response: Response;
  try {
    response = await fetchImpl(
      `${getApiBaseUrl()}/api/jobs/${encodeURIComponent(jobId)}`,
      {
        method: "GET",
        headers: {
          Accept: "application/json",
        },
        signal: options?.signal,
      }
    );
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new Error(
      "Could not reach the Andaaz Se backend to refresh job status."
    );
  }

  if (!response.ok) {
    let parsedBody: unknown = null;
    try {
      parsedBody = await response.json();
    } catch {
      parsedBody = null;
    }

    throw new Error(
      extractFastApiErrorMessage(
        parsedBody,
        `Unable to retrieve job status (HTTP ${response.status}).`
      )
    );
  }

  return (await response.json()) as ProcessingJob;
}
