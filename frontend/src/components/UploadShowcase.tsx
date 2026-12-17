"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  createProcessingJob,
  fetchProcessingJob,
  type JobStatus,
  type ProcessingJob,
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
import { AlertCircleIcon, CheckCircleIcon, RefreshIcon } from "./Icons";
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

export function UploadShowcase() {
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

  const maxSizeMb = getMaxVideoSizeMb();
  const maxSizeBytes = getMaxVideoSizeBytes();
  const isUploading = uploadPhase === "preparing" || uploadPhase === "uploading";
  const isBusy = isValidating || isUploading || jobState === "registering";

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
  }, []);

  useEffect(() => {
    return () => {
      probeControllerRef.current?.abort();
      uploadControllerRef.current?.abort();
      jobControllerRef.current?.abort();
      revokeActiveUrl();
    };
  }, [revokeActiveUrl]);

  const openFilePicker = () => {
    if (isBusy) return;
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
    if (!file || isBusy) return;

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
    if (!selectedVideo || uploadInProgressRef.current || uploadPhase === "success") {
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
      const message =
        error instanceof Error && error.message
          ? error.message
          : "Unable to refresh job status.";
      setJobError(message);
    } finally {
      setIsRefreshingJob(false);
    }
  };

  const handleCancelUpload = () => {
    uploadControllerRef.current?.abort();
  };

  return (
    <section id="upload" className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8 lg:py-20">
      <div className="mx-auto max-w-3xl text-center">
        <p className="text-xs font-semibold uppercase tracking-widest text-carrot">
          Recipe Studio
        </p>
        <h2 className="mt-2 font-[family-name:var(--font-display)] text-3xl font-semibold tracking-tight text-tamarind sm:text-4xl">
          Drop in a home-cooking video
        </h2>
        <p className="mt-3 text-base text-cinnamon">
          Select the spoken language, preview your cooking clip, and upload it directly to storage.
        </p>
      </div>

      <div className="mx-auto mt-10 max-w-3xl rounded-3xl border border-linen bg-cream/70 p-5 shadow-sm sm:p-8">
        <div className="flex flex-wrap items-center justify-between gap-3 pb-5">
          <span className="text-sm font-medium text-tamarind">Spoken language in video</span>
          <div
            role="group"
            aria-label="Spoken language in video"
            className="inline-flex rounded-full border border-linen bg-parchment p-1"
          >
            {LANGUAGE_OPTIONS.map((lang) => {
              const active = selectedLanguage === lang;
              return (
                <button
                  key={lang}
                  type="button"
                  disabled={isUploading || jobState === "registering"}
                  aria-pressed={active}
                  onClick={() => setSelectedLanguage(lang)}
                  className={`rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-carrot disabled:cursor-not-allowed disabled:opacity-60 ${
                    active
                      ? "bg-tamarind text-parchment"
                      : "text-cinnamon hover:text-tamarind"
                  }`}
                >
                  {lang}
                </button>
              );
            })}
          </div>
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
            className="mt-5 rounded-2xl border border-turmeric/35 bg-parchment p-4"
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
              className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-cream"
            >
              <div
                className={`h-full rounded-full transition-all duration-200 ${
                  uploadPhase === "preparing"
                    ? "w-1/4 animate-pulse bg-turmeric"
                    : "bg-carrot"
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
                <dd className="mt-0.5 font-medium capitalize text-tamarind">
                  {createdJob.current_stage}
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

        <div className="mt-5 flex flex-col items-start justify-between gap-4 border-t border-linen pt-5 sm:flex-row sm:items-center">
          <p className="text-xs leading-relaxed text-cinnamon">
            {jobState === "registered" ? (
              <>
                <span className="font-semibold text-tamarind">Job registered:</span> Automated
                transcription and AI recipe extraction will be connected in upcoming milestones.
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
            ) : uploadPhase === "success" ? (
              <button
                type="button"
                disabled
                title="Recipe extraction will be enabled in an upcoming milestone"
                className="cursor-not-allowed rounded-full bg-tamarind/40 px-5 py-2.5 text-xs font-semibold text-parchment"
              >
                Extract Recipe (Coming Soon)
              </button>
            ) : (
              <button
                type="button"
                disabled={!selectedVideo || isBusy}
                onClick={() => {
                  void handleStartUpload();
                }}
                className="rounded-full bg-carrot px-5 py-2.5 text-xs font-semibold text-parchment shadow-sm transition-colors hover:bg-terracotta focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-carrot disabled:cursor-not-allowed disabled:bg-tamarind/35 disabled:shadow-none"
              >
                {uploadPhase === "error" || uploadPhase === "cancelled"
                  ? "Retry Upload"
                  : "Upload Video"}
              </button>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
