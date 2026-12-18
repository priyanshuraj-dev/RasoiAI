import { AuthenticationRequiredError } from "./authToken.ts";

export interface HealthResponse {
  status: string;
  message: string;
}

const DEFAULT_API_URL = "http://localhost:8000";

export function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL?.trim();
  if (!configured) {
    return DEFAULT_API_URL;
  }
  return configured.replace(/\/+$/, "");
}

export function extractFastApiErrorMessage(body: unknown, fallback: string): string {
  if (!body || typeof body !== "object") {
    return fallback;
  }

  const record = body as { detail?: unknown };
  if (typeof record.detail === "string" && record.detail.trim()) {
    return record.detail;
  }

  if (Array.isArray(record.detail) && record.detail.length > 0) {
    const first = record.detail[0] as { msg?: unknown } | undefined;
    if (first && typeof first.msg === "string" && first.msg.trim()) {
      return first.msg;
    }
  }

  return fallback;
}

export function buildFastApiHttpError(
  status: number,
  body: unknown,
  fallback: string
): Error {
  if (status === 401) {
    return new AuthenticationRequiredError(
      "Your session expired or is unauthorized. Please sign in again."
    );
  }
  return new Error(extractFastApiErrorMessage(body, fallback));
}

export async function fetchBackendHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const response = await fetch(`${getApiBaseUrl()}/api/health`, {
    method: "GET",
    headers: {
      Accept: "application/json",
    },
    signal,
  });

  if (!response.ok) {
    throw new Error(`Health check failed with status ${response.status}`);
  }

  return (await response.json()) as HealthResponse;
}
