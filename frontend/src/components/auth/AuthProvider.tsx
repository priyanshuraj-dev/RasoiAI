"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  fetchAuthSession,
  fetchUserAttributes,
  getCurrentUser,
  signInWithRedirect,
  signOut,
} from "aws-amplify/auth";
import { Hub } from "aws-amplify/utils";
import {
  dispatchCognitoAuthRedirect,
  ensureAmplifyConfigured,
  resolveAuthenticatedEmail,
  type CognitoAuthMode,
} from "@/lib/amplifyConfig";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

export interface AuthenticatedUser {
  username: string;
  email: string | null;
}

export interface AuthContextValue {
  status: AuthStatus;
  user: AuthenticatedUser | null;
  isConfigured: boolean;
  authError: string | null;
  login: () => Promise<void>;
  signup: () => Promise<void>;
  logout: () => Promise<void>;
  refreshAuth: () => Promise<boolean>;
  markSessionExpired: (message?: string) => void;
  clearAuthError: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function extractErrorName(err: unknown): string {
  if (err && typeof err === "object" && "name" in err) {
    return String((err as { name?: unknown }).name ?? "");
  }
  return "";
}

function extractSafeErrorMessage(err: unknown, fallback: string): string {
  const name = extractErrorName(err);
  if (name === "UserAlreadyAuthenticatedException") {
    return "You are already signed in.";
  }
  if (name === "OAuthSignInException") {
    return "Cognito sign-in could not be started. Check your Cognito redirect settings.";
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<AuthenticatedUser | null>(null);
  const [isConfigured, setIsConfigured] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);

  const refreshAuth = useCallback(async (): Promise<boolean> => {
    const configResult = ensureAmplifyConfigured();
    setIsConfigured(configResult.configured);

    if (!configResult.configured) {
      setUser(null);
      setStatus("unauthenticated");
      setAuthError(configResult.error);
      return false;
    }

    try {
      const currentUser = await getCurrentUser();
      let attributesEmail: unknown;
      let idTokenEmail: unknown;

      try {
        const attributes = await fetchUserAttributes();
        attributesEmail = attributes.email;
      } catch {
        // fetchUserAttributes calls Cognito GetUser, which requires aws.cognito.signin.user.admin scope
        attributesEmail = undefined;
      }

      if (!resolveAuthenticatedEmail({ attributesEmail })) {
        try {
          const session = await fetchAuthSession();
          idTokenEmail = session.tokens?.idToken?.payload?.email;
        } catch {
          idTokenEmail = undefined;
        }
      }

      const email = resolveAuthenticatedEmail({
        attributesEmail,
        idTokenEmail,
      });

      setUser({
        username: currentUser.username,
        email,
      });
      setStatus("authenticated");
      setAuthError(null);
      return true;
    } catch {
      setUser(null);
      setStatus("unauthenticated");
      return false;
    }
  }, []);

  useEffect(() => {
    let active = true;

    const init = async () => {
      const configResult = ensureAmplifyConfigured();
      if (!active) return;

      setIsConfigured(configResult.configured);
      if (!configResult.configured) {
        setAuthError(configResult.error);
        setStatus("unauthenticated");
        return;
      }

      await refreshAuth();
    };

    void init();

    const unsubscribe = Hub.listen("auth", ({ payload }) => {
      if (!active) return;

      switch (payload.event) {
        case "signedIn":
        case "signInWithRedirect":
          void refreshAuth();
          break;
        case "signedOut":
          setUser(null);
          setStatus("unauthenticated");
          setAuthError(null);
          break;
        case "signInWithRedirect_failure":
          setUser(null);
          setStatus("unauthenticated");
          setAuthError("Sign-in with Amazon Cognito failed. Please try again.");
          break;
        case "tokenRefresh_failure":
          setUser(null);
          setStatus("unauthenticated");
          setAuthError("Your session expired. Please sign in again.");
          break;
      }
    });

    return () => {
      active = false;
      unsubscribe();
    };
  }, [refreshAuth]);

  const startHostedUiAuth = useCallback(
    async (mode: CognitoAuthMode) => {
      const configResult = ensureAmplifyConfigured();
      setIsConfigured(configResult.configured);

      if (!configResult.configured) {
        setAuthError(configResult.error);
        return;
      }

      setAuthError(null);
      try {
        await dispatchCognitoAuthRedirect(mode, signInWithRedirect);
      } catch (err) {
        if (extractErrorName(err) === "UserAlreadyAuthenticatedException") {
          await refreshAuth();
          return;
        }
        setAuthError(
          extractSafeErrorMessage(
            err,
            mode === "signup"
              ? "Unable to open Cognito sign-up."
              : "Unable to open Cognito sign-in."
          )
        );
      }
    },
    [refreshAuth]
  );

  const login = useCallback(async () => {
    await startHostedUiAuth("login");
  }, [startHostedUiAuth]);

  const signup = useCallback(async () => {
    await startHostedUiAuth("signup");
  }, [startHostedUiAuth]);

  const logout = useCallback(async () => {
    const configResult = ensureAmplifyConfigured();
    if (!configResult.configured) {
      setUser(null);
      setStatus("unauthenticated");
      return;
    }

    setAuthError(null);
    try {
      await signOut();
      setUser(null);
      setStatus("unauthenticated");
    } catch (err) {
      setAuthError(extractSafeErrorMessage(err, "Unable to sign out cleanly. Please try again."));
    }
  }, []);

  const markSessionExpired = useCallback((message?: string) => {
    setUser(null);
    setStatus("unauthenticated");
    setAuthError(
      message ?? "Your session expired or is unauthorized. Please sign in again."
    );
  }, []);

  const clearAuthError = useCallback(() => {
    setAuthError(null);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      isConfigured,
      authError,
      login,
      signup,
      logout,
      refreshAuth,
      markSessionExpired,
      clearAuthError,
    }),
    [
      status,
      user,
      isConfigured,
      authError,
      login,
      signup,
      logout,
      refreshAuth,
      markSessionExpired,
      clearAuthError,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider.");
  }
  return ctx;
}
