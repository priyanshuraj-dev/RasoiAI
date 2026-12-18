import assert from "node:assert/strict";
import test from "node:test";
import { AuthenticationRequiredError } from "./authToken.ts";
import { deleteMyRecipe, fetchMyRecipes } from "./recipesApi.ts";

const mockTokenProvider = async () => "mock-cognito-access-token";

test("fetchMyRecipes attaches Bearer token, passes limit and cursor, and handles HTTP 401", async () => {
  let capturedUrl = "";
  let capturedAuth = "";

  const okFetch: typeof fetch = async (input, init) => {
    capturedUrl = String(input);
    capturedAuth = (init?.headers as Record<string, string>)?.Authorization ?? "";
    return new Response(
      JSON.stringify({
        items: [
          {
            job_id: "job-1",
            recipe_title: "Gajar Ka Halwa",
            filename: "halwa.mp4",
            verification_status: "partially_verified",
            ingredient_count: 6,
            intermediate_mixture_count: 0,
            step_count: 4,
            recipe_s3_key: "processed/job-1/final_recipe.json",
            created_at: "2026-12-18T12:00:00Z",
            completed_at: "2026-12-18T12:04:00Z",
            updated_at: "2026-12-18T12:04:00Z",
          },
        ],
        next_cursor: "signed-cursor-2",
        total_returned: 1,
        evaluated_count: 1,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  const result = await fetchMyRecipes({
    limit: 12,
    cursor: "signed-cursor-1",
    fetchFn: okFetch,
    getToken: mockTokenProvider,
  });

  assert.equal(
    capturedUrl,
    "http://localhost:8000/api/recipes?limit=12&cursor=signed-cursor-1"
  );
  assert.equal(capturedAuth, "Bearer mock-cognito-access-token");
  assert.equal(result.items.length, 1);
  assert.equal(result.items[0]?.recipe_title, "Gajar Ka Halwa");
  assert.equal(result.next_cursor, "signed-cursor-2");

  const unauthFetch: typeof fetch = async () =>
    new Response(JSON.stringify({ detail: "Unauthorized" }), { status: 401 });

  await assert.rejects(
    () => fetchMyRecipes({ fetchFn: unauthFetch, getToken: mockTokenProvider }),
    AuthenticationRequiredError
  );
});

test("deleteMyRecipe sends DELETE with Bearer token and surfaces conflicts or 401", async () => {
  let capturedMethod = "";
  let capturedAuth = "";

  const okFetch: typeof fetch = async (_input, init) => {
    capturedMethod = init?.method ?? "";
    capturedAuth = (init?.headers as Record<string, string>)?.Authorization ?? "";
    return new Response(
      JSON.stringify({
        job_id: "job-1",
        status: "deleted",
        deleted_at: "2026-12-18T12:10:00Z",
        s3_cleanup_status: "completed",
        deleted_s3_objects: 6,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  const deleted = await deleteMyRecipe("job-1", {
    fetchFn: okFetch,
    getToken: mockTokenProvider,
  });
  assert.equal(capturedMethod, "DELETE");
  assert.equal(capturedAuth, "Bearer mock-cognito-access-token");
  assert.equal(deleted.s3_cleanup_status, "completed");
  assert.equal(deleted.deleted_s3_objects, 6);

  const conflictFetch: typeof fetch = async () =>
    new Response(
      JSON.stringify({ detail: "Cannot delete recipe while job is in 'processing' status." }),
      { status: 409 }
    );
  await assert.rejects(
    () => deleteMyRecipe("job-proc", { fetchFn: conflictFetch, getToken: mockTokenProvider }),
    /Cannot delete recipe while job is in 'processing' status/
  );

  const unauthFetch: typeof fetch = async () =>
    new Response(JSON.stringify({ detail: "Unauthorized" }), { status: 401 });
  await assert.rejects(
    () => deleteMyRecipe("job-1", { fetchFn: unauthFetch, getToken: mockTokenProvider }),
    AuthenticationRequiredError
  );
});
