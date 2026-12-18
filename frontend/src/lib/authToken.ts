import { fetchAuthSession, type AuthSession } from "aws-amplify/auth";
import { ensureAmplifyConfigured } from "./amplifyConfig.ts";

export type CognitoTokenProvider = () => Promise<string>;

export class AuthenticationRequiredError extends Error {
  constructor(
    message = "Your session has expired or is unavailable. Please sign in again."
  ) {
    super(message);
    this.name = "AuthenticationRequiredError";
  }
}

export async function getCognitoAccessToken(options?: {
  fetchSessionFn?: () => Promise<AuthSession>;
  configureFn?: () => { configured: boolean; error: string | null };
}): Promise<string> {
  if (options?.configureFn) {
    const configResult = options.configureFn();
    if (!configResult.configured) {
      throw new AuthenticationRequiredError(
        configResult.error ?? "Amazon Cognito authentication is not configured."
      );
    }
  } else {
    const configResult = ensureAmplifyConfigured();
    if (!configResult.configured) {
      throw new AuthenticationRequiredError(
        configResult.error ?? "Amazon Cognito authentication is not configured."
      );
    }
  }

  const fetchSessionImpl = options?.fetchSessionFn ?? (() => fetchAuthSession());

  let session: AuthSession;
  try {
    session = await fetchSessionImpl();
  } catch (error) {
    if (error instanceof AuthenticationRequiredError) {
      throw error;
    }
    throw new AuthenticationRequiredError(
      "Unable to verify your Amazon Cognito session. Please sign in again."
    );
  }

  const accessToken = session.tokens?.accessToken?.toString().trim() ?? "";
  if (!accessToken) {
    throw new AuthenticationRequiredError(
      "No active Cognito access token was found. Please sign in again."
    );
  }

  return accessToken;
}

export async function resolveAccessToken(
  tokenProvider?: CognitoTokenProvider
): Promise<string> {
  const provider = tokenProvider ?? (() => getCognitoAccessToken());
  const token = (await provider()).trim();
  if (!token) {
    throw new AuthenticationRequiredError();
  }
  return token;
}
