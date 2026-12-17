"use client";

import React, { useState } from "react";
import { UploadCloudIcon } from "../Icons";

interface VideoDropzoneProps {
  maxSizeMb: number;
  isValidating: boolean;
  onSelectClick: () => void;
  onFileDropped: (file: File | undefined) => void;
}

export function VideoDropzone({
  maxSizeMb,
  isValidating,
  onSelectClick,
  onFileDropped,
}: VideoDropzoneProps) {
  const [dragDepth, setDragDepth] = useState(0);
  const isDragging = dragDepth > 0;

  return (
    <div
      role="button"
      tabIndex={isValidating ? -1 : 0}
      aria-disabled={isValidating}
      aria-label="Upload cooking video area. Press Enter or Space to browse files, or drag and drop a video."
      onClick={() => {
        if (!isValidating) onSelectClick();
      }}
      onKeyDown={(e) => {
        if (isValidating) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelectClick();
        }
      }}
      onDragEnter={(e) => {
        e.preventDefault();
        if (!isValidating) setDragDepth((d) => d + 1);
      }}
      onDragOver={(e) => {
        e.preventDefault();
        e.dataTransfer.dropEffect = isValidating ? "none" : "copy";
      }}
      onDragLeave={(e) => {
        e.preventDefault();
        setDragDepth((d) => Math.max(0, d - 1));
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragDepth(0);
        if (isValidating) return;
        onFileDropped(e.dataTransfer.files?.[0]);
      }}
      className={`group rounded-2xl border-2 border-dashed p-8 text-center transition-all focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-carrot sm:p-12 ${
        isValidating
          ? "cursor-wait border-turmeric/60 bg-parchment/80"
          : isDragging
            ? "scale-[1.01] cursor-copy border-carrot bg-carrot/10 shadow-inner"
            : "cursor-pointer border-linen bg-parchment/90 hover:border-turmeric/70 hover:bg-parchment"
      }`}
    >
      <div
        className={`mx-auto flex h-14 w-14 items-center justify-center rounded-2xl transition-colors ${
          isDragging
            ? "bg-carrot text-parchment"
            : "bg-turmeric/15 text-carrot group-hover:bg-turmeric/25"
        }`}
      >
        {isValidating ? (
          <span
            className="h-6 w-6 animate-spin rounded-full border-2 border-carrot border-t-transparent"
            aria-hidden="true"
          />
        ) : (
          <UploadCloudIcon className="h-7 w-7" />
        )}
      </div>

      {isValidating ? (
        <div className="mt-5" role="status" aria-live="polite">
          <p className="font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
            Checking your cooking video...
          </p>
          <p className="mt-1.5 text-sm text-cinnamon">
            Verifying format, duration, and browser playback compatibility
          </p>
        </div>
      ) : (
        <div className="mt-5">
          <p className="font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
            {isDragging
              ? "Drop your cooking video here"
              : "Drag and drop a cooking clip, or click to browse"}
          </p>
          <p className="mt-1.5 text-sm text-cinnamon">
            Supports MP4, MOV, or WebM up to {maxSizeMb} MB &mdash; casual smartphone videos welcome
          </p>
          <span className="mt-4 inline-flex items-center rounded-full border border-linen bg-cream/80 px-4 py-1.5 text-xs font-medium text-tamarind transition-colors group-hover:border-turmeric/50">
            Choose video from device
          </span>
        </div>
      )}
    </div>
  );
}
