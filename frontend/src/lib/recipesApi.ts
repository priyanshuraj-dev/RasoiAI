import { buildFastApiHttpError, getApiBaseUrl } from "./api.ts";
import { resolveAccessToken, type CognitoTokenProvider } from "./authToken.ts";

export interface RecipeHistoryItem {
  job_id: string;
  recipe_title: string;
  filename: string;
  verification_status: string | null;
  ingredient_count: number | null;
  intermediate_mixture_count: number | null;
  step_count: number | null;
  recipe_s3_key: string;
  created_at: string;
  completed_at: string | null;
  updated_at: string;
}

export interface RecipeHistoryResponse {
  items: RecipeHistoryItem[];
  next_cursor: string | null;
  total_returned: number;
  evaluated_count: number;
}

export interface RecipeDeleteResponse {
  job_id: string;
  status: string;
  deleted_at: string;
  s3_cleanup_status: string;
  deleted_s3_objects: number;
}

export async function fetchMyRecipes(options?: {
  limit?: number;
  cursor?: string | null;
  signal?: AbortSignal;
  fetchFn?: typeof fetch;
  getToken?: CognitoTokenProvider;
}): Promise<RecipeHistoryResponse> {
  const fetchImpl = options?.fetchFn ?? fetch;
  const accessToken = await resolveAccessToken(options?.getToken);

  const params = new URLSearchParams();
  if (typeof options?.limit === "number" && Number.isFinite(options.limit)) {
    params.set("limit", String(Math.max(1, Math.min(50, Math.round(options.limit)))));
  }
  if (options?.cursor && options.cursor.trim()) {
    params.set("cursor", options.cursor.trim());
  }
  const queryString = params.toString();
  const url = `${getApiBaseUrl()}/api/recipes${queryString ? `?${queryString}` : ""}`;

  let response: Response;
  try {
    response = await fetchImpl(url, {
      method: "GET",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${accessToken}`,
      },
      signal: options?.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new Error(
      "Could not reach the Andaaz Se backend to load your saved recipes."
    );
  }

  let parsedBody: unknown = null;
  try {
    parsedBody = await response.json();
  } catch {
    parsedBody = null;
  }

  if (!response.ok) {
    throw buildFastApiHttpError(
      response.status,
      parsedBody,
      `Unable to load your saved recipes (HTTP ${response.status}).`
    );
  }

  return parsedBody as RecipeHistoryResponse;
}

export async function deleteMyRecipe(
  jobId: string,
  options?: {
    signal?: AbortSignal;
    fetchFn?: typeof fetch;
    getToken?: CognitoTokenProvider;
  }
): Promise<RecipeDeleteResponse> {
  const fetchImpl = options?.fetchFn ?? fetch;
  const accessToken = await resolveAccessToken(options?.getToken);

  let response: Response;
  try {
    response = await fetchImpl(
      `${getApiBaseUrl()}/api/recipes/${encodeURIComponent(jobId)}`,
      {
        method: "DELETE",
        headers: {
          Accept: "application/json",
          Authorization: `Bearer ${accessToken}`,
        },
        signal: options?.signal,
      }
    );
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new Error(
      "Could not reach the Andaaz Se backend to delete this recipe."
    );
  }

  let parsedBody: unknown = null;
  try {
    parsedBody = await response.json();
  } catch {
    parsedBody = null;
  }

  if (!response.ok) {
    throw buildFastApiHttpError(
      response.status,
      parsedBody,
      `Unable to delete recipe right now (HTTP ${response.status}).`
    );
  }

  return parsedBody as RecipeDeleteResponse;
}
