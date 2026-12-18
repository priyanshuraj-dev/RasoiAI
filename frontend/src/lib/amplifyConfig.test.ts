import assert from "node:assert/strict";
import test from "node:test";
import type { SignInWithRedirectInput } from "aws-amplify/auth";
import {
  buildAmplifyAuthConfig,
  buildCognitoSignupUrl,
  createCognitoSignupOpener,
  dispatchCognitoAuthRedirect,
  formatNavbarIdentity,
  normalizeCognitoDomain,
  normalizeEmailAddress,
  resolveAuthenticatedEmail,
} from "./amplifyConfig.ts";

test("normalizeCognitoDomain strips protocol and trailing slashes for Amplify v6", () => {
  assert.equal(
    normalizeCognitoDomain("https://ap-south-1fvnuvyi4m.auth.ap-south-1.amazoncognito.com/"),
    "ap-south-1fvnuvyi4m.auth.ap-south-1.amazoncognito.com"
  );
  assert.equal(
    normalizeCognitoDomain("  ap-south-1fvnuvyi4m.auth.ap-south-1.amazoncognito.com  "),
    "ap-south-1fvnuvyi4m.auth.ap-south-1.amazoncognito.com"
  );
});

test("buildAmplifyAuthConfig builds authorization code OAuth config from env values", () => {
  const result = buildAmplifyAuthConfig({
    userPoolId: "ap-south-1_ExamplePool",
    userPoolClientId: "exampleclientid123",
    domain: "https://example.auth.ap-south-1.amazoncognito.com",
    redirectSignIn: "http://localhost:3000/auth/callback",
    redirectSignOut: "http://localhost:3000/",
  });

  assert.deepEqual(result.missingVars, []);
  assert.ok(result.config);
  const cognito = result.config.Auth?.Cognito;
  assert.equal(cognito?.userPoolId, "ap-south-1_ExamplePool");
  assert.equal(cognito?.userPoolClientId, "exampleclientid123");
  assert.deepEqual(cognito?.loginWith?.oauth, {
    domain: "example.auth.ap-south-1.amazoncognito.com",
    scopes: ["openid", "email", "profile"],
    redirectSignIn: ["http://localhost:3000/auth/callback"],
    redirectSignOut: ["http://localhost:3000/"],
    responseType: "code",
  });
});

test("buildAmplifyAuthConfig reports missing environment variables without fallbacks", () => {
  const result = buildAmplifyAuthConfig({
    userPoolId: "ap-south-1_ExamplePool",
    userPoolClientId: "",
  });

  assert.equal(result.config, null);
  assert.deepEqual(result.missingVars, [
    "NEXT_PUBLIC_COGNITO_CLIENT_ID",
    "NEXT_PUBLIC_COGNITO_DOMAIN",
    "NEXT_PUBLIC_COGNITO_REDIRECT_SIGN_IN",
    "NEXT_PUBLIC_COGNITO_REDIRECT_SIGN_OUT",
  ]);
});

test("buildCognitoSignupUrl switches /oauth2/authorize to /signup while preserving OAuth & PKCE params", () => {
  const authorizeUrl =
    "https://example.auth.ap-south-1.amazoncognito.com/oauth2/authorize" +
    "?redirect_uri=http%3A%2F%2Flocalhost%3A3000%2Fauth%2Fcallback" +
    "&response_type=code" +
    "&client_id=exampleclientid123" +
    "&identity_provider=COGNITO" +
    "&scope=openid+email+profile" +
    "&state=randomstate123" +
    "&code_challenge=challengeabc" +
    "&code_challenge_method=S256";

  const signupUrl = buildCognitoSignupUrl(authorizeUrl);
  const parsed = new URL(signupUrl);

  assert.equal(parsed.origin, "https://example.auth.ap-south-1.amazoncognito.com");
  assert.equal(parsed.pathname, "/signup");
  assert.equal(parsed.searchParams.get("client_id"), "exampleclientid123");
  assert.equal(parsed.searchParams.get("redirect_uri"), "http://localhost:3000/auth/callback");
  assert.equal(parsed.searchParams.get("response_type"), "code");
  assert.equal(parsed.searchParams.get("identity_provider"), "COGNITO");
  assert.equal(parsed.searchParams.get("scope"), "openid email profile");
  assert.equal(parsed.searchParams.get("state"), "randomstate123");
  assert.equal(parsed.searchParams.get("code_challenge"), "challengeabc");
  assert.equal(parsed.searchParams.get("code_challenge_method"), "S256");
});

