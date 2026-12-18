"use client";

import React from "react";
import type {
  CookingStage,
  EvidenceStatus,
  QuantityStatus,
  StructuredIngredient,
  StructuredRecipe,
  TimestampPrecision,
  VerificationStatus,
} from "../../lib/jobsApi";

interface StructuredRecipeDisplayProps {
  recipe: StructuredRecipe;
}

function formatTimestamp(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) {
    return "--:--";
  }
  const rounded = Math.max(0, Math.round(seconds));
  const mins = Math.floor(rounded / 60);
  const secs = rounded % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function formatTimestampRange(
  start: number | null,
  end: number | null
): string | null {
  if (start === null && end === null) return null;
  if (start !== null && end !== null) {
    if (Math.round(start) === Math.round(end)) {
      return formatTimestamp(start);
    }
    return `${formatTimestamp(start)} – ${formatTimestamp(end)}`;
  }
  return formatTimestamp(start ?? end);
}

const STAGE_LABELS: Record<CookingStage, string> = {
  prep: "Prep",
  tempering: "Tempering",
  cooking: "Cooking",
  grinding: "Grinding",
  finishing: "Finishing",
  serving: "Serving",
};

const PRECISION_LABELS: Record<TimestampPrecision, string> = {
  segment_level: "Audio segment range",
  frame_point: "Sampled frame cue",
  mixed: "Audio + frame cue",
  word_level: "Exact timestamp",
};

const VERIFICATION_STYLES: Record<
  VerificationStatus,
  { label: string; badgeClass: string }
> = {
  verified: {
    label: "Evidence Verified",
    badgeClass: "border-curry/25 bg-curry/10 text-curry",
  },
  partially_verified: {
    label: "Partially Verified",
    badgeClass: "border-turmeric/35 bg-turmeric/15 text-tamarind",
  },
  unverified: {
    label: "Needs Review",
    badgeClass: "border-terracotta/30 bg-terracotta/10 text-terracotta",
  },
};

const EVIDENCE_STATUS_LABELS: Record<EvidenceStatus, string> = {
  corroborated: "Audio + Visual",
  multi_source_not_temporally_aligned: "Audio + Visual (offset)",
  audio_only: "Audio only",
  visual_only: "Visual only",
  conflicting: "Conflicting",
  uncertain: "Uncertain",
};

const QUANTITY_STATUS_META: Record<
  QuantityStatus,
  { label: string; badgeClass: string }
> = {
  exact: {
    label: "Exact",
    badgeClass: "border-curry/25 bg-curry/10 text-curry",
  },
  approximate: {
    label: "Approx.",
    badgeClass: "border-turmeric/35 bg-turmeric/15 text-tamarind",
  },
  uncertain: {
    label: "Uncertain qty",
    badgeClass: "border-terracotta/30 bg-terracotta/10 text-terracotta",
  },
  missing: {
    label: "Not stated",
    badgeClass: "border-tamarind/15 bg-linen/70 text-cinnamon",
  },
};

function formatIngredientMeasure(ingredient: StructuredIngredient): string {
  if (ingredient.quantity === null || ingredient.quantity === undefined) {
    if (ingredient.quantity_note?.trim()) {
      return ingredient.quantity_note.trim();
    }
    return ingredient.quantity_status === "uncertain"
      ? "Quantity uncertain"
      : "Quantity not specified";
  }
  const qtyText = String(ingredient.quantity).trim();
  const unitText = ingredient.unit?.trim() ?? "";
  return unitText ? `${qtyText} ${unitText}` : qtyText;
}

