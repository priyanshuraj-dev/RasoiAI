"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/components/auth/AuthProvider";
import { Footer } from "@/components/Footer";
import { Navbar } from "@/components/Navbar";
import StructuredRecipeDisplay from "@/components/recipe/StructuredRecipeDisplay";
import { AuthenticationRequiredError } from "@/lib/authToken";
import { fetchJobRecipe, type StructuredRecipe } from "@/lib/jobsApi";
import {
  deleteMyRecipe,
  fetchMyRecipes,
  type RecipeHistoryItem,
} from "@/lib/recipesApi";

function formatRecipeDate(isoValue: string | null | undefined): string {
  if (!isoValue) return "";
  const parsed = new Date(isoValue);
  if (Number.isNaN(parsed.getTime())) return isoValue;
  return parsed.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

function formatVerificationLabel(status: string | null): string {
  if (status === "verified") return "Evidence Verified";
  if (status === "partially_verified") return "Partially Verified";
  return "Needs Review";
}

export default function MyRecipesPage() {
  const {
    status: authStatus,
    isConfigured: isAuthConfigured,
    authError,
    login,
    signup,
    markSessionExpired,
  } = useAuth();

  const isAuthenticated = authStatus === "authenticated";

  const [items, setItems] = useState<RecipeHistoryItem[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [isLoadingList, setIsLoadingList] = useState(false);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [selectedRecipe, setSelectedRecipe] = useState<StructuredRecipe | null>(null);
  const [isLoadingRecipe, setIsLoadingRecipe] = useState(false);
  const [recipeError, setRecipeError] = useState<string | null>(null);

  const [confirmDeleteJobId, setConfirmDeleteJobId] = useState<string | null>(null);
  const [deletingJobId, setDeletingJobId] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const recipeViewerRef = useRef<HTMLDivElement | null>(null);

  const loadFirstPage = useCallback(
    async (signal?: AbortSignal) => {
      setIsLoadingList(true);
      setListError(null);
      try {
        const page = await fetchMyRecipes({ limit: 12, signal });
        if (signal?.aborted) return;
        setItems(page.items);
        setNextCursor(page.next_cursor);
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") {
          return;
        }
        if (error instanceof AuthenticationRequiredError) {
          markSessionExpired(error.message);
          return;
        }
        setListError(
          error instanceof Error && error.message
            ? error.message
            : "Unable to load your saved recipes."
        );
      } finally {
        if (!signal?.aborted) {
          setIsLoadingList(false);
        }
      }
    },
    [markSessionExpired]
  );

  useEffect(() => {
    if (!isAuthenticated) {
      setItems([]);
      setNextCursor(null);
      setSelectedJobId(null);
      setSelectedRecipe(null);
      setConfirmDeleteJobId(null);
      return;
    }

    const controller = new AbortController();
    void loadFirstPage(controller.signal);
    return () => controller.abort();
  }, [isAuthenticated, loadFirstPage]);

  const handleLoadMore = async () => {
    if (!nextCursor || isLoadingMore) return;
    setIsLoadingMore(true);
    setListError(null);
    try {
      const page = await fetchMyRecipes({ limit: 12, cursor: nextCursor });
      setItems((prev) => {
        const seen = new Set(prev.map((entry) => entry.job_id));
        const appended = page.items.filter((entry) => !seen.has(entry.job_id));
        return [...prev, ...appended];
      });
      setNextCursor(page.next_cursor);
    } catch (error) {
      if (error instanceof AuthenticationRequiredError) {
        markSessionExpired(error.message);
        return;
      }
      setListError(
        error instanceof Error && error.message
          ? error.message
          : "Unable to load additional recipes."
      );
    } finally {
      setIsLoadingMore(false);
    }
  };

  const handleOpenRecipe = async (jobId: string) => {
    setSelectedJobId(jobId);
    setSelectedRecipe(null);
    setRecipeError(null);
    setIsLoadingRecipe(true);

    try {
      const fetched = await fetchJobRecipe(jobId);
      setSelectedRecipe(fetched);
      window.setTimeout(() => {
        recipeViewerRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 60);
    } catch (error) {
      if (error instanceof AuthenticationRequiredError) {
        markSessionExpired(error.message);
        return;
      }
      setRecipeError(
        error instanceof Error && error.message
          ? error.message
          : "Unable to load this recipe right now."
      );
    } finally {
      setIsLoadingRecipe(false);
    }
  };

  const handleConfirmDelete = async (jobId: string) => {
    if (deletingJobId) return;
    setDeletingJobId(jobId);
    setDeleteError(null);

    try {
      await deleteMyRecipe(jobId);
      setItems((prev) => prev.filter((item) => item.job_id !== jobId));
      setConfirmDeleteJobId(null);
      if (selectedJobId === jobId) {
        setSelectedJobId(null);
        setSelectedRecipe(null);
        setRecipeError(null);
      }
    } catch (error) {
      if (error instanceof AuthenticationRequiredError) {
        markSessionExpired(error.message);
        return;
      }
      setDeleteError(
        error instanceof Error && error.message
          ? error.message
          : "Unable to delete this recipe right now. Please try again."
      );
    } finally {
      setDeletingJobId(null);
    }
  };

  return (
    <div id="top" className="relative flex min-h-screen flex-col">
      <Navbar />
      <main className="mx-auto w-full max-w-[1160px] flex-1 px-6 pt-14 pb-10">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <div className="mb-1.5 text-[14px] font-semibold tracking-[0.08em] text-[#d6322e] uppercase">
              Recipe Library
            </div>
            <h1 className="font-[family-name:var(--font-display)] text-[clamp(34px,4.5vw,50px)] leading-[1.12] font-normal text-[#1f3a5f]">
              My Recipes
            </h1>
            <p className="mt-2 max-w-[60ch] text-[18px] leading-[1.6] text-[#2d3f55]">
              Revisit structured recipes extracted from your cooking videos, or remove recipes you
              no longer want stored.
            </p>
          </div>

          <Link
            href="/#upload"
            className="inline-flex items-center gap-2 rounded-full border-2 border-[#1f3a5f] bg-[#1f3a5f] px-5 py-2.5 text-[15px] font-semibold text-white no-underline transition-opacity hover:opacity-95"
          >
            + New Recipe Video
          </Link>
        </div>

        <div className="rasoi-shelf-thin mt-8 rounded-full" aria-hidden="true" />

        {authStatus === "loading" ? (
          <div
            role="status"
            aria-live="polite"
            className="mt-10 rounded-[26px] border-[3px] border-[#1f3a5f] bg-[#f4f9fd] p-10 text-center"
          >
            <div className="mx-auto mb-3 grid h-14 w-14 place-items-center rounded-[18px] bg-[#e6f1fa]">
              <span
                className="h-7 w-7 animate-spin rounded-full border-[3px] border-[#1f3a5f] border-t-[#d6322e]"
                aria-hidden="true"
              />
            </div>
            <h2 className="font-[family-name:var(--font-display)] text-[24px] font-normal text-[#1f3a5f]">
              Checking your kitchen session...
            </h2>
            <p className="mt-1 text-[16px] text-[#5a6f86]">
              Verifying Amazon Cognito authentication.
            </p>
          </div>
        ) : !isAuthenticated ? (
          <div className="mt-10 rounded-[26px] border-[3px] border-[#1f3a5f] bg-[#f4f9fd] p-8 text-center">
            <h2 className="font-[family-name:var(--font-display)] text-[26px] font-normal text-[#1f3a5f]">
              Sign in to view your saved recipes
            </h2>
            <p className="mx-auto mt-2 max-w-[52ch] text-[16px] text-[#5a6f86]">
              Your extracted recipes are private to your account. Sign in with Amazon Cognito to
              browse, open, or manage your recipe history.
            </p>

            {authError && (
              <div
                role="alert"
                className="mx-auto mt-4 max-w-lg rounded-xl border-2 border-[#d6322e]/30 bg-[#fdeceb] px-4 py-2.5 text-[14px] text-[#d6322e]"
              >
                {authError}
              </div>
            )}

            <div className="mt-6 flex flex-wrap justify-center gap-3">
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
        ) : (
          <div className="mt-8 space-y-8">
            {listError && (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-3 rounded-[20px] border-2 border-[#d6322e]/40 bg-[#fdeceb] px-5 py-4 text-[15px] text-[#d6322e]"
              >
                <span>{listError}</span>
                <button
                  type="button"
                  onClick={() => {
                    void loadFirstPage();
                  }}
                  className="cursor-pointer rounded-full border-2 border-[#d6322e] bg-[#d6322e] px-4 py-1.5 text-[14px] font-semibold text-white"
                >
                  Retry
                </button>
              </div>
            )}

            {deleteError && (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-3 rounded-[20px] border-2 border-[#d6322e]/40 bg-[#fdeceb] px-5 py-4 text-[15px] text-[#d6322e]"
              >
                <span>{deleteError}</span>
                <button
                  type="button"
                  onClick={() => setDeleteError(null)}
                  className="cursor-pointer rounded-full border border-[#d6322e]/40 bg-white px-3.5 py-1 text-[13px] font-semibold text-[#d6322e]"
                >
                  Dismiss
                </button>
              </div>
            )}

            {isLoadingList ? (
              <div
                role="status"
                aria-live="polite"
                className="rounded-[26px] border-[3px] border-[#1f3a5f] bg-[#f4f9fd] p-10 text-center"
              >
                <div className="mx-auto mb-3 grid h-14 w-14 place-items-center rounded-[18px] bg-[#e6f1fa]">
                  <span
                    className="h-7 w-7 animate-spin rounded-full border-[3px] border-[#1f3a5f] border-t-[#d6322e]"
                    aria-hidden="true"
                  />
                </div>
                <p className="text-[17px] font-medium text-[#1f3a5f]">
                  Loading your saved recipes...
                </p>
              </div>
            ) : items.length === 0 ? (
              <div className="rounded-[26px] border-[3px] border-[#1f3a5f] bg-[#f4f9fd] p-10 text-center">
                <h2 className="font-[family-name:var(--font-display)] text-[26px] font-normal text-[#1f3a5f]">
                  Your recipe book is waiting
                </h2>
                <p className="mx-auto mt-2 max-w-[48ch] text-[16px] text-[#5a6f86]">
                  No completed recipes were found for your account yet. Upload a cooking video in
                  the studio to create your first structured recipe.
                </p>
                <Link
                  href="/#upload"
                  className="mt-5 inline-flex items-center rounded-full border-2 border-[#d6322e] bg-[#d6322e] px-6 py-2.5 text-[16px] font-semibold text-white no-underline transition-opacity hover:opacity-95"
                >
                  Go to Upload Studio
                </Link>
              </div>
            ) : (
              <>
                <div className="grid grid-cols-1 gap-5 md:grid-cols-2 lg:grid-cols-3">
                  {items.map((item) => {
                    const isSelected = selectedJobId === item.job_id;
                    const isConfirmingDelete = confirmDeleteJobId === item.job_id;
                    const isDeleting = deletingJobId === item.job_id;

                    return (
                      <article
                        key={item.job_id}
                        className={`flex flex-col justify-between rounded-[22px] border-[3px] bg-white p-5 transition-colors ${
                          isSelected ? "border-[#d6322e]" : "border-[#1f3a5f]"
                        }`}
                      >
                        <div>
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="rounded-full border border-[#bcd7ee] bg-[#e6f1fa] px-3 py-0.5 text-[12px] font-semibold text-[#1f3a5f]">
                              {formatVerificationLabel(item.verification_status)}
                            </span>
                            <span className="font-[family-name:var(--font-mono)] text-[12px] text-[#5a6f86]">
                              {formatRecipeDate(item.completed_at ?? item.created_at)}
                            </span>
                          </div>

                          <h2 className="mt-3 font-[family-name:var(--font-display)] text-[24px] leading-[1.2] font-normal text-[#1f3a5f]">
                            {item.recipe_title}
                          </h2>
                          <p
                            title={item.filename}
                            className="mt-1 truncate font-[family-name:var(--font-mono)] text-[12px] text-[#5a6f86]"
                          >
                            Source: {item.filename}
                          </p>

                          <div className="mt-3 flex flex-wrap gap-2 text-[13px] font-medium text-[#2d3f55]">
                            {item.ingredient_count !== null && (
                              <span className="rounded-full border border-[#bcd7ee] bg-[#f4f9fd] px-2.5 py-0.5">
                                {item.ingredient_count} ingredients
                              </span>
                            )}
                            {item.step_count !== null && (
                              <span className="rounded-full border border-[#bcd7ee] bg-[#f4f9fd] px-2.5 py-0.5">
                                {item.step_count} steps
                              </span>
                            )}
                          </div>
                        </div>

                        <div className="mt-5 border-t-2 border-[#bcd7ee] pt-4">
                          {isConfirmingDelete ? (
                            <div className="space-y-2.5">
                              <p className="text-[13px] font-semibold text-[#d6322e]">
                                Delete this recipe and its stored video artifacts?
                              </p>
                              <div className="flex flex-wrap gap-2">
                                <button
                                  type="button"
                                  disabled={isDeleting}
                                  onClick={() => {
                                    void handleConfirmDelete(item.job_id);
                                  }}
                                  className="cursor-pointer rounded-full border-2 border-[#d6322e] bg-[#d6322e] px-4 py-1.5 text-[14px] font-semibold text-white disabled:cursor-wait disabled:opacity-60"
                                >
                                  {isDeleting ? "Deleting..." : "Confirm delete"}
                                </button>
                                <button
                                  type="button"
                                  disabled={isDeleting}
                                  onClick={() => setConfirmDeleteJobId(null)}
                                  className="cursor-pointer rounded-full border-2 border-[#1f3a5f] bg-white px-4 py-1.5 text-[14px] font-semibold text-[#1f3a5f] disabled:opacity-50"
                                >
                                  Cancel
                                </button>
                              </div>
                            </div>
                          ) : (
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <button
                                type="button"
                                disabled={isDeleting}
                                onClick={() => {
                                  void handleOpenRecipe(item.job_id);
                                }}
                                className="cursor-pointer rounded-full border-2 border-[#1f3a5f] bg-[#1f3a5f] px-4 py-1.5 text-[14px] font-semibold text-white transition-opacity hover:opacity-95 disabled:opacity-50"
                              >
                                {isSelected && isLoadingRecipe
                                  ? "Loading..."
                                  : isSelected && selectedRecipe
                                    ? "Viewing recipe"
                                    : "Open recipe"}
                              </button>

                              <button
                                type="button"
                                disabled={Boolean(deletingJobId)}
                                onClick={() => {
                                  setDeleteError(null);
                                  setConfirmDeleteJobId(item.job_id);
                                }}
                                className="cursor-pointer rounded-full border-2 border-[#d6322e]/40 bg-[#fdeceb] px-3.5 py-1.5 text-[14px] font-semibold text-[#d6322e] transition-colors hover:border-[#d6322e] disabled:opacity-45"
                              >
                                Delete
                              </button>
                            </div>
                          )}
                        </div>
                      </article>
                    );
                  })}
                </div>

                {nextCursor && (
                  <div className="flex justify-center pt-2">
                    <button
                      type="button"
                      disabled={isLoadingMore}
                      onClick={() => {
                        void handleLoadMore();
                      }}
                      className="cursor-pointer rounded-full border-2 border-[#1f3a5f] bg-white px-6 py-2.5 text-[15px] font-semibold text-[#1f3a5f] transition-colors hover:bg-[#e6f1fa] disabled:cursor-wait disabled:opacity-60"
                    >
                      {isLoadingMore ? "Loading more..." : "Load more recipes"}
                    </button>
                  </div>
                )}
              </>
            )}

            <div ref={recipeViewerRef}>
              {isLoadingRecipe && (
                <div
                  role="status"
                  aria-live="polite"
                  className="mt-4 flex items-center gap-3 rounded-[20px] border-2 border-[#bcd7ee] bg-[#f4f9fd] px-5 py-4 text-[15px] text-[#1f3a5f]"
                >
                  <span
                    className="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-[#d6322e] border-t-transparent"
                    aria-hidden="true"
                  />
                  <span>Loading structured recipe from Amazon S3...</span>
                </div>
              )}

              {recipeError && selectedJobId && (
                <div
                  role="alert"
                  className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-[20px] border-2 border-[#d6322e]/40 bg-[#fdeceb] px-5 py-4 text-[15px] text-[#d6322e]"
                >
                  <span>Unable to open recipe: {recipeError}</span>
                  <button
                    type="button"
                    onClick={() => {
                      void handleOpenRecipe(selectedJobId);
                    }}
                    className="cursor-pointer rounded-full border-2 border-[#d6322e] bg-[#d6322e] px-4 py-1.5 text-[14px] font-semibold text-white"
                  >
                    Retry
                  </button>
                </div>
              )}

              {selectedRecipe && (
                <div>
                  <div className="mb-2 flex justify-end">
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedJobId(null);
                        setSelectedRecipe(null);
                        setRecipeError(null);
                      }}
                      className="cursor-pointer rounded-full border-2 border-[#1f3a5f] bg-white px-4 py-1.5 text-[14px] font-semibold text-[#1f3a5f] hover:bg-[#f4f9fd]"
                    >
                      Close recipe view
                    </button>
                  </div>
                  <StructuredRecipeDisplay recipe={selectedRecipe} />
                </div>
              )}
            </div>
          </div>
        )}
      </main>
      <Footer />
    </div>
  );
}
