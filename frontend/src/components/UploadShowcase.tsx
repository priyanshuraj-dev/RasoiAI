"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { AuthenticationRequiredError } from "@/lib/authToken";
import {
  createProcessingJob,
  fetchJobRecipe,
  fetchProcessingJob,
  startJobProcessing,
  type JobStatus,
  type ProcessingJob,
  type StructuredRecipe,
} from "@/lib/jobsApi";
import {
  UploadCancelledError,
  uploadVideoDirectToS3,
  type UploadPhase,
  type UploadProgressInfo,
} from "@/lib/s3Upload";
import {
  formatFileSize,
  getMaxVideoSizeBytes,
  getMaxVideoSizeMb,
  probePlayableVideo,
  validateVideoFile,
  VIDEO_INPUT_ACCEPT,
  type SelectedVideoPreview,
} from "@/lib/videoValidation";
import { useAuth } from "./auth/AuthProvider";
import { AlertCircleIcon, CheckCircleIcon, RefreshIcon } from "./Icons";
import StructuredRecipeDisplay from "./recipe/StructuredRecipeDisplay";
import { VideoDropzone } from "./upload/VideoDropzone";
import { VideoPreviewCard } from "./upload/VideoPreviewCard";

const LANGUAGE_OPTIONS = ["Hinglish", "Hindi", "English"] as const;
type LanguageOption = (typeof LANGUAGE_OPTIONS)[number];
type JobRegistrationState = "idle" | "registering" | "registered" | "error";

const INITIAL_PROGRESS: UploadProgressInfo = {
  loadedBytes: 0,
  totalBytes: 0,
  percent: 0,
};

const JOB_STATUS_BADGE_CLASS: Record<JobStatus, string> = {
  uploaded: "bg-curry/15 text-curry border-curry/25",
  queued: "bg-turmeric/15 text-turmeric border-turmeric/25",
  processing: "bg-carrot/15 text-carrot border-carrot/25",
  completed: "bg-curry/20 text-curry border-curry/30",
  failed: "bg-terracotta/15 text-terracotta border-terracotta/30",
};

const PIPELINE_STAGES = [
  { key: "upload", label: "Uploaded" },
  { key: "preprocessing", label: "Audio Prep" },
  { key: "transcription", label: "Speech Transcription" },
  { key: "transcript_correction", label: "Transcript Cleanup" },
  { key: "frame_extraction", label: "Frame Sampling" },
  { key: "visual_analysis", label: "Visual Analysis" },
  { key: "audio_recipe_draft", label: "Audio Draft" },
  { key: "evidence_fusion", label: "Evidence Fusion" },
  { key: "recipe_generation", label: "Recipe Synthesis" },
  { key: "artifact_upload", label: "Saving Artifacts" },
  { key: "completed", label: "Completed" },
] as const;

const POLL_INTERVAL_MS = 3000;

function formatStageLabel(stageKey: string): string {
  const matched = PIPELINE_STAGES.find((stage) => stage.key === stageKey);
  if (matched) return matched.label;
  return stageKey.replace(/_/g, " ");
}

