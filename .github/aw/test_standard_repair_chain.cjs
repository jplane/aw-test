"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { initialRounds, reserveRound, recordPublished } = require("./standard_rounds.cjs");
const { matchesRecordedRepairs } = require("./standard_repair_chain.cjs");

const first = "a".repeat(40), second = "b".repeat(40), third = "c".repeat(40);
const work = (head, fingerprint) => ({
  issue: 7, pullRequest: 19, head, fingerprint: fingerprint.repeat(64), categories: ["review"],
});
const commit = (sha, parent, fingerprint) => ({
  sha, parents: [{ sha: parent }], author: { id: 42, type: "Bot" },
  commit: { message: `Address factory feedback\n\nFactory-Repair: ${fingerprint.repeat(64)}`,
    verification: { verified: true, reason: "valid" } },
});
function fixture() {
  let state = initialRounds(7, 19);
  state = reserveRound(state, work(first, "1")).state;
  state = recordPublished(state, work(first, "1"), second).state;
  state = reserveRound(state, work(second, "2")).state;
  state = recordPublished(state, work(second, "2"), third).state;
  return {
    issue: 7, pullRequest: 19, publicationHead: first, currentHead: third, botUserId: 42, state,
    comparison: { base_commit: { sha: first }, merge_base_commit: { sha: first },
      status: "ahead", total_commits: 2, commits: [commit(second, first, "1"), commit(third, second, "2")] },
  };
}

test("matches every App-authenticated direct commit to a durable repair receipt", () => {
  assert.equal(matchesRecordedRepairs(fixture()), true);
  const f = fixture();
  f.state = reserveRound(f.state, work(first, "3")).state;
  assert.equal(matchesRecordedRepairs(f), true);
  const unchanged = { ...fixture(), state: initialRounds(7, 19), currentHead: first,
    comparison: { base_commit: { sha: first }, merge_base_commit: { sha: first },
      status: "identical", total_commits: 0, commits: [] } };
  assert.equal(matchesRecordedRepairs(unchanged), true);
});

test("rejects unrecorded, altered, unauthenticated and non-linear histories", () => {
  for (const change of [
    (f) => { f.state.rounds[1].publishedHead = undefined; },
    (f) => { f.state.rounds[1].head = first; },
    (f) => { f.state.issue = 8; },
    (f) => { f.comparison.commits[1].author.id = 99; },
    (f) => { f.comparison.commits[1].commit.verification.verified = false; },
    (f) => { f.comparison.commits[1].commit.message = "Unrelated"; },
    (f) => { f.comparison.commits[1].parents.push({ sha: first }); },
    (f) => { f.comparison.merge_base_commit.sha = second; },
    (f) => { f.comparison.total_commits = 3; },
    (f) => { f.currentHead = second; },
  ]) {
    const f = fixture();
    change(f);
    assert.equal(matchesRecordedRepairs(f), false);
  }
});
