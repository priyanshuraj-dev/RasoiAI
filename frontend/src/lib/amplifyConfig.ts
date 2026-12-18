import { Amplify, type ResourcesConfig } from "aws-amplify";
import type { SignInWithRedirectInput } from "aws-amplify/auth";
import "aws-amplify/auth/enable-oauth-listener";

export type CognitoAuthMode = "login" | "signup";
export type CognitoAuthSessionOpener = NonNullable<
  NonNullable<SignInWithRedirectInput["options"]>["authSessionOpener"]
>;

export interface CognitoEnvValues {
  userPoolId?: string;
  userPoolClientId?: string;
  domain?: string;
  redirectSignIn?: string;
  redirectSignOut?: string;
}

export function normalizeCognitoDomain(rawDomain: string): string {
  return rawDomain.trim().replace(/^https?:\/\//i, "").replace(/\/+$/, "");
}

function parseRedirectList(rawValue: string): string[] {
  return rawValue
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean);
}

export function readCognitoEnv(): CognitoEnvValues {
  return {
    userPoolId: process.env.NEXT_PUBLIC_COGNITO_USER_POOL_ID,
    userPoolClientId: process.env.NEXT_PUBLIC_COGNITO_CLIENT_ID,
    domain: process.env.NEXT_PUBLIC_COGNITO_DOMAIN,
    redirectSignIn: process.env.NEXT_PUBLIC_COGNITO_REDIRECT_SIGN_IN,
    redirectSignOut: process.env.NEXT_PUBLIC_COGNITO_REDIRECT_SIGN_OUT,
  };
}

export function buildAmplifyAuthConfig(
  env: CognitoEnvValues
): { config: ResourcesConfig | null; missingVars: string[] } {
  const missingVars: string[] = [];

  const userPoolId = env.userPoolId?.trim() ?? "";
  const userPoolClientId = env.userPoolClientId?.trim() ?? "";
  const domain = normalizeCognitoDomain(env.domain ?? "");
  const redirectSignIn = parseRedirectList(env.redirectSignIn ?? "");
  const redirectSignOut = parseRedirectList(env.redirectSignOut ?? "");

  if (!userPoolId) missingVars.push("NEXT_PUBLIC_COGNITO_USER_POOL_ID");
  if (!userPoolClientId) missingVars.push("NEXT_PUBLIC_COGNITO_CLIENT_ID");
  if (!domain) missingVars.push("NEXT_PUBLIC_COGNITO_DOMAIN");
  if (redirectSignIn.length === 0) missingVars.push("NEXT_PUBLIC_COGNITO_REDIRECT_SIGN_IN");
  if (redirectSignOut.length === 0) missingVars.push("NEXT_PUBLIC_COGNITO_REDIRECT_SIGN_OUT");

  if (missingVars.length > 0) {
    return { config: null, missingVars };
  }

  return {
    missingVars: [],
    config: {
      Auth: {
        Cognito: {
          userPoolId,
          userPoolClientId,
          loginWith: {
            oauth: {
              domain,
              scopes: ["openid", "email", "profile"],
              redirectSignIn,
              redirectSignOut,
              responseType: "code",
            },
          },
        },
      },
    },
  };
}

let isConfigured = false;
let lastConfigError: string | null = null;

export function ensureAmplifyConfigured(): {
  configured: boolean;
  error: string | null;
} {
  if (isConfigured) {
    return { configured: true, error: null };
  }

  const { config, missingVars } = buildAmplifyAuthConfig(readCognitoEnv());
  if (!config) {
    lastConfigError = `Missing Cognito configuration: ${missingVars.join(", ")}`;
    return { configured: false, error: lastConfigError };
  }

  Amplify.configure(config);
  isConfigured = true;
  lastConfigError = null;
  return { configured: true, error: null };
}

export function buildCognitoSignupUrl(authorizeUrl: string): string {
  const parsed = new URL(authorizeUrl);
  if (parsed.protocol === "http:") {
    parsed.protocol = "https:";
  } else if (parsed.protocol !== "https:") {
    throw new Error("Unsupported Cognito authorization URL protocol.");
  }

  const requiredParams = ["client_id", "redirect_uri", "state", "code_challenge"];
  for (const param of requiredParams) {
    if (!parsed.searchParams.get(param)) {
      throw new Error(`Missing required OAuth/PKCE parameter: ${param}`);
    }
  }
  if (parsed.searchParams.get("response_type") !== "code") {
    throw new Error("Cognito signup requires Authorization Code flow (response_type=code).");
  }

  parsed.pathname = "/signup";
  return parsed.toString();
}

function navigateBrowserToUrl(url: string): void {
  if (typeof window === "undefined" || !window.location) {
    return;
  }
  window.location.href = url;
}

export function createCognitoSignupOpener(
  navigate: (url: string) => void = navigateBrowserToUrl
): CognitoAuthSessionOpener {
  return async (authorizeUrl: string) => {
    const signupUrl = buildCognitoSignupUrl(authorizeUrl);
    navigate(signupUrl);
  };
}

export async function dispatchCognitoAuthRedirect(
  mode: CognitoAuthMode,
  redirectFn: (input?: SignInWithRedirectInput) => Promise<void>,
  navigate?: (url: string) => void
): Promise<void> {
  if (mode === "signup") {
    await redirectFn({
      options: {
        authSessionOpener: createCognitoSignupOpener(navigate),
      },
    });
    return;
  }

  await redirectFn();
}

const BASIC_EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function normalizeEmailAddress(candidate: unknown): string | null {
  if (typeof candidate !== "string") {
    return null;
  }
  const trimmed = candidate.trim();
  if (!trimmed || !BASIC_EMAIL_PATTERN.test(trimmed)) {
    return null;
  }
  return trimmed;
}

export function resolveAuthenticatedEmail(sources: {
  attributesEmail?: unknown;
  idTokenEmail?: unknown;
}): string | null {
  return (
    normalizeEmailAddress(sources.attributesEmail) ??
    normalizeEmailAddress(sources.idTokenEmail)
  );
}

export function formatNavbarIdentity(email: string | null | undefined): string {
  return normalizeEmailAddress(email) ?? "Signed in";
}
