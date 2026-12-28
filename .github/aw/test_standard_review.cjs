"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { completedCopilotReview } = require("./standard_review.cjs");

function fixture() {
  const head = "a".repeat(40);
  return { head, botUserId: 42, reviewsComplete: true, threadsComplete: true, reviewRequested: false,
    threads: [{ isResolved: true }],
    reviews: [{ user: { id: 42, type: "Bot" }, is_copilot_code_review: true, state: "APPROVED",
      commit_id: head, submitted_at: "2026-12-28T00:00:00Z", body: "Ready to approve." }] };
}

test("requires a complete current-head Copilot approval with resolved threads", () => {
  assert.equal(completedCopilotReview(fixture()), true);
  for (const mutate of [
    (f) => { f.reviewsComplete = false; },
    (f) => { f.threadsComplete = false; },
    (f) => { f.reviewRequested = true; },
    (f) => { f.threads[0].isResolved = false; },
    (f) => { f.reviews[0].state = "COMMENTED"; },
    (f) => { f.reviews[0].commit_id = "b".repeat(40); },
    (f) => { f.reviews[0].is_copilot_code_review = false; },
    (f) => { f.reviews[0].user.type = "User"; },
    (f) => { f.reviews[0].user.id = 99; },
    (f) => { f.reviews[0].body = "Copilot could not review any files."; },
    (f) => { f.reviews[0].body = "Copilot reviewed 0 out of 2 changed files."; },
    (f) => { f.reviews[0].body = ""; },
    (f) => { f.reviews[0].submitted_at = null; },
  ]) {
    const f = fixture();
    mutate(f);
    assert.equal(completedCopilotReview(f), false);
  }
});

test("later reviews and ambiguous timestamps cannot reuse an old approval", () => {
  const f = fixture();
  f.reviews.push({ ...f.reviews[0], state: "CHANGES_REQUESTED", submitted_at: "2026-12-28T00:01:00Z" });
  assert.equal(completedCopilotReview(f), false);
  f.reviews[1].submitted_at = f.reviews[0].submitted_at;
  assert.equal(completedCopilotReview(f), false);
  f.reviews[1].state = "DISMISSED";
  f.reviews[1].submitted_at = "2026-12-28T00:01:00Z";
  assert.equal(completedCopilotReview(f), false);
});
