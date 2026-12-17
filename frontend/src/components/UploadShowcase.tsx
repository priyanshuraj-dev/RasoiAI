"use client";

import React, { useRef, useState } from "react";
import { UploadCloudIcon } from "./Icons";

const LANGUAGE_OPTIONS = ["Hinglish", "Hindi", "English"] as const;
type LanguageOption = (typeof LANGUAGE_OPTIONS)[number];

interface SelectedVideoMeta {
  name: string;
  sizeLabel: string;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024 * 1024) {
    return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function UploadShowcase() {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [selectedLanguage, setSelectedLanguage] = useState<LanguageOption>("Hinglish");
  const [isDragging, setIsDragging] = useState(false);
  const [selectedFile, setSelectedFile] = useState<SelectedVideoMeta | null>(null);

  const handleFileSelection = (file: File | undefined) => {
    if (!file) return;
    setSelectedFile({
      name: file.name,
      sizeLabel: formatBytes(file.size),
    });
  };

  return (
    <section id="upload" className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8 lg:py-20">
      <div className="mx-auto max-w-3xl text-center">
        <p className="text-xs font-semibold uppercase tracking-widest text-carrot">
          Recipe Studio Preview
        </p>
        <h2 className="mt-2 font-[family-name:var(--font-display)] text-3xl font-semibold tracking-tight text-tamarind sm:text-4xl">
          Drop in a home-cooking video
        </h2>
        <p className="mt-3 text-base text-cinnamon">
          Select the spoken language and preview how your video enters the recipe extraction workspace.
        </p>
      </div>

      <div className="mx-auto mt-10 max-w-3xl rounded-3xl border border-linen bg-cream/70 p-5 shadow-sm sm:p-8">
        <div className="flex flex-wrap items-center justify-between gap-3 pb-5">
          <span className="text-sm font-medium text-tamarind">Spoken language in video</span>
          <div className="inline-flex rounded-full border border-linen bg-parchment p-1">
            {LANGUAGE_OPTIONS.map((lang) => {
              const active = selectedLanguage === lang;
              return (
                <button
                  key={lang}
                  type="button"
                  onClick={() => setSelectedLanguage(lang)}
                  className={`rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors ${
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

        <div
          role="button"
          tabIndex={0}
          onClick={() => inputRef.current?.click()}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              inputRef.current?.click();
            }
          }}
          onDragOver={(e) => {
            e.preventDefault();
            setIsDragging(true);
          }}
          onDragLeave={() => setIsDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setIsDragging(false);
            handleFileSelection(e.dataTransfer.files?.[0]);
          }}
          className={`cursor-pointer rounded-2xl border-2 border-dashed p-8 text-center transition-all sm:p-12 ${
            isDragging
              ? "border-carrot bg-carrot/5"
              : "border-linen bg-parchment/90 hover:border-turmeric/70"
          }`}
        >
          <input
            ref={inputRef}
            type="file"
            accept="video/mp4,video/quicktime,video/webm,.mp4,.mov,.webm"
            className="hidden"
            onChange={(e) => handleFileSelection(e.target.files?.[0])}
          />

          <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-turmeric/15 text-carrot">
            <UploadCloudIcon className="h-7 w-7" />
          </div>

          {selectedFile ? (
            <div className="mt-5">
              <p className="font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
                {selectedFile.name}
              </p>
              <p className="mt-1 text-sm text-cinnamon">
                {selectedFile.sizeLabel} &middot; Language set to{" "}
                <span className="font-medium text-tamarind">{selectedLanguage}</span>
              </p>
              <p className="mt-4 inline-flex items-center rounded-full bg-curry/15 px-3.5 py-1 text-xs font-medium text-curry">
                Ready for pipeline preview (no file uploaded in Milestone 1)
              </p>
            </div>
          ) : (
            <div className="mt-5">
              <p className="font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
                Drag and drop a cooking clip, or click to browse
              </p>
              <p className="mt-1.5 text-sm text-cinnamon">
                Supports MP4, MOV, or WebM &mdash; casual smartphone videos welcome
              </p>
            </div>
          )}
        </div>

        <div className="mt-5 flex flex-col items-start justify-between gap-4 border-t border-linen pt-5 sm:flex-row sm:items-center">
          <p className="text-xs leading-relaxed text-cinnamon">
            <span className="font-semibold text-tamarind">UI Preview Only:</span> Video upload,
            WhisperX transcription, and multimodal extraction will be connected in upcoming milestones.
          </p>

          <button
            type="button"
            disabled
            title="Recipe extraction will be enabled in a future milestone"
            className="shrink-0 cursor-not-allowed rounded-full bg-tamarind/40 px-5 py-2.5 text-xs font-semibold text-parchment"
          >
            Extract Recipe (Coming Soon)
          </button>
        </div>
      </div>
    </section>
  );
}
