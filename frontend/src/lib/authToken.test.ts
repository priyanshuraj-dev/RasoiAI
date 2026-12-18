import assert from "node:assert/strict";
import test from "node:test";
import {
  AuthenticationRequiredError,
  getCognitoAccessToken,
  resolveAccessToken,
} from "./authToken.ts";

test("getCognitoAccessToken extracts access token in memory from fetchAuthSession", async () => {
  const token = await getCognitoAccessToken({
    configureFn: () => ({ configured: true, error: null }),
    fetchSessionFn: async () => ({
      tokens: {
        accessToken: {
          payload: { sub: "user-123" },
          toString: () => "eyJhbGciOiJSUzI1NiJ9.payload.sig",
        },
      },
    }),
  });

  assert.equal(token, "eyJhbGciOiJSUzI1NiJ9.payload.sig");
});

test("getCognitoAccessToken throws AuthenticationRequiredError when missing, unconfigured, or session fails", async () => {
  await assert.rejects(
    () =>
      getCognitoAccessToken({
        configureFn: () => ({ configured: false, error: "Missing Cognito config" }),
      }),
    AuthenticationRequiredError
  );

  await assert.rejects(
    () =>
      getCognitoAccessToken({
        configureFn: () => ({ configured: true, error: null }),
        fetchSessionFn: async () => ({ tokens: undefined }),
      }),
    AuthenticationRequiredError
  );

  await assert.rejects(
    () =>
      getCognitoAccessToken({
        configureFn: () => ({ configured: true, error: null }),
        fetchSessionFn: async () => {
          throw new Error("Network failure");
        },
      }),
    AuthenticationRequiredError
  );

  await assert.rejects(() => resolveAccessToken(async () => "   "), AuthenticationRequiredError);
});
