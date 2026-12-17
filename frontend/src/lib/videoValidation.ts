export interface SupportedVideoFormat {
  extension: string;
  label: string;
  mimeTypes: readonly string[];
}

export const SUPPORTED_VIDEO_FORMATS: readonly SupportedVideoFormat[] = [
  {
    extension: ".mp4",
    label: "MP4",
    mimeTypes: ["video/mp4"],
  },
  {
    extension: ".mov",
    label: "MOV",
    mimeTypes: ["video/quicktime"],
  },
  {
    extension: ".webm",
    label: "WebM",
    mimeTypes: ["video/webm"],
  },
] as const;

export const VIDEO_INPUT_ACCEPT =
  "video/mp4,video/quicktime,video/webm,.mp4,.mov,.webm";

const DEFAULT_MAX_VIDEO_SIZE_MB = 500;
const BYTES_PER_MB = 1024 * 1024;
const METADATA_PROBE_TIMEOUT_MS = 8000;

export function getMaxVideoSizeMb(): number {
  const raw = process.env.NEXT_PUBLIC_MAX_VIDEO_SIZE_MB;
  if (!raw) return DEFAULT_MAX_VIDEO_SIZE_MB;

  const parsed = Number(raw);
  if (!Number.isFinite(parsed) || parsed <= 0) {
    return DEFAULT_MAX_VIDEO_SIZE_MB;
  }
  return parsed;
}

export function getMaxVideoSizeBytes(): number {
  return getMaxVideoSizeMb() * BYTES_PER_MB;
}

export interface VideoFileDescriptor {
  name: string;
  size: number;
  type: string;
}

export type VideoValidationResult =
  | {
      valid: true;
      formatLabel: string;
      mimeType: string;
    }
  | {
      valid: false;
      error: string;
    };

export interface VideoMetadata {
  durationSeconds: number;
  width: number;
  height: number;
}

export interface SelectedVideoPreview {
  file: File;
  objectUrl: string;
  name: string;
  sizeBytes: number;
  formatLabel: string;
  mimeType: string;
  durationSeconds: number;
  width: number;
  height: number;
}

function getFileExtension(filename: string): string {
  const dotIndex = filename.lastIndexOf(".");
  if (dotIndex < 0) return "";
  return filename.slice(dotIndex).toLowerCase();
}

function resolveSupportedFormat(file: VideoFileDescriptor): SupportedVideoFormat | null {
  const extension = getFileExtension(file.name);
  const normalizedMime = file.type.trim().toLowerCase();

  const matchedByExtension = SUPPORTED_VIDEO_FORMATS.find(
    (fmt) => fmt.extension === extension
  );
  const matchedByMime = normalizedMime
    ? SUPPORTED_VIDEO_FORMATS.find((fmt) => fmt.mimeTypes.includes(normalizedMime))
    : undefined;

  if (normalizedMime) {
    // When the browser reports a MIME type, require it to be one of our supported video types.
    if (!matchedByMime) {
      return null;
    }
    // If an extension is also present, prevent mismatched/disguised extensions (e.g. clip.avi with spoofed MIME).
    if (extension && matchedByExtension && matchedByExtension.extension !== matchedByMime.extension) {
      return null;
    }
    if (extension && !matchedByExtension) {
      return null;
    }
    return matchedByMime;
  }

  // Some desktop OSes leave file.type empty for .mov files; fall back to extension check.
  return matchedByExtension ?? null;
}

export function validateVideoFile(
  file: VideoFileDescriptor,
  maxSizeBytes: number = getMaxVideoSizeBytes()
): VideoValidationResult {
  const matchedFormat = resolveSupportedFormat(file);
  if (!matchedFormat) {
    return {
      valid: false,
      error:
        "Unsupported file format. Please choose an MP4, MOV, or WebM cooking video.",
    };
  }

  if (file.size <= 0) {
    return {
      valid: false,
      error: "The selected video file is empty. Please choose a valid recording.",
    };
  }

  if (file.size > maxSizeBytes) {
    const maxMb = Math.round(maxSizeBytes / BYTES_PER_MB);
    return {
      valid: false,
      error: `This video is ${formatFileSize(file.size)}, which exceeds the ${maxMb} MB preview limit. Please choose a smaller clip.`,
    };
  }

  return {
    valid: true,
    formatLabel: matchedFormat.label,
    mimeType: matchedFormat.mimeTypes[0],
  };
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < BYTES_PER_MB) {
    return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  }
  if (bytes < 1024 * BYTES_PER_MB) {
    return `${(bytes / BYTES_PER_MB).toFixed(1)} MB`;
  }
  return `${(bytes / (1024 * BYTES_PER_MB)).toFixed(2)} GB`;
}

export function formatVideoDuration(totalSeconds: number): string {
  if (!Number.isFinite(totalSeconds) || totalSeconds < 0) {
    return "00:00";
  }

  const rounded = Math.round(totalSeconds);
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const seconds = rounded % 60;

  const mm = String(minutes).padStart(2, "0");
  const ss = String(seconds).padStart(2, "0");

  if (hours > 0) {
    return `${hours}:${mm}:${ss}`;
  }
  return `${mm}:${ss}`;
}

export function probePlayableVideo(
  objectUrl: string,
  signal?: AbortSignal
): Promise<VideoMetadata> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Video validation aborted", "AbortError"));
      return;
    }

    const video = document.createElement("video");
    video.preload = "metadata";
    video.muted = true;
    video.playsInline = true;

    let settled = false;

    const cleanup = () => {
      video.removeEventListener("loadedmetadata", handleLoadedMetadata);
      video.removeEventListener("durationchange", handleDurationResolved);
      video.removeEventListener("error", handleError);
      signal?.removeEventListener("abort", handleAbort);
      window.clearTimeout(timeoutId);
      video.removeAttribute("src");
      video.load();
    };

    const fail = (message: string) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error(message));
    };

    const finishWithMetadata = (durationSeconds: number, width: number, height: number) => {
      if (settled) return;
      settled = true;
      cleanup();
      resolve({ durationSeconds, width, height });
    };

    const handleDurationResolved = () => {
      if (settled) return;
      if (Number.isFinite(video.duration) && video.duration > 0) {
        finishWithMetadata(video.duration, video.videoWidth, video.videoHeight);
      }
    };

    const handleLoadedMetadata = () => {
      if (settled) return;
      const { duration, videoWidth, videoHeight } = video;

      if (videoWidth <= 0 || videoHeight <= 0) {
        fail(
          "This file does not appear to contain a playable video track. Please choose a valid MP4, MOV, or WebM video."
        );
        return;
      }

      if (duration === Infinity) {
        // Some WebM containers lack duration metadata until the browser seeks past the end.
        video.addEventListener("durationchange", handleDurationResolved);
        video.currentTime = 1e101;
        return;
      }

      if (!Number.isFinite(duration) || duration <= 0) {
        fail("Could not read a valid duration from this video file.");
        return;
      }

      finishWithMetadata(duration, videoWidth, videoHeight);
    };

    const handleError = () => {
      fail(
        "Your browser could not play this video file. It may be corrupted or encoded with an unsupported codec."
      );
    };

    const handleAbort = () => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new DOMException("Video validation aborted", "AbortError"));
    };

    const timeoutId = window.setTimeout(() => {
      fail("Timed out while inspecting the video file. Please try another clip.");
    }, METADATA_PROBE_TIMEOUT_MS);

    video.addEventListener("loadedmetadata", handleLoadedMetadata);
    video.addEventListener("error", handleError);
    signal?.addEventListener("abort", handleAbort);

    video.src = objectUrl;
  });
}
