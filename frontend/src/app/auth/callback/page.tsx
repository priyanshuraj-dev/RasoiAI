"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Hub } from "aws-amplify/utils";
import { useAuth } from "@/components/auth/AuthProvider";
import { Navbar } from "@/components/Navbar";
import { Footer } from "@/components/Footer";
import { AndaazLogoSvg } from "@/components/winter/WinterIcons";
import { ensureAmplifyConfigured } from "@/lib/amplifyConfig";

type CallbackPhase = "processing" | "success" | "error";

export default function AuthCallbackPage() {
  const router = useRouter();
  const { refreshAuth, login } = useAuth();
  const [phase, setPhase] = useState<CallbackPhase>("processing");
  const [message, setMessage] = useState<string>(
    "Completing your sign-in with Amazon Cognito..."
  );

  useEffect(() => {
    let active = true;
    const configResult = ensureAmplifyConfigured();

    if (!configResult.configured) {
      setPhase("error");
      setMessage(
        configResult.error ??
          "Cognito authentication environment variables are not configured."
      );
      return;
    }

    const searchParams = new URLSearchParams(window.location.search);
    const oauthError = searchParams.get("error");
    const oauthErrorDesc = searchParams.get("error_description");
    const hasAuthCode = Boolean(searchParams.get("code"));

    if (oauthError) {
      setPhase("error");
      setMessage(
        oauthErrorDesc?.trim() ||
          "Sign-in was cancelled or rejected by Amazon Cognito."
      );
      return;
    }

    const finishSuccess = async () => {
      const signedIn = await refreshAuth();
      if (!active) return false;

      if (signedIn) {
        setPhase("success");
        setMessage("Signed in! Returning you to the winter kitchen studio...");
        router.replace("/");
        return true;
      }
      return false;
    };

    const unsubscribe = Hub.listen("auth", ({ payload }) => {
      if (!active) return;

      if (
        payload.event === "signInWithRedirect" ||
        payload.event === "signedIn"
      ) {
        void finishSuccess();
      } else if (payload.event === "signInWithRedirect_failure") {
        setPhase("error");
        setMessage("Unable to complete Cognito sign-in. Please try again.");
      }
    });

    const verifySession = async () => {
      const alreadySignedIn = await finishSuccess();
      if (alreadySignedIn || !active) return;

      if (!hasAuthCode) {
        setPhase("error");
        setMessage(
          "No authorization code was found in the callback URL. Please start sign-in from Andaaz Se."
        );
      }
    };

    void verifySession();

    const fallbackTimer = window.setTimeout(async () => {
      if (!active) return;
      const ok = await finishSuccess();
      if (!ok && active) {
        setPhase((prev) => {
          if (prev === "processing") {
            setMessage(
              "Sign-in took longer than expected or the authorization link expired. Please try again."
            );
            return "error";
          }
          return prev;
        });
      }
    }, 10000);

    return () => {
      active = false;
      unsubscribe();
      window.clearTimeout(fallbackTimer);
    };
  }, [refreshAuth, router]);

  return (
    <div id="top" className="relative flex min-h-screen flex-col">
      <Navbar />
      <main className="mx-auto flex w-full max-w-[1160px] flex-1 items-center justify-center px-6 py-20">
        <div className="w-full max-w-[540px] overflow-hidden rounded-[26px] border-[3px] border-[#1f3a5f] bg-[#f4f9fd] p-8 text-center">
          <div className="rasoi-shelf-thin -mx-8 -mt-8 mb-6" aria-hidden="true" />

          <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-white shadow-xs">
            <AndaazLogoSvg className="h-11 w-11" />
          </div>

          <p className="text-[14px] font-semibold tracking-[0.08em] text-[#d6322e] uppercase">
            Amazon Cognito Auth
          </p>
          <h1 className="mt-1 font-[family-name:var(--font-display)] text-[32px] leading-[1.15] font-normal text-[#1f3a5f]">
            {phase === "error"
              ? "Sign-in paused"
              : phase === "success"
                ? "Welcome to Andaaz Se"
                : "Signing you in"}
          </h1>

          <p className="mt-3 text-[16px] leading-[1.6] text-[#2d3f55]">{message}</p>

          {phase === "processing" && (
            <div className="mt-6 flex justify-center" role="status" aria-live="polite">
              <span
                className="h-8 w-8 animate-spin rounded-full border-[3px] border-[#1f3a5f] border-t-[#d6322e]"
                aria-hidden="true"
              />
            </div>
          )}

          {phase === "error" && (
            <div className="mt-6 flex flex-wrap justify-center gap-3">
              <button
                type="button"
                onClick={() => {
                  void login();
                }}
                className="cursor-pointer rounded-full border-2 border-[#d6322e] bg-[#d6322e] px-6 py-2.5 text-[16px] font-semibold text-white transition-opacity hover:opacity-95"
              >
                Try sign in again
              </button>
              <Link
                href="/"
                className="inline-flex items-center rounded-full border-2 border-[#1f3a5f] bg-white px-6 py-2.5 text-[16px] font-semibold text-[#1f3a5f] no-underline transition-colors hover:bg-[#e6f1fa]"
              >
                Back to homepage
              </Link>
            </div>
          )}

          {phase === "success" && (
            <div className="mt-6">
              <Link
                href="/"
                className="inline-flex items-center rounded-full border-2 border-[#1f3a5f] bg-[#1f3a5f] px-6 py-2.5 text-[16px] font-semibold text-white no-underline"
              >
                Continue to Recipe Studio
              </Link>
            </div>
          )}
        </div>
      </main>
      <Footer />
    </div>
  );
}
