import {
  buildFastApiHttpError,
  getApiBaseUrl,
} from "./api.ts";
import {
  resolveAccessToken,
  type CognitoTokenProvider,
} from "./authToken.ts";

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
  recipe_s3_key?: string | null;
  artifacts?: Record<string, string> | null;
  recipe?: Record<string, unknown> | null;
  error_message?: string | null;
  completed_at?: string | null;
  failed_at?: string | null;
}

export interface ProcessJobRequest {
  recipe_title?: string | null;
}

export type ConfidenceLevel = "high" | "medium" | "low";
export type QuantityStatus = "exact" | "approximate" | "uncertain" | "missing";
export type TimestampPrecision =
  | "segment_level"
  | "frame_point"
  | "mixed"
  | "word_level";
export type VerificationStatus =
  | "unverified"
  | "partially_verified"
  | "verified";
export type CookingStage =
  | "prep"
  | "tempering"
  | "cooking"
  | "grinding"
  | "finishing"
  | "serving";
export type EvidenceStatus =
  | "corroborated"
  | "multi_source_not_temporally_aligned"
  | "audio_only"
  | "visual_only"
  | "conflicting"
  | "uncertain";

export interface RecipeEvidenceRef {
  evidence_id: string;
  evidence_type: "audio_segment" | "visual_frame" | "text_overlay";
  source_id: string;
  timestamp_start: number | null;
  timestamp_end: number | null;
  raw_evidence: string;
  confidence: ConfidenceLevel;
}

export interface StructuredIngredientForm {
  form: string | null;
  role: string | null;
  stage_context?: string | null;
  quantity: number | string | null;
  unit: string | null;
  quantity_note?: string | null;
  quantity_status: QuantityStatus;
  quantity_provenance: string;
  evidence_refs: RecipeEvidenceRef[];
}

export interface StructuredIngredient {
  ingredient_id: string;
  name: string;
  original_names: string[];
  forms: StructuredIngredientForm[];
  quantity: number | string | null;
  unit: string | null;
  quantity_note?: string | null;
  quantity_status: QuantityStatus;
  quantity_provenance: string;
  evidence_status: EvidenceStatus;
  confidence: ConfidenceLevel;
  needs_verification: boolean;
  uncertainty_note: string | null;
  evidence_refs: RecipeEvidenceRef[];
}

export interface IntermediateMixture {
  mixture_id: string;
  name: string;
  constituent_ingredients: string[];
  preparation_stage: string;
  needs_verification: boolean;
  evidence_refs: RecipeEvidenceRef[];
}

export interface NumberedInstruction {
  step_number: number;
  instruction: string;
  stage: CookingStage;
  timestamp_start: number | null;
  timestamp_end: number | null;
  timestamp_precision: TimestampPrecision;
  timestamp_note: string;
  ingredients_used: string[];
  intermediate_mixtures_used: string[];
  consolidated_event_ids: string[];
  evidence_status: EvidenceStatus;
  confidence: ConfidenceLevel;
  needs_verification: boolean;
  evidence_refs: RecipeEvidenceRef[];
}

export interface RecipeVisualCheckpoint {
  checkpoint_id: string;
  step_number: number | null;
  description: string;
  timestamp: number | null;
  timestamp_note: string;
  needs_visual_verification: boolean;
  evidence_refs: RecipeEvidenceRef[];
}

export interface SubstitutionNote {
  substitution_id: string;
  primary_ingredient: string;
  alternative: string;
  condition_or_note: string;
  evidence_refs: RecipeEvidenceRef[];
}

export interface UncertaintyNote {
  category:
    | "missing_quantity"
    | "uncertain_quantity"
    | "ambiguous_identity"
    | "incomplete_audio_coverage"
    | "visual_only_addition"
    | "conflicting_evidence"
    | "other";
  subject: string;
  detail: string;
  source_ids: string[];
}

export interface StructuredRecipe {
  job_id: string;
  recipe_title: string;
  description: string;
  preparation_time: string | null;
  cooking_time: string | null;
  servings: string | null;
  ingredients: StructuredIngredient[];
  intermediate_mixtures: IntermediateMixture[];
  numbered_instructions: NumberedInstruction[];
  visual_checkpoints: RecipeVisualCheckpoint[];
  substitutions: SubstitutionNote[];
  missing_information: string[];
  uncertainty_notes: UncertaintyNote[];
  verification_status: VerificationStatus;
  source_coverage_note: string;
  model_used: string;
}

export async function startJobProcessing(
  jobId: string,
  payload?: ProcessJobRequest,
  options?: {
    signal?: AbortSignal;
    fetchFn?: typeof fetch;
    getToken?: CognitoTokenProvider;
  }
): Promise<ProcessingJob> {
  const fetchImpl = options?.fetchFn ?? fetch;
  const accessToken = await resolveAccessToken(options?.getToken);
  const cleanedTitle = payload?.recipe_title?.trim() ?? "";
  const requestBody: ProcessJobRequest = cleanedTitle
    ? { recipe_title: cleanedTitle }
    : {};

  const response = await fetchImpl(
    `${getApiBaseUrl()}/api/jobs/${encodeURIComponent(jobId)}/process`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        Authorization: `Bearer ${accessToken}`,
      },
      body: JSON.stringify(requestBody),
      signal: options?.signal,
    }
  );

  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }

  if (!response.ok) {
    throw buildFastApiHttpError(
      response.status,
      body,
      "Unable to start recipe extraction right now. Please try again."
    );
  }

  return body as ProcessingJob;
}

export async function fetchJobRecipe(
  jobId: string,
  options?: {
    signal?: AbortSignal;
    fetchFn?: typeof fetch;
    getToken?: CognitoTokenProvider;
  }
): Promise<StructuredRecipe> {
  const fetchImpl = options?.fetchFn ?? fetch;
  const accessToken = await resolveAccessToken(options?.getToken);
  const response = await fetchImpl(
    `${getApiBaseUrl()}/api/jobs/${encodeURIComponent(jobId)}/recipe`,
    {
      method: "GET",
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${accessToken}`,
      },
      signal: options?.signal,
    }
  );

  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }

  if (!response.ok) {
    throw buildFastApiHttpError(
      response.status,
      body,
      "Unable to load the extracted recipe right now."
    );
  }

  return body as StructuredRecipe;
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
    getToken?: CognitoTokenProvider;
  }
): Promise<ProcessingJob> {
  const fetchImpl = options?.fetchFn ?? fetch;
  const accessToken = await resolveAccessToken(options?.getToken);

  let response: Response;
  try {
    response = await fetchImpl(`${getApiBaseUrl()}/api/jobs`, {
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

    throw buildFastApiHttpError(
      response.status,
      parsedBody,
      `Unable to register processing job (HTTP ${response.status}).`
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
    getToken?: CognitoTokenProvider;
  }
): Promise<ProcessingJob> {
  const fetchImpl = options?.fetchFn ?? fetch;
  const accessToken = await resolveAccessToken(options?.getToken);

  let response: Response;
  try {
    response = await fetchImpl(
      `${getApiBaseUrl()}/api/jobs/${encodeURIComponent(jobId)}`,
      {
        method: "GET",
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

    throw buildFastApiHttpError(
      response.status,
      parsedBody,
      `Unable to retrieve job status (HTTP ${response.status}).`
    );
  }

  return (await response.json()) as ProcessingJob;
}
