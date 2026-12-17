"use client";

import React, { useState } from "react";
import {
  formatFileSize,
  formatVideoDuration,
  type SelectedVideoPreview,
} from "@/lib/videoValidation";
import { FilmIcon, RefreshIcon, TrashIcon } from "../Icons";

interface VideoPreviewCardProps {
  video: SelectedVideoPreview;
  languageLabel: string;
  isBusy: boolean;
  onReplaceClick: () => void;
  onRemoveClick: () => void;
  onFileDropped: (file: File | undefined) => void;
}

export function VideoPreviewCard({
  video,
  languageLabel,
  isBusy,
  onReplaceClick,
  onRemoveClick,
  onFileDropped,
}: VideoPreviewCardProps) {
  const [dragDepth, setDragDepth] = useState(0);
  const isDraggingOver = dragDepth > 0;

  return (
    <div
      onDragEnter={(e) => {
        e.preventDefault();
        if (!isBusy) setDragDepth((d) => d + 1);
      }}
      onDragOver={(e) => {
        e.preventDefault();
        e.dataTransfer.dropEffect = isBusy ? "none" : "copy";
      }}
      onDragLeave={(e) => {
        e.preventDefault();
        setDragDepth((d) => Math.max(0, d - 1));
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragDepth(0);
        if (!isBusy) {
          onFileDropped(e.dataTransfer.files?.[0]);
        }
      }}
      className={`relative overflow-hidden rounded-2xl border bg-parchment transition-all ${
        isDraggingOver ? "border-carrot ring-2 ring-carrot/25" : "border-linen"
      }`}
    >
      <div className="relative bg-tamarind">
        <video
          key={video.objectUrl}
          src={video.objectUrl}
          controls
          playsInline
          preload="metadata"
          aria-label={`Preview of ${video.name}`}
          className="aspect-video max-h-[380px] w-full bg-tamarind object-contain"
        />

        {isDraggingOver && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-tamarind/80 p-4 text-center">
            <p className="font-[family-name:var(--font-display)] text-lg font-semibold text-parchment">
              Drop video to replace preview
            </p>
          </div>
        )}
      </div>

      <div className="p-4 sm:p-5">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-turmeric/15 text-carrot">
                <FilmIcon className="h-4 w-4" />
              </span>
              <p
                title={video.name}
                className="truncate font-[family-name:var(--font-display)] text-base font-semibold text-tamarind sm:text-lg"
              >
                {video.name}
              </p>
            </div>

            <dl className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-cinnamon">
              <div className="flex items-center gap-1.5">
                <dt className="sr-only">Format</dt>
                <dd className="rounded-full bg-cream px-2.5 py-0.5 font-semibold text-tamarind">
                  {video.formatLabel}
                </dd>
              </div>

              <div className="flex items-center gap-1">
                <dt className="text-cinnamon">Size:</dt>
                <dd className="font-medium text-tamarind">
                  {formatFileSize(video.sizeBytes)}
                </dd>
              </div>

              <div className="flex items-center gap-1">
                <dt className="text-cinnamon">Duration:</dt>
                <dd className="font-[family-name:var(--font-mono)] font-medium text-tamarind">
                  {formatVideoDuration(video.durationSeconds)}
                </dd>
              </div>

              {video.width > 0 && video.height > 0 && (
                <div className="flex items-center gap-1">
                  <dt className="text-cinnamon">Resolution:</dt>
                  <dd className="font-[family-name:var(--font-mono)] text-tamarind">
                    {video.width}&times;{video.height}
                  </dd>
                </div>
              )}

              <div className="flex items-center gap-1">
                <dt className="text-cinnamon">Audio:</dt>
                <dd className="font-medium text-curry">{languageLabel}</dd>
              </div>
            </dl>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={isBusy}
              onClick={onReplaceClick}
              className="inline-flex items-center gap-1.5 rounded-full border border-linen bg-cream/80 px-3.5 py-2 text-xs font-semibold text-tamarind transition-colors hover:border-turmeric/60 hover:bg-cream focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-carrot disabled:cursor-not-allowed disabled:opacity-55"
            >
              <RefreshIcon className="h-3.5 w-3.5" />
              <span>Change video</span>
            </button>

            <button
              type="button"
              disabled={isBusy}
              onClick={onRemoveClick}
              className="inline-flex items-center gap-1.5 rounded-full border border-carrot/30 bg-carrot/10 px-3.5 py-2 text-xs font-semibold text-terracotta transition-colors hover:bg-carrot/15 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-carrot disabled:cursor-not-allowed disabled:opacity-55"
            >
              <TrashIcon className="h-3.5 w-3.5" />
              <span>Remove</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