export function UploadShowcase() {
  const {
    status: authStatus,
    user: authUser,
    isConfigured: isAuthConfigured,
    authError,
    login,
    signup,
    markSessionExpired,
  } = useAuth();
  const isAuthenticated = authStatus === "authenticated";

  const inputRef = useRef<HTMLInputElement | null>(null);
  const activeUrlRef = useRef<string | null>(null);
  const probeControllerRef = useRef<AbortController | null>(null);
  const uploadControllerRef = useRef<AbortController | null>(null);
  const jobControllerRef = useRef<AbortController | null>(null);
  const uploadInProgressRef = useRef(false);
  const jobRegistrationInProgressRef = useRef(false);

  const [selectedLanguage, setSelectedLanguage] = useState<LanguageOption>("Hinglish");
  const [selectedVideo, setSelectedVideo] = useState<SelectedVideoPreview | null>(null);
  const [isValidating, setIsValidating] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);

  const [uploadPhase, setUploadPhase] = useState<UploadPhase>("idle");
  const [uploadProgress, setUploadProgress] = useState<UploadProgressInfo>(INITIAL_PROGRESS);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadedObjectKey, setUploadedObjectKey] = useState<string | null>(null);

  const [jobState, setJobState] = useState<JobRegistrationState>("idle");
  const [createdJob, setCreatedJob] = useState<ProcessingJob | null>(null);
  const [jobError, setJobError] = useState<string | null>(null);
  const [isRefreshingJob, setIsRefreshingJob] = useState(false);

  const [dishTitle, setDishTitle] = useState("");
  const [isStartingPipeline, setIsStartingPipeline] = useState(false);
  const [pipelineActionError, setPipelineActionError] = useState<string | null>(null);
  const [recipe, setRecipe] = useState<StructuredRecipe | null>(null);
  const [isLoadingRecipe, setIsLoadingRecipe] = useState(false);
  const [recipeError, setRecipeError] = useState<string | null>(null);

  const maxSizeMb = getMaxVideoSizeMb();
  const maxSizeBytes = getMaxVideoSizeBytes();
  const isUploading = uploadPhase === "preparing" || uploadPhase === "uploading";
  const isJobRunning =
    isStartingPipeline ||
    createdJob?.status === "queued" ||
    createdJob?.status === "processing";
  const isBusy =
    isValidating || isUploading || jobState === "registering" || isJobRunning;

  const revokeActiveUrl = useCallback(() => {
    if (activeUrlRef.current) {
      URL.revokeObjectURL(activeUrlRef.current);
      activeUrlRef.current = null;
    }
  }, []);

  const resetUploadAndJobState = useCallback(() => {
    setUploadPhase("idle");
    setUploadProgress(INITIAL_PROGRESS);
    setUploadError(null);
    setUploadedObjectKey(null);
    setJobState("idle");
    setCreatedJob(null);
    setJobError(null);
    setIsRefreshingJob(false);
    setIsStartingPipeline(false);
    setPipelineActionError(null);
    setRecipe(null);
    setIsLoadingRecipe(false);
    setRecipeError(null);
  }, []);

  const loadCompletedRecipe = useCallback(
    async (jobId: string, signal?: AbortSignal) => {
      setIsLoadingRecipe(true);
      setRecipeError(null);
      try {
        const fetched = await fetchJobRecipe(jobId, { signal });
        if (signal?.aborted) return;
        setRecipe(fetched);
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") {
          return;
        }
        if (error instanceof AuthenticationRequiredError) {
          markSessionExpired(error.message);
          return;
        }
        const message =
          error instanceof Error && error.message
            ? error.message
            : "Unable to load the extracted recipe right now.";
        setRecipeError(message);
      } finally {
        if (!signal?.aborted) {
          setIsLoadingRecipe(false);
        }
      }
    },
    [markSessionExpired]
  );

  const activeJobId = createdJob?.job_id ?? null;
  const activeJobStatus = createdJob?.status ?? null;
  const activeRecipeKey = createdJob?.recipe_s3_key ?? null;
  const loadedRecipeJobId = recipe?.job_id ?? null;

  // Poll job status while processing or queued
  useEffect(() => {
    if (
      !activeJobId ||
      (activeJobStatus !== "queued" && activeJobStatus !== "processing")
    ) {
      return;
    }

    let cancelled = false;
    let timeoutId: number | null = null;
    const activeController = new AbortController();

    const schedulePoll = () => {
      if (cancelled) return;
      timeoutId = window.setTimeout(async () => {
        if (cancelled) return;
        try {
          const latest = await fetchProcessingJob(activeJobId, {
            signal: activeController.signal,
          });
          if (cancelled) return;
          setCreatedJob(latest);
          setJobError(null);
          if (latest.status === "queued" || latest.status === "processing") {
            schedulePoll();
          }
        } catch (error) {
          if (
            cancelled ||
            (error instanceof DOMException && error.name === "AbortError")
          ) {
            return;
          }
          if (error instanceof AuthenticationRequiredError) {
            markSessionExpired(error.message);
            return;
          }
          const message =
            error instanceof Error && error.message
              ? error.message
              : "Unable to refresh job status.";
          setJobError(message);
          schedulePoll();
        }
      }, POLL_INTERVAL_MS);
    };

    schedulePoll();

    return () => {
      cancelled = true;
      if (timeoutId !== null) {
        window.clearTimeout(timeoutId);
      }
      activeController.abort();
    };
  }, [activeJobId, activeJobStatus, markSessionExpired]);

  // Fetch final structured recipe automatically when the job finishes
  useEffect(() => {
    if (!activeJobId || activeJobStatus !== "completed") {
      return;
    }
    if (loadedRecipeJobId === activeJobId) {
      return;
    }

    const controller = new AbortController();
    void loadCompletedRecipe(activeJobId, controller.signal);

    return () => {
      controller.abort();
    };
  }, [
    activeJobId,
    activeJobStatus,
    activeRecipeKey,
    loadedRecipeJobId,
    loadCompletedRecipe,
  ]);

  useEffect(() => {
    return () => {
      probeControllerRef.current?.abort();
      uploadControllerRef.current?.abort();
      jobControllerRef.current?.abort();
      revokeActiveUrl();
    };
  }, [revokeActiveUrl]);

  const openFilePicker = () => {
    if (!isAuthenticated || isBusy) return;
    inputRef.current?.click();
  };

  const resetFileInput = () => {
    if (inputRef.current) {
      inputRef.current.value = "";
    }
  };

  const handleRemoveVideo = () => {
    if (isBusy) return;
    probeControllerRef.current?.abort();
    probeControllerRef.current = null;
    jobControllerRef.current?.abort();
    jobControllerRef.current = null;
    revokeActiveUrl();
    setSelectedVideo(null);
    setValidationError(null);
    setIsValidating(false);
    resetUploadAndJobState();
    resetFileInput();
  };

  const handleFileSelection = async (file: File | undefined) => {
    resetFileInput();
    if (!isAuthenticated || !file || isBusy) return;

    probeControllerRef.current?.abort();
    probeControllerRef.current = null;
    jobControllerRef.current?.abort();
    jobControllerRef.current = null;
    setValidationError(null);
    resetUploadAndJobState();

    const syncValidation = validateVideoFile(file, maxSizeBytes);
    if (!syncValidation.valid) {
      revokeActiveUrl();
      setSelectedVideo(null);
      setIsValidating(false);
      setValidationError(syncValidation.error);
      return;
    }

    revokeActiveUrl();
    setSelectedVideo(null);
    setIsValidating(true);

    const objectUrl = URL.createObjectURL(file);
    activeUrlRef.current = objectUrl;

    const controller = new AbortController();
    probeControllerRef.current = controller;

    try {
      const metadata = await probePlayableVideo(objectUrl, controller.signal);

      if (controller.signal.aborted) {
        URL.revokeObjectURL(objectUrl);
        return;
      }

      setSelectedVideo({
        file,
        objectUrl,
        name: file.name,
        sizeBytes: file.size,
        formatLabel: syncValidation.formatLabel,
        mimeType: syncValidation.mimeType,
        durationSeconds: metadata.durationSeconds,
        width: metadata.width,
        height: metadata.height,
      });
    } catch (error) {
      if (controller.signal.aborted) {
        if (activeUrlRef.current === objectUrl) {
          revokeActiveUrl();
        } else {
          URL.revokeObjectURL(objectUrl);
        }
        return;
      }

      if (activeUrlRef.current === objectUrl) {
        revokeActiveUrl();
      } else {
        URL.revokeObjectURL(objectUrl);
      }

      const message =
        error instanceof Error && error.message
          ? error.message
          : "Unable to preview this video file. Please try another clip.";
      setSelectedVideo(null);
      setValidationError(message);
    } finally {
      if (probeControllerRef.current === controller) {
        probeControllerRef.current = null;
        setIsValidating(false);
      }
    }
  };

  const registerUploadedJob = async (filename: string, objectKey: string) => {
    if (jobRegistrationInProgressRef.current) return;

    jobRegistrationInProgressRef.current = true;
    setJobError(null);
    setJobState("registering");

    const controller = new AbortController();
    jobControllerRef.current = controller;

    try {
      const job = await createProcessingJob(
        { filename, s3_object_key: objectKey },
        { signal: controller.signal }
      );
      setCreatedJob(job);
      setJobState("registered");
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") {
        setJobState("idle");
        return;
      }
      if (error instanceof AuthenticationRequiredError) {
        setJobState("error");
        markSessionExpired(error.message);
        return;
      }
      const message =
        error instanceof Error && error.message
          ? error.message
          : "Unable to register processing job. Please retry.";
      setJobError(message);
      setJobState("error");
    } finally {
      if (jobControllerRef.current === controller) {
        jobControllerRef.current = null;
      }
      jobRegistrationInProgressRef.current = false;
    }
  };

  const handleStartUpload = async () => {
    if (
      !isAuthenticated ||
      !selectedVideo ||
      uploadInProgressRef.current ||
      uploadPhase === "success"
    ) {
      return;
    }

    uploadInProgressRef.current = true;
    setUploadError(null);
    setUploadedObjectKey(null);
    setCreatedJob(null);
    setJobError(null);
    setJobState("idle");
    setUploadProgress({
      loadedBytes: 0,
      totalBytes: selectedVideo.sizeBytes,
      percent: 0,
    });

    const controller = new AbortController();
    uploadControllerRef.current = controller;

    let uploadedKey: string | null = null;
    try {
      const result = await uploadVideoDirectToS3({
        file: selectedVideo.file,
        filename: selectedVideo.name,
        contentType: selectedVideo.mimeType,
        signal: controller.signal,
        onPhaseChange: (phase) => setUploadPhase(phase),
        onProgress: (progress) => setUploadProgress(progress),
      });

      uploadedKey = result.objectKey;
      setUploadedObjectKey(result.objectKey);
      setUploadPhase("success");
    } catch (error) {
      if (error instanceof UploadCancelledError) {
        setUploadPhase("cancelled");
        setUploadProgress(INITIAL_PROGRESS);
      } else if (error instanceof AuthenticationRequiredError) {
        setUploadError(error.message);
        setUploadPhase("error");
        markSessionExpired(error.message);
      } else {
        const message =
          error instanceof Error && error.message
            ? error.message
            : "Video upload failed. Please try again.";
        setUploadError(message);
        setUploadPhase("error");
      }
    } finally {
      if (uploadControllerRef.current === controller) {
        uploadControllerRef.current = null;
      }
      uploadInProgressRef.current = false;
    }

    if (uploadedKey) {
      await registerUploadedJob(selectedVideo.name, uploadedKey);
    }
  };

  const handleRetryJobRegistration = async () => {
    if (!selectedVideo || !uploadedObjectKey || jobRegistrationInProgressRef.current) {
      return;
    }
    await registerUploadedJob(selectedVideo.name, uploadedObjectKey);
  };

  const handleRefreshJobStatus = async () => {
    if (!createdJob || isRefreshingJob) return;

    setIsRefreshingJob(true);
    setJobError(null);
    try {
      const latest = await fetchProcessingJob(createdJob.job_id);
      setCreatedJob(latest);
    } catch (error) {
      if (error instanceof AuthenticationRequiredError) {
        markSessionExpired(error.message);
        return;
      }
      const message =
        error instanceof Error && error.message
          ? error.message
          : "Unable to refresh job status.";
      setJobError(message);
    } finally {
      setIsRefreshingJob(false);
    }
  };

  const handleStartPipeline = async () => {
    if (!createdJob || isStartingPipeline) return;
    if (createdJob.status !== "uploaded" && createdJob.status !== "queued") {
      return;
    }

    setIsStartingPipeline(true);
    setPipelineActionError(null);
    setRecipeError(null);
    setRecipe(null);

    try {
      const updated = await startJobProcessing(createdJob.job_id, {
        recipe_title: dishTitle.trim() || null,
      });
      setCreatedJob(updated);
      setJobState("registered");
    } catch (error) {
      if (error instanceof AuthenticationRequiredError) {
        markSessionExpired(error.message);
        return;
      }
      const message =
        error instanceof Error && error.message
          ? error.message
          : "Unable to start recipe extraction. Please try again.";
      setPipelineActionError(message);
    } finally {
      setIsStartingPipeline(false);
    }
  };

  const handleRetryProcessing = async () => {
    if (
      !selectedVideo ||
      !uploadedObjectKey ||
      isStartingPipeline ||
      jobRegistrationInProgressRef.current
    ) {
      return;
    }

    setIsStartingPipeline(true);
    setPipelineActionError(null);
    setJobError(null);
    setRecipeError(null);
    setRecipe(null);
    setJobState("registering");
    jobRegistrationInProgressRef.current = true;

    try {
      // Failed jobs are terminal in DynamoDB; create a fresh job pointing to the preserved S3 upload.
      const freshJob = await createProcessingJob({
        filename: selectedVideo.name,
        s3_object_key: uploadedObjectKey,
      });
      setCreatedJob(freshJob);
      setJobState("registered");

      const startedJob = await startJobProcessing(freshJob.job_id, {
        recipe_title: dishTitle.trim() || null,
      });
      setCreatedJob(startedJob);
    } catch (error) {
      if (error instanceof AuthenticationRequiredError) {
        setJobState("error");
        markSessionExpired(error.message);
        return;
      }
      const message =
        error instanceof Error && error.message
          ? error.message
          : "Unable to retry recipe extraction right now.";
      setPipelineActionError(message);
      setJobState((prev) => (prev === "registering" ? "error" : prev));
    } finally {
      jobRegistrationInProgressRef.current = false;
      setIsStartingPipeline(false);
    }
  };

  const handleCancelUpload = () => {
    uploadControllerRef.current?.abort();
  };

  return (
    <section id="upload" className="mx-auto max-w-[1160px] px-6 pt-[84px] text-center">
      <div className="mb-1.5 text-[14px] font-semibold tracking-[0.08em] text-[#d6322e] uppercase">
        Recipe studio
      </div>
      <h2 className="font-[family-name:var(--font-display)] text-[clamp(30px,4.4vw,46px)] leading-[1.15] font-normal text-[#1f3a5f]">
        Drop in a home-cooking video
      </h2>
      <p className="mx-auto mt-3 max-w-[60ch] text-[18px] leading-[1.65] text-[#2d3f55]">
        Select the spoken language, preview your cooking clip, and upload it directly to storage.
      </p>

      <div className="mx-auto mt-[30px] max-w-[860px] rounded-[26px] border-[3px] border-[#1f3a5f] bg-[#f4f9fd] p-[26px] text-left">
        {authStatus === "loading" ? (
          <div
            role="status"
            aria-live="polite"
            className="rounded-[20px] border-[3px] border-dashed border-[#bcd7ee] bg-white px-5 py-12 text-center"
          >
            <div className="mx-auto mb-3 grid h-16 w-16 place-items-center rounded-[18px] bg-[#e6f1fa]">
              <span
                className="h-7 w-7 animate-spin rounded-full border-[3px] border-[#1f3a5f] border-t-[#d6322e]"
                aria-hidden="true"
              />
            </div>
            <h3 className="font-[family-name:var(--font-display)] text-[22px] font-normal text-[#1f3a5f]">
              Checking your kitchen session...
            </h3>
            <p className="mt-1 text-[16px] text-[#5a6f86]">
              Verifying Amazon Cognito authentication before enabling video uploads.
            </p>
          </div>
        ) : !isAuthenticated ? (
          <div>
            <div className="rounded-[20px] border-[3px] border-dashed border-[#bcd7ee] bg-white px-6 py-10 text-center">
              <div className="mx-auto mb-3 grid h-16 w-16 place-items-center rounded-[18px] bg-[#e6f1fa] text-[#d6322e]">
                <svg
                  width="30"
                  height="30"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <rect x="4" y="11" width="16" height="10" rx="2" />
                  <path d="M8 11V7a4 4 0 0 1 8 0v4" />
                </svg>
              </div>
              <h3 className="font-[family-name:var(--font-display)] text-[24px] font-normal text-[#1f3a5f]">
                Sign in to upload a cooking video
              </h3>
              <p className="mx-auto mt-1.5 max-w-[52ch] text-[16px] text-[#5a6f86]">
                Sign in or create an account with Amazon Cognito to preview clips, upload directly
                to storage, and extract structured recipes.
              </p>

              {authError && (
                <div
                  role="alert"
                  className="mx-auto mt-4 max-w-lg rounded-xl border-2 border-[#d6322e]/30 bg-[#fdeceb] px-4 py-2.5 text-[14px] text-[#d6322e]"
                >
                  {authError}
                </div>
              )}

              <div className="mt-5 flex flex-wrap justify-center gap-3">
                <button
                  type="button"
                  disabled={!isAuthConfigured}
                  onClick={() => {
                    void login();
                  }}
                  className="cursor-pointer rounded-full border-2 border-[#d6322e] bg-[#d6322e] px-6 py-2.5 text-[16px] font-semibold text-white transition-opacity hover:opacity-95 disabled:cursor-not-allowed disabled:opacity-45"
                >
                  Sign in with Cognito
                </button>
                <button
                  type="button"
                  disabled={!isAuthConfigured}
                  onClick={() => {
                    void signup();
                  }}
                  className="cursor-pointer rounded-full border-2 border-[#1f3a5f] bg-white px-6 py-2.5 text-[16px] font-semibold text-[#1f3a5f] transition-colors hover:bg-[#e6f1fa] disabled:cursor-not-allowed disabled:opacity-45"
                >
                  Create account
                </button>
              </div>
            </div>

            <div className="mt-[18px] flex flex-wrap items-center justify-between gap-4 border-t-2 border-[#bcd7ee] pt-4 text-[15px] text-[#2d3f55]">
              <span>
                <b className="text-[#1f3a5f]">Sign-in required:</b> Authenticate above to unlock
                direct S3 video upload and recipe extraction.
              </span>
              <button
                type="button"
                disabled
                className="cursor-not-allowed rounded-full border-2 border-[#1f3a5f] bg-[#1f3a5f] px-[22px] py-2.5 text-[16px] font-semibold text-white opacity-40"
              >
                Upload Video
              </button>
            </div>
          </div>
        ) : (
          <>
            {authUser?.email && (
              <div className="mb-3.5 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#bcd7ee] bg-white px-3.5 py-2 text-[14px] text-[#2d3f55]">
                <span>
                  Signed in as <b className="text-[#1f3a5f]">{authUser.email}</b>
                </span>
                <span className="font-[family-name:var(--font-mono)] text-[12px] text-[#5b8c5a]">
                  Session active
                </span>
              </div>
            )}

            <div className="mb-3.5 flex flex-wrap items-center justify-between gap-4">
          <label className="font-semibold text-[#1f3a5f]">Spoken language in video</label>
          <div
            role="group"
            aria-label="Spoken language in video"
            className="inline-flex overflow-hidden rounded-full border-2 border-[#1f3a5f] bg-white"
          >
            {LANGUAGE_OPTIONS.map((lang) => {
              const active = selectedLanguage === lang;
              return (
                <button
                  key={lang}
                  type="button"
                  disabled={isUploading || jobState === "registering" || isJobRunning}
                  aria-pressed={active}
                  onClick={() => setSelectedLanguage(lang)}
                  className={`cursor-pointer border-0 px-5 py-1.5 text-[15px] font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-60 ${
                    active ? "bg-[#1f3a5f] text-white" : "bg-transparent text-[#1f3a5f]"
                  }`}
                >
                  {lang}
                </button>
              );
            })}
          </div>
        </div>

        <div className="mb-3.5 flex flex-wrap items-center justify-between gap-4">
          <label htmlFor="dish-title-input" className="font-semibold text-[#1f3a5f]">
            Dish name <span className="font-normal text-[#5a6f86]">(optional)</span>
          </label>
          <input
            id="dish-title-input"
            type="text"
            maxLength={200}
            value={dishTitle}
            disabled={isJobRunning}
            onChange={(e) => setDishTitle(e.target.value)}
            placeholder="e.g., Gajar Ka Halwa, Aloo Gobi (leave blank to infer)"
            className="w-[min(100%,420px)] rounded-[12px] border-2 border-[#bcd7ee] bg-white px-3.5 py-[9px] text-[16px] text-[#2d3f55] placeholder:text-[#5a6f86]/70 disabled:cursor-not-allowed disabled:opacity-60"
          />
        </div>

        <input
          ref={inputRef}
          type="file"
          accept={VIDEO_INPUT_ACCEPT}
          aria-label="Select a cooking video file"
          className="hidden"
          onChange={(e) => {
            void handleFileSelection(e.target.files?.[0]);
          }}
        />

        {validationError && (
          <div
            role="alert"
            className="mb-5 flex items-start justify-between gap-3 rounded-2xl border border-terracotta/30 bg-carrot/10 px-4 py-3.5 text-left"
          >
            <div className="flex items-start gap-2.5">
              <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0 text-terracotta" />
              <div className="text-xs leading-relaxed text-tamarind sm:text-sm">
                <span className="font-semibold text-terracotta">Unable to load video: </span>
                <span>{validationError}</span>
              </div>
            </div>
            <button
              type="button"
              onClick={() => setValidationError(null)}
              aria-label="Dismiss error message"
              className="shrink-0 rounded-full px-2 py-0.5 text-xs font-medium text-terracotta transition-colors hover:bg-carrot/15"
            >
              Dismiss
            </button>
          </div>
        )}

        {selectedVideo ? (
          <VideoPreviewCard
            video={selectedVideo}
            languageLabel={selectedLanguage}
            isBusy={isBusy}
            onReplaceClick={openFilePicker}
            onRemoveClick={handleRemoveVideo}
            onFileDropped={(file) => {
              void handleFileSelection(file);
            }}
          />
        ) : (
          <VideoDropzone
            maxSizeMb={maxSizeMb}
            isValidating={isValidating}
            onSelectClick={openFilePicker}
            onFileDropped={(file) => {
              void handleFileSelection(file);
            }}
          />
        )}

        {isUploading && (
          <div
            role="status"
            aria-live="polite"
            className="mt-5 rounded-2xl border border-hearth-amber/40 bg-parchment/85 p-4 backdrop-blur-md"
          >
            <div className="flex items-center justify-between gap-3 text-xs sm:text-sm">
              <span className="font-medium text-tamarind">
                {uploadPhase === "preparing"
                  ? "Requesting secure upload link..."
                  : "Uploading video directly to Amazon S3..."}
              </span>
              <span className="font-[family-name:var(--font-mono)] font-semibold text-carrot">
                {uploadPhase === "preparing" ? "..." : `${uploadProgress.percent}%`}
              </span>
            </div>

            <div
              role="progressbar"
              aria-label="Video upload progress"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={uploadProgress.percent}
              className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-[#e6f1fa]"
            >
              <div
                className={`h-full rounded-full transition-all duration-200 ${
                  uploadPhase === "preparing"
                    ? "w-1/4 animate-pulse bg-[#f08a24]"
                    : "bg-[#d6322e]"
                }`}
                style={
                  uploadPhase === "uploading"
                    ? { width: `${uploadProgress.percent}%` }
                    : undefined
                }
              />
            </div>

            {uploadPhase === "uploading" && uploadProgress.totalBytes > 0 && (
              <p className="mt-2 text-xs text-cinnamon">
                {formatFileSize(uploadProgress.loadedBytes)} of{" "}
                {formatFileSize(uploadProgress.totalBytes)} uploaded
              </p>
            )}
          </div>
        )}

        {uploadPhase === "success" && jobState === "registering" && (
          <div
            role="status"
            aria-live="polite"
            className="mt-5 flex items-center gap-3 rounded-2xl border border-turmeric/35 bg-parchment p-4 text-xs sm:text-sm"
          >
            <span
              className="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-turmeric border-t-transparent"
              aria-hidden="true"
            />
            <span className="font-medium text-tamarind">
              Video uploaded to Amazon S3. Registering processing job in DynamoDB...
            </span>
          </div>
        )}

        {uploadPhase === "success" && uploadedObjectKey && jobState === "registered" && createdJob && (
          <div
            role="status"
            className="mt-5 rounded-2xl border border-curry/30 bg-curry/10 p-4 text-left"
          >
            <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
              <div className="flex items-start gap-2.5">
                <CheckCircleIcon className="mt-0.5 h-4 w-4 shrink-0 text-curry" />
                <div>
                  <p className="text-sm font-semibold text-curry">
                    Video uploaded &amp; processing job created
                  </p>
                  <p className="mt-0.5 text-xs text-cinnamon">
                    Saved in Amazon S3 and registered in DynamoDB.
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold capitalize ${JOB_STATUS_BADGE_CLASS[createdJob.status]}`}
                >
                  {createdJob.status}
                </span>
                <button
                  type="button"
                  disabled={isRefreshingJob}
                  onClick={() => {
                    void handleRefreshJobStatus();
                  }}
                  className="inline-flex items-center gap-1.5 rounded-full border border-linen bg-parchment px-3 py-1 text-xs font-medium text-tamarind transition-colors hover:border-turmeric/60 disabled:cursor-wait disabled:opacity-60"
                >
                  <RefreshIcon className={`h-3 w-3 ${isRefreshingJob ? "animate-spin" : ""}`} />
                  <span>{isRefreshingJob ? "Refreshing..." : "Refresh status"}</span>
                </button>
              </div>
            </div>

            <dl className="mt-3 grid gap-2 rounded-xl border border-curry/20 bg-parchment p-3 text-xs sm:grid-cols-2">
              <div>
                <dt className="text-cinnamon">Job ID</dt>
                <dd className="mt-0.5 break-all font-[family-name:var(--font-mono)] font-medium text-tamarind">
                  {createdJob.job_id}
                </dd>
              </div>
              <div>
                <dt className="text-cinnamon">Current stage</dt>
                <dd className="mt-0.5 font-medium text-tamarind">
                  {formatStageLabel(createdJob.current_stage)}
                </dd>
              </div>
              <div className="sm:col-span-2">
                <dt className="text-cinnamon">S3 object key</dt>
                <dd className="mt-0.5 break-all font-[family-name:var(--font-mono)] text-tamarind">
                  {createdJob.s3_object_key}
                </dd>
              </div>
              <div className="sm:col-span-2">
                <dt className="text-cinnamon">Last updated (UTC)</dt>
                <dd className="mt-0.5 font-[family-name:var(--font-mono)] text-tamarind">
                  {createdJob.updated_at}
                </dd>
              </div>
            </dl>

            {(createdJob.status === "queued" ||
              createdJob.status === "processing" ||
              createdJob.status === "completed") && (() => {
              const stageIdx = Math.max(
                0,
                PIPELINE_STAGES.findIndex((s) => s.key === createdJob.current_stage)
              );
              const progressPct =
                createdJob.status === "completed"
                  ? 100
                  : Math.round(((stageIdx + 1) / PIPELINE_STAGES.length) * 100);
              return (
                <div className="mt-4 rounded-xl border border-curry/20 bg-parchment p-3.5">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="font-semibold text-tamarind">
                      {createdJob.status === "completed"
                        ? "All processing stages completed"
                        : `Processing: ${formatStageLabel(createdJob.current_stage)}`}
                    </span>
                    <span className="font-[family-name:var(--font-mono)] font-semibold text-curry">
                      {progressPct}%
                    </span>
                  </div>
                  <div
                    role="progressbar"
                    aria-label="Pipeline stage progress"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={progressPct}
                    className="mt-2 h-2 w-full overflow-hidden rounded-full bg-[#e6f1fa]"
                  >
                    <div
                      className="h-full rounded-full bg-[#5b8c5a] transition-all duration-300"
                      style={{ width: `${progressPct}%` }}
                    />
                  </div>
                  <div className="mt-2.5 flex flex-wrap gap-1.5">
                    {PIPELINE_STAGES.map((stage, idx) => {
                      const isDone =
                        createdJob.status === "completed" || idx < stageIdx;
                      const isCurrent =
                        createdJob.status !== "completed" && idx === stageIdx;
                      return (
                        <span
                          key={stage.key}
                          className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                            isCurrent
                              ? "bg-carrot text-parchment"
                              : isDone
                                ? "bg-curry/15 text-curry"
                                : "bg-cream text-cinnamon/70"
                          }`}
                        >
                          {stage.label}
                        </span>
                      );
                    })}
                  </div>
                </div>
              );
            })()}

            {createdJob.status === "failed" && (
              <div
                role="alert"
                className="mt-4 rounded-xl border border-terracotta/30 bg-carrot/10 p-3.5 text-left"
              >
                <p className="text-xs font-semibold text-terracotta">
                  Processing failed at stage:{" "}
                  <span className="font-mono">{createdJob.current_stage}</span>
                </p>
                <p className="mt-1 text-xs leading-relaxed text-tamarind">
                  {createdJob.error_message ||
                    "An error occurred during recipe extraction. You can retry without re-uploading your video."}
                </p>
              </div>
            )}
          </div>
        )}

        {uploadPhase === "success" && uploadedObjectKey && jobState === "error" && (
          <div
            role="alert"
            className="mt-5 rounded-2xl border border-terracotta/30 bg-carrot/10 p-4 text-left"
          >
            <div className="flex items-start gap-2.5">
              <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0 text-terracotta" />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-semibold text-terracotta">
                  Video uploaded to S3, but job registration failed
                </p>
                <p className="mt-1 text-xs leading-relaxed text-tamarind">
                  {jobError ?? "Could not create the processing job in DynamoDB."} Your video is
                  already safely in Amazon S3 &mdash; retry registration below without uploading
                  again.
                </p>
                <p className="mt-2 break-all rounded-lg border border-linen bg-parchment px-2.5 py-1.5 font-[family-name:var(--font-mono)] text-xs text-tamarind">
                  {uploadedObjectKey}
                </p>
              </div>
            </div>
          </div>
        )}

        {jobState === "registered" && jobError && (
          <div
            role="alert"
            className="mt-3 rounded-xl border border-terracotta/30 bg-carrot/10 px-3.5 py-2.5 text-xs text-terracotta"
          >
            Status refresh failed: {jobError}
          </div>
        )}

        {pipelineActionError && (
          <div
            role="alert"
            className="mt-3 rounded-xl border border-terracotta/30 bg-carrot/10 px-3.5 py-2.5 text-xs text-terracotta"
          >
            {pipelineActionError}
          </div>
        )}

        {uploadPhase === "cancelled" && (
          <div
            role="status"
            className="mt-5 rounded-2xl border border-linen bg-parchment px-4 py-3 text-xs text-cinnamon"
          >
            Upload cancelled. Your local preview is still ready whenever you want to upload.
          </div>
        )}

        {uploadPhase === "error" && uploadError && (
          <div
            role="alert"
            className="mt-5 flex items-start justify-between gap-3 rounded-2xl border border-terracotta/30 bg-carrot/10 px-4 py-3.5 text-left"
          >
            <div className="flex items-start gap-2.5">
              <AlertCircleIcon className="mt-0.5 h-4 w-4 shrink-0 text-terracotta" />
              <div className="text-xs leading-relaxed text-tamarind sm:text-sm">
                <span className="font-semibold text-terracotta">Upload failed: </span>
                <span>{uploadError}</span>
              </div>
            </div>
            <button
              type="button"
              onClick={() => {
                setUploadError(null);
                setUploadPhase("idle");
              }}
              aria-label="Dismiss upload error"
              className="shrink-0 rounded-full px-2 py-0.5 text-xs font-medium text-terracotta transition-colors hover:bg-carrot/15"
            >
              Dismiss
            </button>
          </div>
        )}

        <div className="mt-[18px] flex flex-wrap items-center justify-between gap-4 border-t-2 border-[#bcd7ee] pt-4 text-[15px] text-[#2d3f55]">
          <p className="text-[15px] leading-relaxed text-[#2d3f55]">
            {createdJob?.status === "completed" ? (
              <>
                <span className="font-semibold text-tamarind">Recipe ready:</span>{" "}
                Structured ingredients, steps, checkpoints, and uncertainty notes loaded below.
              </>
            ) : createdJob?.status === "failed" ? (
              <>
                <span className="font-semibold text-terracotta">Extraction failed:</span>{" "}
                Your uploaded video is still saved in Amazon S3 &mdash; retry processing without re-uploading.
              </>
            ) : isJobRunning ? (
              <>
                <span className="font-semibold text-tamarind">Extracting recipe:</span>{" "}
                Running audio transcription, visual analysis, evidence fusion, and recipe synthesis.
              </>
            ) : jobState === "registered" && createdJob ? (
              <>
                <span className="font-semibold text-tamarind">Ready to extract:</span>{" "}
                Start the full AI cooking pipeline on this uploaded video.
              </>
            ) : uploadPhase === "success" && jobState === "error" ? (
              <>
                <span className="font-semibold text-tamarind">S3 upload preserved:</span> Retry
                job registration to save this upload in DynamoDB.
              </>
            ) : selectedVideo ? (
              <>
                <span className="font-semibold text-tamarind">Ready to upload:</span> Your video
                transfers directly to Amazon S3 and registers a processing job.
              </>
            ) : (
              <>
                <span className="font-semibold text-tamarind">Direct S3 upload:</span> Select an
                MP4, MOV, or WebM cooking clip to preview and upload.
              </>
            )}
          </p>

          <div className="flex shrink-0 flex-wrap items-center gap-2.5">
            {isUploading ? (
              <button
                type="button"
                onClick={handleCancelUpload}
                className="rounded-full border border-terracotta/40 bg-parchment px-5 py-2.5 text-xs font-semibold text-terracotta transition-colors hover:bg-carrot/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-carrot"
              >
                Cancel Upload
              </button>
            ) : uploadPhase === "success" && jobState === "error" ? (
              <button
                type="button"
                onClick={() => {
                  void handleRetryJobRegistration();
                }}
                className="rounded-full bg-carrot px-5 py-2.5 text-xs font-semibold text-parchment shadow-sm transition-colors hover:bg-terracotta focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-carrot"
              >
                Retry Job Registration
              </button>
            ) : uploadPhase === "success" && createdJob?.status === "failed" ? (
              <button
                type="button"
                disabled={isStartingPipeline}
                onClick={() => {
                  void handleRetryProcessing();
                }}
                className="rounded-full bg-carrot px-5 py-2.5 text-xs font-semibold text-parchment shadow-sm transition-colors hover:bg-terracotta focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-carrot disabled:cursor-wait disabled:opacity-60"
              >
                {isStartingPipeline ? "Starting Retry..." : "Retry Processing"}
              </button>
            ) : uploadPhase === "success" && createdJob?.status === "completed" ? (
              <button
                type="button"
                disabled={isLoadingRecipe}
                onClick={() => {
                  void loadCompletedRecipe(createdJob.job_id);
                }}
                className="rounded-full border border-curry/30 bg-curry/15 px-5 py-2.5 text-xs font-semibold text-curry transition-colors hover:bg-curry/25 disabled:cursor-wait disabled:opacity-60"
              >
                {isLoadingRecipe ? "Loading Recipe..." : "Reload Recipe"}
              </button>
            ) : uploadPhase === "success" && isJobRunning ? (
              <button
                type="button"
                disabled
                className="inline-flex cursor-wait items-center gap-2 rounded-full bg-tamarind/70 px-5 py-2.5 text-xs font-semibold text-parchment"
              >
                <span
                  className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-parchment border-t-transparent"
                  aria-hidden="true"
                />
                <span>Extracting Recipe...</span>
              </button>
            ) : uploadPhase === "success" && createdJob ? (
              <button
                type="button"
                disabled={isStartingPipeline}
                onClick={() => {
                  void handleStartPipeline();
                }}
                className="rounded-full bg-carrot px-5 py-2.5 text-xs font-semibold text-parchment shadow-sm transition-colors hover:bg-terracotta focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-carrot disabled:cursor-wait disabled:opacity-60"
              >
                {isStartingPipeline ? "Starting..." : "Extract Recipe"}
              </button>
            ) : (
              <button
                type="button"
                disabled={!selectedVideo || isBusy}
                onClick={() => {
                  void handleStartUpload();
                }}
                className="cursor-pointer rounded-full border-2 border-[#1f3a5f] bg-[#1f3a5f] px-[22px] py-2.5 text-[16px] font-semibold text-white transition-opacity disabled:cursor-not-allowed disabled:opacity-40"
              >
                {uploadPhase === "error" || uploadPhase === "cancelled"
                  ? "Retry Upload"
                  : "Upload Video"}
              </button>
            )}
          </div>
        </div>
          </>
        )}
      </div>

      {isAuthenticated && isLoadingRecipe && !recipe && (
        <div
          role="status"
          aria-live="polite"
          className="mx-auto mt-6 flex max-w-3xl items-center gap-3 rounded-2xl border border-linen bg-cream/70 px-5 py-4 text-sm text-tamarind"
        >
          <span
            className="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-carrot border-t-transparent"
            aria-hidden="true"
          />
          <span>Loading your structured recipe from Amazon S3...</span>
        </div>
      )}

      {isAuthenticated && recipeError && createdJob?.status === "completed" && (
        <div
          role="alert"
          className="mx-auto mt-6 flex max-w-3xl flex-wrap items-center justify-between gap-3 rounded-2xl border border-terracotta/30 bg-carrot/10 px-5 py-4 text-xs text-terracotta sm:text-sm"
        >
          <span>Unable to load recipe: {recipeError}</span>
          <button
            type="button"
            onClick={() => {
              void loadCompletedRecipe(createdJob.job_id);
            }}
            className="rounded-full bg-carrot px-4 py-1.5 text-xs font-semibold text-parchment hover:bg-terracotta"
          >
            Retry Loading Recipe
          </button>
        </div>
      )}

      {isAuthenticated && recipe && (
        <div className="mx-auto max-w-4xl">
          <StructuredRecipeDisplay recipe={recipe} />
        </div>
      )}
    </section>
  );
}
