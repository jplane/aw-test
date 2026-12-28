"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { reviewEvidence } = require("./standard_review_evidence.cjs");

function fixture() {
  const head = "a".repeat(40), base = "b".repeat(40);
  const state = { head, base, reviews: [{ user: { id: 42, type: "Bot" },
    is_copilot_code_review: true, state: "APPROVED", commit_id: head,
    submitted_at: "2026-12-28T00:00:00Z", body: "Ready to approve." }],
  users: [], pages: [
    { totalCount: 2, nodes: [{ id: "one", isResolved: true }],
      pageInfo: { hasNextPage: true, endCursor: "cursor" } },
    { totalCount: 2, nodes: [{ id: "two", isResolved: true }],
      pageInfo: { hasNextPage: false, endCursor: "end" } },
  ] };
  const listReviews = Symbol("reviews");
  const github = {
    rest: { pulls: { listReviews, async listRequestedReviewers() {
      return { data: { users: state.users, teams: [] } };
    }, async get() { return { data: { state: "open", head: { sha: state.head }, base: { sha: state.base } } }; } } },
    async paginate(method) { assert.equal(method, listReviews); return state.reviews; },
    async graphql(_query, { cursor }) {
      return { repository: { pullRequest: { reviewThreads: state.pages[cursor ? 1 : 0] } } };
    },
  };
  return { state, args: { github, pullRequest: 19, head, base, botUserId: 42 } };
}

test("requires complete paginated thread evidence for the same revision", async () => {
  const f = fixture();
  assert.equal(await reviewEvidence(f.args), true);
  f.state.pages[1].nodes[0].isResolved = false;
  assert.equal(await reviewEvidence(f.args), false);
  f.state.pages[1].nodes[0].isResolved = true;
  f.state.head = "c".repeat(40);
  await assert.rejects(reviewEvidence(f.args), /revision changed/);
});

test("rejects pending review and incomplete or duplicate thread inventories", async () => {
  const pending = fixture();
  pending.state.users.push({ id: 42 });
  assert.equal(await reviewEvidence(pending.args), false);
  const missing = fixture();
  missing.state.pages[1].nodes = [];
  await assert.rejects(reviewEvidence(missing.args), /Incomplete/);
  const duplicate = fixture();
  duplicate.state.pages[1].nodes[0].id = "one";
  await assert.rejects(reviewEvidence(duplicate.args), /Invalid review thread/);
  const changed = fixture();
  changed.state.pages[1].totalCount = 1;
  await assert.rejects(reviewEvidence(changed.args), /changed during evaluation/);
  const looping = fixture();
  let page = 0;
  looping.args.github.graphql = async () => ({ repository: { pullRequest: { reviewThreads: {
    totalCount: 1, nodes: [], pageInfo: { hasNextPage: true, endCursor: String(++page) },
  } } } });
  await assert.rejects(reviewEvidence(looping.args), /pagination exceeded/);
});
