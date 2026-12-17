"use client";

import { useState } from "react";
import { SAMPLE_RECIPE, type RecipeStep } from "@/data/sampleRecipe";
import { CheckEyeIcon } from "./Icons";

const TINT_BADGE_MAP: Record<RecipeStep["stageTint"], string> = {
  carrot: "bg-carrot/15 text-carrot border-carrot/25",
  turmeric: "bg-turmeric/15 text-turmeric border-turmeric/25",
  terracotta: "bg-terracotta/15 text-terracotta border-terracotta/25",
  curry: "bg-curry/15 text-curry border-curry/25",
};

export function RecipeExample() {
  const [activeStepNumber, setActiveStepNumber] = useState<number>(1);
  const activeStep =
    SAMPLE_RECIPE.steps.find((step) => step.stepNumber === activeStepNumber) ??
    SAMPLE_RECIPE.steps[0];

  return (
    <section
      id="example-recipe"
      className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8 lg:py-20"
    >
      <div className="flex flex-col justify-between gap-4 md:flex-row md:items-end">
        <div className="max-w-2xl">
          <p className="text-xs font-semibold uppercase tracking-widest text-carrot">
            Example Output
          </p>
          <h2 className="mt-2 font-[family-name:var(--font-display)] text-3xl font-semibold tracking-tight text-tamarind sm:text-4xl">
            A structured recipe, straight from a family video
          </h2>
          <p className="mt-3 text-base text-cinnamon">
            Select any cooking step below to inspect how spoken Hinglish cues pair with visual
            checkpoints.
          </p>
        </div>

        <span className="inline-flex w-fit items-center rounded-full border border-linen bg-cream px-3.5 py-1.5 text-xs font-medium text-cinnamon">
          {SAMPLE_RECIPE.sourceLabel}
        </span>
      </div>

      <div className="mt-10 overflow-hidden rounded-3xl border border-linen bg-cream/65 shadow-sm">
        <div className="border-b border-linen bg-cream px-6 py-6 sm:px-8">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                {SAMPLE_RECIPE.languages.map((lang) => (
                  <span
                    key={lang}
                    className="rounded-full bg-parchment px-2.5 py-0.5 text-xs font-medium text-cinnamon"
                  >
                    {lang}
                  </span>
                ))}
                <span className="font-[family-name:var(--font-mono)] text-xs text-cinnamon">
                  Video {SAMPLE_RECIPE.duration}
                </span>
              </div>
              <h3 className="mt-2 font-[family-name:var(--font-display)] text-2xl font-semibold text-tamarind sm:text-3xl">
                {SAMPLE_RECIPE.title}
              </h3>
              <p className="mt-2 max-w-2xl text-sm leading-relaxed text-cinnamon">
                {SAMPLE_RECIPE.summary}
              </p>
            </div>

            <div className="grid grid-cols-3 gap-4 rounded-2xl border border-linen bg-parchment px-4 py-3 text-center">
              <div>
                <p className="text-[11px] uppercase tracking-wider text-cinnamon">Prep</p>
                <p className="mt-0.5 text-sm font-semibold text-tamarind">
                  {SAMPLE_RECIPE.prepTime}
                </p>
              </div>
              <div>
                <p className="text-[11px] uppercase tracking-wider text-cinnamon">Cook</p>
                <p className="mt-0.5 text-sm font-semibold text-tamarind">
                  {SAMPLE_RECIPE.cookTime}
                </p>
              </div>
              <div>
                <p className="text-[11px] uppercase tracking-wider text-cinnamon">Yield</p>
                <p className="mt-0.5 text-sm font-semibold text-tamarind">
                  {SAMPLE_RECIPE.servings}
                </p>
              </div>
            </div>
          </div>
        </div>

        <div className="grid lg:grid-cols-12">
          <aside className="border-b border-linen bg-parchment/70 p-6 lg:col-span-5 lg:border-r lg:border-b-0 sm:p-8">
            <h4 className="font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
              Ingredients &amp; Andaaz Translation
            </h4>
            <p className="mt-1 text-xs text-cinnamon">
              Approximate beginner quantities alongside the cook&apos;s spoken words
            </p>

            <ul className="mt-5 divide-y divide-linen/80">
              {SAMPLE_RECIPE.ingredients.map((item) => (
                <li key={item.name} className="py-3 first:pt-0 last:pb-0">
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="text-sm font-medium text-tamarind">{item.name}</span>
                    <span className="shrink-0 text-sm font-semibold text-carrot">
                      {item.measured}
                    </span>
                  </div>
                  <p className="mt-0.5 text-xs italic text-cinnamon">{item.traditionalCue}</p>
                </li>
              ))}
            </ul>
          </aside>

          <div className="p-6 lg:col-span-7 sm:p-8">
            <h4 className="font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
              Step-by-step Instructions &amp; Visual Checkpoints
            </h4>

            <div className="mt-4 space-y-3">
              {SAMPLE_RECIPE.steps.map((step) => {
                const isActive = step.stepNumber === activeStep.stepNumber;
                return (
                  <button
                    key={step.stepNumber}
                    type="button"
                    onClick={() => setActiveStepNumber(step.stepNumber)}
                    className={`w-full rounded-2xl border p-4 text-left transition-all ${
                      isActive
                        ? "border-carrot/60 bg-parchment shadow-sm"
                        : "border-linen bg-parchment/55 hover:border-turmeric/60 hover:bg-parchment"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-3">
                      <div className="flex items-center gap-2.5">
                        <span
                          className={`flex h-7 w-7 items-center justify-center rounded-full text-xs font-semibold ${
                            isActive
                              ? "bg-carrot text-parchment"
                              : "bg-cream text-tamarind"
                          }`}
                        >
                          {step.stepNumber}
                        </span>
                        <span className="font-[family-name:var(--font-display)] text-base font-semibold text-tamarind">
                          {step.title}
                        </span>
                      </div>
                      <span className="font-[family-name:var(--font-mono)] text-xs text-cinnamon">
                        {step.timestamp}
                      </span>
                    </div>

                    {isActive && (
                      <div className="mt-4 space-y-3 border-t border-linen pt-4">
                        <p className="text-sm leading-relaxed text-tamarind">
                          {step.instruction}
                        </p>

                        <div className="rounded-xl bg-cream px-3.5 py-2.5">
                          <div className="flex items-center justify-between text-[11px] font-medium text-cinnamon">
                            <span>Spoken in video ({step.languageTag})</span>
                            <span className="font-[family-name:var(--font-mono)]">
                              @{step.timestamp}
                            </span>
                          </div>
                          <p className="mt-1 text-xs italic text-tamarind">
                            {step.spokenQuote}
                          </p>
                        </div>

                        <div
                          className={`rounded-xl border px-3.5 py-2.5 ${TINT_BADGE_MAP[step.stageTint]}`}
                        >
                          <div className="flex items-center gap-1.5 text-xs font-semibold">
                            <CheckEyeIcon className="h-4 w-4 shrink-0" />
                            <span>Visual checkpoint</span>
                          </div>
                          <p className="mt-1 text-xs leading-relaxed text-tamarind">
                            {step.visualCheckpoint}
                          </p>
                          <p className="mt-1 text-[11px] text-cinnamon">
                            Sensory cue: {step.sensoryCue}
                          </p>
                        </div>
                      </div>
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