test("buildCognitoSignupUrl rejects authorize URLs missing state or PKCE challenge", () => {
  assert.throws(
    () =>
      buildCognitoSignupUrl(
        "https://example.auth.ap-south-1.amazoncognito.com/oauth2/authorize?client_id=abc&redirect_uri=http://localhost:3000/auth/callback&response_type=code&state=s1"
      ),
    /code_challenge/
  );
  assert.throws(
    () =>
      buildCognitoSignupUrl(
        "https://example.auth.ap-south-1.amazoncognito.com/oauth2/authorize?client_id=abc&redirect_uri=http://localhost:3000/auth/callback&response_type=token&state=s1&code_challenge=c1"
      ),
    /response_type=code/
  );
});

test("dispatchCognitoAuthRedirect keeps default Hosted UI login and opens /signup for signup with Amplify PKCE params", async () => {
  const loginCalls: Array<SignInWithRedirectInput | undefined> = [];
  await dispatchCognitoAuthRedirect("login", async (input) => {
    loginCalls.push(input);
  });
  assert.equal(loginCalls.length, 1);
  assert.equal(loginCalls[0], undefined);

  const navigatedUrls: string[] = [];
  const sampleAuthorizeUrl =
    "https://example.auth.ap-south-1.amazoncognito.com/oauth2/authorize" +
    "?redirect_uri=http%3A%2F%2Flocalhost%3A3000%2Fauth%2Fcallback" +
    "&response_type=code" +
    "&client_id=exampleclientid123" +
    "&identity_provider=COGNITO" +
    "&scope=openid+email+profile" +
    "&state=amplifystate" +
    "&code_challenge=amplifypkce" +
    "&code_challenge_method=S256";

  await dispatchCognitoAuthRedirect(
    "signup",
    async (input) => {
      assert.ok(input?.options?.authSessionOpener);
      await input.options.authSessionOpener(
        sampleAuthorizeUrl,
        ["http://localhost:3000/auth/callback"],
        false
      );
    },
    (url) => {
      navigatedUrls.push(url);
    }
  );

  assert.equal(navigatedUrls.length, 1);
  const parsedSignup = new URL(navigatedUrls[0]);
  assert.equal(parsedSignup.pathname, "/signup");
  assert.equal(parsedSignup.searchParams.get("state"), "amplifystate");
  assert.equal(parsedSignup.searchParams.get("code_challenge"), "amplifypkce");
  assert.equal(parsedSignup.searchParams.get("code_challenge_method"), "S256");

  // Direct opener smoke check
  const directUrls: string[] = [];
  const opener = createCognitoSignupOpener((url) => directUrls.push(url));
  const result = await opener(sampleAuthorizeUrl, ["http://localhost:3000/auth/callback"]);
  assert.equal(result, undefined);
  assert.equal(new URL(directUrls[0]).pathname, "/signup");
});

test("resolveAuthenticatedEmail prefers fetchUserAttributes email, falls back to ID token email, and rejects UUIDs", () => {
  assert.equal(
    resolveAuthenticatedEmail({
      attributesEmail: "  cook@andaazse.in ",
      idTokenEmail: "other@andaazse.in",
    }),
    "cook@andaazse.in"
  );

  assert.equal(
    resolveAuthenticatedEmail({
      attributesEmail: undefined,
      idTokenEmail: "chef@andaazse.in",
    }),
    "chef@andaazse.in"
  );

  // Reject Cognito UUID/sub values even if passed unexpectedly
  assert.equal(
    normalizeEmailAddress("41c38d4a-00b1-70f1-3c9a-9f8e7d6c5b4a"),
    null
  );
  assert.equal(
    resolveAuthenticatedEmail({
      attributesEmail: "41c38d4a-00b1-70f1-3c9a-9f8e7d6c5b4a",
      idTokenEmail: "not-an-email",
    }),
    null
  );
});

test("formatNavbarIdentity returns email when present and neutral Signed in when missing", () => {
  assert.equal(formatNavbarIdentity("dadi@rasoi.in"), "dadi@rasoi.in");
  assert.equal(formatNavbarIdentity(null), "Signed in");
  assert.equal(formatNavbarIdentity(undefined), "Signed in");
  assert.equal(
    formatNavbarIdentity("41c38d4a-00b1-70f1-3c9a-9f8e7d6c5b4a"),
    "Signed in"
  );
});
