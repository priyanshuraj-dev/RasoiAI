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
      className={`group rounded-[20px] border-[3px] border-dashed px-5 py-9 text-center transition-all focus-visible:outline-[3px] focus-visible:outline-offset-[3px] focus-visible:outline-[#d6322e] ${
        isValidating
          ? "cursor-wait border-[#f08a24] bg-[#fff7f6]"
          : isDragging
            ? "cursor-copy border-[#d6322e] bg-[#fff7f6]"
            : "cursor-pointer border-[#bcd7ee] bg-white hover:border-[#d6322e]"
      }`}
    >
      <div
        className={`mx-auto mb-3 grid h-16 w-16 place-items-center rounded-[18px] transition-colors ${
          isDragging
            ? "bg-[#d6322e] text-white"
            : "bg-[#e6f1fa] text-[#d6322e]"
        }`}
      >
        {isValidating ? (
          <span
            className="h-7 w-7 animate-spin rounded-full border-2 border-[#d6322e] border-t-transparent"
            aria-hidden="true"
          />
        ) : (
          <UploadCloudIcon className="h-[30px] w-[30px]" />
        )}
      </div>

      {isValidating ? (
        <div role="status" aria-live="polite">
          <h3 className="font-[family-name:var(--font-display)] text-[22px] font-normal text-[#1f3a5f]">
            Checking your cooking video...
          </h3>
          <p className="mt-1 mb-3.5 text-[16px] text-[#5a6f86]">
            Verifying format, duration, and browser playback compatibility
          </p>
        </div>
      ) : (
        <div>
          <h3 className="font-[family-name:var(--font-display)] text-[22px] font-normal text-[#1f3a5f]">
            {isDragging
              ? "Drop your cooking video here"
              : "Drag and drop a cooking clip, or click to browse"}
          </h3>
          <p className="mt-1 mb-3.5 text-[16px] text-[#5a6f86]">
            Supports MP4, MOV, or WebM up to {maxSizeMb} MB. Casual smartphone videos welcome.
          </p>
          <span className="inline-flex items-center rounded-full border-2 border-[#1f3a5f] bg-white px-[22px] py-2 text-[16px] font-semibold text-[#1f3a5f] transition-colors group-hover:bg-[#f4f9fd]">
            Choose video from device
          </span>
        </div>
      )}
    </div>
  );
}
