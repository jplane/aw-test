"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { initialRounds, reserveRound, recordPublished } = require("./standard_rounds.cjs");

const head = "a".repeat(40);
const work = (number, categories) => ({
  issue: 1, pullRequest: 2, head, fingerprint: number.toString(16).padStart(64, "0"), categories,
});

test("deduplicates work and applies distinct CI and review budgets", () => {
  let state = initialRounds(1, 2);
  const first = reserveRound(state, work(1, ["ci", "review"]));
  assert.equal(first.status, "reserved");
  state = first.state;
  assert.equal(reserveRound(state, work(1, ["ci", "review"])).status, "duplicate");
  assert.throws(() => reserveRound(state, work(1, ["ci"])), /Ambiguous/);
  state = reserveRound(state, work(2, ["ci"])).state;
  assert.equal(reserveRound(state, work(3, ["ci"])).status, "exhausted");
  for (let i = 3; i <= 6; i++) {
    const result = reserveRound(state, work(i, ["review"]));
    assert.equal(result.status, "reserved");
    state = result.state;
  }
  assert.equal(reserveRound(state, work(7, ["review"])).status, "exhausted");
  assert.equal(state.rounds.length, 6);
});

test("mixed work is not partially charged when either budget is exhausted", () => {
  let state = initialRounds(1, 2);
  state = reserveRound(state, work(1, ["ci"])).state;
  state = reserveRound(state, work(2, ["ci"])).state;
  const result = reserveRound(state, work(3, ["ci", "review"]));
  assert.equal(result.status, "exhausted");
  assert.equal(result.state, state);
  assert.equal(reserveRound(state, work(4, ["review"])).status, "reserved");
});

test("rejects malformed, cross-PR and duplicate history", () => {
  const state = initialRounds(1, 2);
  assert.throws(() => initialRounds(0, 2));
  assert.throws(() => reserveRound(state, { ...work(1, ["ci"]), pullRequest: 3 }));
  assert.throws(() => reserveRound(state, work(1, ["ci", "ci"])));
  assert.throws(() => reserveRound(state, { ...work(1, ["ci"]), head: "bad" }));
  const round = { head, fingerprint: work(1, ["ci"]).fingerprint, categories: ["ci"] };
  assert.throws(() => reserveRound({ ...state, rounds: [round, round] }, work(2, ["ci"])));
});

test("records an exact reserved publication idempotently and rejects conflicts", () => {
  const state = reserveRound(initialRounds(1, 2), work(1, ["ci"])).state;
  const publishedHead = "b".repeat(40);
  const result = recordPublished(state, work(1, ["ci"]), publishedHead);
  assert.equal(result.status, "recorded");
  assert.equal(result.state.rounds[0].publishedHead, publishedHead);
  assert.equal(state.rounds[0].publishedHead, undefined);
  assert.equal(recordPublished(result.state, work(1, ["ci"]), publishedHead).status, "duplicate");
  assert.throws(() => recordPublished(result.state, work(1, ["ci"]), "c".repeat(40)), /conflicts/);
  assert.throws(() => recordPublished(state, work(2, ["review"]), publishedHead), /not reserved/);
  assert.throws(() => recordPublished(state, work(1, ["ci"]), head), /Invalid/);
  assert.throws(() => reserveRound({
    ...result.state, rounds: [{ ...result.state.rounds[0], publishedHead: "bad" }],
  }, work(2, ["review"])), /Invalid round history/);
});
