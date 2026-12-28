"use strict";

const OID = /^[a-f0-9]{40}$/;
const FINGERPRINT = /^[a-f0-9]{64}$/;
const LIMITS = { ci: 2, review: 5 };

function positive(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function validateCategories(categories) {
  return Array.isArray(categories) && categories.length > 0 &&
    categories.every((item) => typeof item === "string" && Object.hasOwn(LIMITS, item)) &&
    new Set(categories).size === categories.length;
}

function repairMessage(fingerprint) {
  if (typeof fingerprint !== "string" || !FINGERPRINT.test(fingerprint)) {
    throw new Error("Invalid repair fingerprint.");
  }
  return { headline: "Address factory feedback", body: `Factory-Repair: ${fingerprint}` };
}

function matchesRepairMessage(message, fingerprint) {
  const { headline, body } = repairMessage(fingerprint);
  return message === `${headline}\n\n${body}` || message === `${headline}\n\n${body}\n`;
}

function initialRounds(issue, pullRequest) {
  if (!positive(issue) || !positive(pullRequest)) throw new Error("Invalid round identity.");
  return { version: 1, issue, pullRequest, rounds: [] };
}

function validateState(state, issue, pullRequest) {
  if (!state || state.version !== 1 || !positive(issue) || !positive(pullRequest) ||
      state.issue !== issue || state.pullRequest !== pullRequest ||
      !Array.isArray(state.rounds)) {
    throw new Error("Invalid round history.");
  }
  const keys = new Map();
  const publishedHeads = new Set();
  const counts = { ci: 0, review: 0 };
  for (const round of state.rounds) {
    if (!round || typeof round.head !== "string" || !OID.test(round.head) ||
        typeof round.fingerprint !== "string" || !FINGERPRINT.test(round.fingerprint) ||
        !validateCategories(round.categories) ||
        (round.publishedHead !== undefined &&
          (typeof round.publishedHead !== "string" || !OID.test(round.publishedHead) ||
           round.publishedHead === round.head || publishedHeads.has(round.publishedHead)))) {
      throw new Error("Invalid round history.");
    }
    if (round.publishedHead !== undefined) publishedHeads.add(round.publishedHead);
    const key = `${round.head}:${round.fingerprint}`;
    if (keys.has(key)) throw new Error("Duplicate round history.");
    keys.set(key, [...round.categories].sort().join(","));
    for (const category of round.categories) counts[category]++;
  }
  if (Object.keys(LIMITS).some((kind) => counts[kind] > LIMITS[kind])) {
    throw new Error("Round history exceeds repair limits.");
  }
  return { keys, counts };
}

function reserveRound(state, { issue, pullRequest, head, fingerprint, categories }) {
  if (typeof head !== "string" || !OID.test(head) ||
      typeof fingerprint !== "string" || !FINGERPRINT.test(fingerprint) || !validateCategories(categories)) {
    throw new Error("Invalid round reservation.");
  }
  const { keys, counts } = validateState(state, issue, pullRequest);
  const key = `${head}:${fingerprint}`;
  if (keys.has(key)) {
    if (keys.get(key) !== [...categories].sort().join(",")) throw new Error("Ambiguous round fingerprint.");
    return { status: "duplicate", state };
  }
  if (categories.some((kind) => counts[kind] >= LIMITS[kind])) {
    return { status: "exhausted", state };
  }
  return {
    status: "reserved",
    state: { ...state, rounds: [...state.rounds, { head, fingerprint, categories: [...categories].sort() }] },
  };
}

function recordPublished(state, work, publishedHead) {
  if (typeof publishedHead !== "string" || !OID.test(publishedHead) || publishedHead === work?.head) {
    throw new Error("Invalid published repair head.");
  }
  const reservation = reserveRound(state, work);
  if (reservation.status !== "duplicate") throw new Error("Repair was not reserved.");
  const index = state.rounds.findIndex((round) =>
    round.head === work.head && round.fingerprint === work.fingerprint);
  const round = state.rounds[index];
  if (round.publishedHead !== undefined) {
    if (round.publishedHead !== publishedHead) throw new Error("Repair publication conflicts with ledger.");
    return { status: "duplicate", state };
  }
  if (state.rounds.some((item) => item.publishedHead === publishedHead)) {
    throw new Error("Repair head is already recorded.");
  }
  if (state.rounds.some((item) => item.head === round.head && item.publishedHead !== undefined) ||
      state.rounds.slice(index + 1).some((item) => item.publishedHead !== undefined)) {
    throw new Error("Repair publication is out of order.");
  }
  const rounds = state.rounds.slice();
  rounds[index] = { ...round, publishedHead };
  return { status: "recorded", state: { ...state, rounds } };
}

module.exports = { initialRounds, reserveRound, recordPublished, validateState, repairMessage, matchesRepairMessage };