export default function StructuredRecipeDisplay({
  recipe,
}: StructuredRecipeDisplayProps) {
  const verification =
    VERIFICATION_STYLES[recipe.verification_status] ??
    VERIFICATION_STYLES.partially_verified;

  const hasTimingOrServings = Boolean(
    recipe.preparation_time || recipe.cooking_time || recipe.servings
  );

  return (
    <section
      aria-label="Extracted structured recipe"
      className="mt-8 overflow-hidden rounded-[28px] border-[3px] border-[#1f3a5f] bg-white p-5 text-left sm:p-8"
    >
      <div className="rasoi-shelf-thin -mx-5 -mt-5 mb-5 sm:-mx-8 sm:-mt-8 sm:mb-6" aria-hidden="true" />
      {/* Header */}
      <div className="border-b-2 border-[#bcd7ee] pb-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span className="font-mono text-[12px] font-semibold tracking-[0.08em] text-[#d6322e] uppercase">
            Extracted Recipe Card
          </span>
          <span
            className={`inline-flex items-center rounded-full border-2 px-3 py-0.5 text-[12px] font-semibold ${verification.badgeClass}`}
          >
            {verification.label}
          </span>
        </div>

        <h3 className="mt-3 font-[family-name:var(--font-display)] text-2xl font-semibold tracking-tight text-tamarind sm:text-3xl">
          {recipe.recipe_title}
        </h3>

        <p className="mt-2.5 text-sm leading-relaxed text-cinnamon sm:text-[15px]">
          {recipe.description}
        </p>

        {hasTimingOrServings && (
          <div className="mt-4 flex flex-wrap gap-2.5 text-xs">
            {recipe.preparation_time && (
              <span className="rounded-full border border-tamarind/12 bg-cream px-3 py-1 font-medium text-tamarind">
                Prep: {recipe.preparation_time}
              </span>
            )}
            {recipe.cooking_time && (
              <span className="rounded-full border border-tamarind/12 bg-cream px-3 py-1 font-medium text-tamarind">
                Cook: {recipe.cooking_time}
              </span>
            )}
            {recipe.servings && (
              <span className="rounded-full border border-tamarind/12 bg-cream px-3 py-1 font-medium text-tamarind">
                Servings: {recipe.servings}
              </span>
            )}
          </div>
        )}

        <p className="mt-3 font-mono text-[11px] text-cinnamon/80">
          {recipe.source_coverage_note} · Model: {recipe.model_used}
        </p>
      </div>

      {/* Body grid: Ingredients + Instructions */}
      <div className="mt-7 grid gap-8 lg:grid-cols-12">
        {/* Ingredients column */}
        <div className="space-y-6 lg:col-span-5">
          <div className="rounded-2xl border-2 border-[#bcd7ee] bg-[#f4f9fd] p-4 sm:p-5">
            <div className="flex items-center justify-between gap-2 border-b border-tamarind/10 pb-3">
              <h4 className="font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
                Ingredients
              </h4>
              <span className="font-mono text-xs text-cinnamon">
                {recipe.ingredients.length} items
              </span>
            </div>

            {recipe.ingredients.length === 0 ? (
              <p className="mt-3 text-xs text-cinnamon">
                No ingredients were confidently extracted from the video evidence.
              </p>
            ) : (
              <ul className="mt-3 divide-y divide-tamarind/8">
                {recipe.ingredients.map((item) => {
                  const qtyMeta =
                    QUANTITY_STATUS_META[item.quantity_status] ??
                    QUANTITY_STATUS_META.missing;
                  return (
                    <li key={item.ingredient_id} className="py-3 first:pt-1 last:pb-1">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <p className="text-sm font-semibold text-tamarind">
                            {item.name}
                          </p>
                          <p className="mt-0.5 text-xs font-medium text-cinnamon">
                            {formatIngredientMeasure(item)}
                          </p>
                        </div>

                        <div className="flex flex-wrap items-center gap-1.5">
                          <span
                            className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${qtyMeta.badgeClass}`}
                          >
                            {qtyMeta.label}
                          </span>
                          <span className="rounded-full border border-tamarind/10 bg-parchment px-2 py-0.5 text-[10px] text-cinnamon">
                            {EVIDENCE_STATUS_LABELS[item.evidence_status] ??
                              item.evidence_status}
                          </span>
                        </div>
                      </div>

                      {item.forms.length > 0 && (
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {item.forms.map((formItem, idx) => {
                            const formBits = [
                              formItem.form,
                              formItem.stage_context &&
                              formItem.stage_context !== formItem.form
                                ? formItem.stage_context
                                : null,
                              formItem.role ? `(${formItem.role})` : null,
                              formItem.quantity !== null &&
                              formItem.quantity !== undefined
                                ? `${formItem.quantity}${formItem.unit ? ` ${formItem.unit}` : ""}`
                                : formItem.quantity_note?.trim() || null,
                            ].filter(Boolean);
                            return (
                              <span
                                key={`${item.ingredient_id}-form-${idx}`}
                                className="rounded-md bg-linen/70 px-2 py-0.5 text-[11px] text-tamarind"
                              >
                                {formBits.join(" · ") || "Prepared form"}
                              </span>
                            );
                          })}
                        </div>
                      )}

                      {item.uncertainty_note && (
                        <p className="mt-1.5 text-[11px] leading-snug text-terracotta">
                          Note: {item.uncertainty_note}
                        </p>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          {recipe.intermediate_mixtures.length > 0 && (
            <div className="rounded-2xl border-2 border-[#bcd7ee] bg-[#f4f9fd] p-4 sm:p-5">
              <h4 className="font-[family-name:var(--font-display)] text-base font-normal text-[#1f3a5f]">
                Prepared Mixtures &amp; Pastes
              </h4>
              <ul className="mt-3 space-y-2.5">
                {recipe.intermediate_mixtures.map((mixture) => (
                  <li
                    key={mixture.mixture_id}
                    className="rounded-xl border border-[#bcd7ee] bg-white px-3.5 py-2.5"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-tamarind">
                        {mixture.name}
                      </span>
                      <span className="rounded-full bg-linen/80 px-2 py-0.5 font-mono text-[10px] text-cinnamon">
                        {mixture.preparation_stage}
                      </span>
                    </div>
                    {mixture.constituent_ingredients.length > 0 && (
                      <p className="mt-1 text-[11px] text-cinnamon">
                        Contains: {mixture.constituent_ingredients.join(", ")}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>

        {/* Numbered instructions column */}
        <div className="lg:col-span-7">
          <div className="flex items-center justify-between gap-2 border-b border-tamarind/10 pb-3">
            <h4 className="font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
              Step-by-Step Instructions
            </h4>
            <span className="font-mono text-xs text-cinnamon">
              {recipe.numbered_instructions.length} steps
            </span>
          </div>

          <ol className="mt-4 space-y-4">
            {recipe.numbered_instructions.map((step) => {
              const range = formatTimestampRange(
                step.timestamp_start,
                step.timestamp_end
              );
              return (
                <li
                  key={step.step_number}
                  className="rounded-2xl border-2 border-[#bcd7ee] bg-white p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-tamarind font-mono text-xs font-semibold text-parchment">
                        {step.step_number}
                      </span>
                      <span className="rounded-full border border-tamarind/12 bg-cream px-2.5 py-0.5 text-[11px] font-medium text-tamarind">
                        {STAGE_LABELS[step.stage] ?? step.stage}
                      </span>
                      {step.needs_verification && (
                        <span className="rounded-full border border-turmeric/35 bg-turmeric/15 px-2 py-0.5 text-[10px] font-semibold text-tamarind">
                          Check step
                        </span>
                      )}
                    </div>

                    {range && (
                      <span
                        title={step.timestamp_note}
                        className="font-mono text-[11px] text-cinnamon"
                      >
                        {range} ·{" "}
                        {PRECISION_LABELS[step.timestamp_precision] ??
                          step.timestamp_precision}
                      </span>
                    )}
                  </div>

                  <p className="mt-2.5 text-sm leading-relaxed text-tamarind">
                    {step.instruction}
                  </p>

                  {(step.ingredients_used.length > 0 ||
                    step.intermediate_mixtures_used.length > 0) && (
                    <div className="mt-3 flex flex-wrap gap-1.5">
                      {step.ingredients_used.map((ing) => (
                        <span
                          key={`${step.step_number}-ing-${ing}`}
                          className="rounded-full border border-tamarind/10 bg-cream/70 px-2.5 py-0.5 text-[11px] text-cinnamon"
                        >
                          {ing}
                        </span>
                      ))}
                      {step.intermediate_mixtures_used.map((mix) => (
                        <span
                          key={`${step.step_number}-mix-${mix}`}
                          className="rounded-full border border-carrot/20 bg-carrot/8 px-2.5 py-0.5 text-[11px] text-terracotta"
                        >
                          {mix}
                        </span>
                      ))}
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
        </div>
      </div>

      {/* Visual Checkpoints */}
      {recipe.visual_checkpoints.length > 0 && (
        <div className="mt-8 border-t border-tamarind/10 pt-6">
          <h4 className="font-[family-name:var(--font-display)] text-lg font-semibold text-tamarind">
            Visual Checkpoints
          </h4>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            {recipe.visual_checkpoints.map((cp) => (
              <div
                key={cp.checkpoint_id}
                className="rounded-2xl border-2 border-[#bcd7ee] bg-[#fdeceb]/55 p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    {cp.timestamp !== null && (
                      <span className="rounded-full bg-tamarind px-2.5 py-0.5 font-mono text-[11px] font-medium text-parchment">
                        {formatTimestamp(cp.timestamp)}
                      </span>
                    )}
                    {cp.step_number !== null && (
                      <span className="font-mono text-[11px] font-medium text-cinnamon">
                        Step {cp.step_number}
                      </span>
                    )}
                  </div>
                  {cp.needs_visual_verification && (
                    <span className="rounded-full border border-turmeric/35 bg-turmeric/15 px-2 py-0.5 text-[10px] font-semibold text-tamarind">
                      Visual cue
                    </span>
                  )}
                </div>
                <p className="mt-2 text-xs leading-relaxed text-tamarind sm:text-sm">
                  {cp.description}
                </p>
                <p className="mt-1.5 font-mono text-[10px] text-cinnamon/80">
                  {cp.timestamp_note}
                </p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Substitutions */}
      {recipe.substitutions.length > 0 && (
        <div className="mt-7 border-t border-tamarind/10 pt-6">
          <h4 className="font-[family-name:var(--font-display)] text-base font-semibold text-tamarind">
            Substitutions Mentioned
          </h4>
          <ul className="mt-2.5 grid gap-2.5 sm:grid-cols-2">
            {recipe.substitutions.map((sub) => (
              <li
                key={sub.substitution_id}
                className="rounded-xl border border-tamarind/10 bg-cream/40 px-4 py-3 text-xs"
              >
                <p className="font-semibold text-tamarind">
                  {sub.primary_ingredient} → {sub.alternative}
                </p>
                <p className="mt-1 text-cinnamon">{sub.condition_or_note}</p>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Uncertainty & Missing Information */}
      {(recipe.missing_information.length > 0 ||
        recipe.uncertainty_notes.length > 0) && (
        <div className="mt-7 rounded-2xl border border-turmeric/35 bg-turmeric/10 p-4 sm:p-5">
          <h4 className="font-[family-name:var(--font-display)] text-base font-semibold text-tamarind">
            Notes on Uncertainty &amp; Missing Details
          </h4>

          {recipe.missing_information.length > 0 && (
            <ul className="mt-2.5 list-disc space-y-1 pl-5 text-xs text-cinnamon">
              {recipe.missing_information.map((info, idx) => (
                <li key={`missing-${idx}`}>{info}</li>
              ))}
            </ul>
          )}

          {recipe.uncertainty_notes.length > 0 && (
            <ul className="mt-3 space-y-2 border-t border-tamarind/10 pt-3 text-xs">
              {recipe.uncertainty_notes.map((note, idx) => (
                <li key={`uncertain-${idx}`} className="text-tamarind">
                  <span className="font-semibold">{note.subject}:</span>{" "}
                  <span className="text-cinnamon">{note.detail}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
