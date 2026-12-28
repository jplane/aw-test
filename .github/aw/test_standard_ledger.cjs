"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { reserveDurably, recordPublishedDurably, recoverPublishedDurably } = require("./standard_ledger.cjs");
const { initialRounds, reserveRound, recordPublished } = require("./standard_rounds.cjs");

const head = "a".repeat(40);
const ledgerHead = "b".repeat(40);
const file = "ledger/issues/7/pr-19.json";
const work = { issue: 7, pullRequest: 19, head, fingerprint: "c".repeat(64), categories: ["ci"] };
const publishedHead = "f".repeat(40);

function fixture(state, options = {}) {
  let writes = 0;
  let input;
  const content = state && Buffer.from(JSON.stringify(state));
  const github = {
    rest: {
      git: {
        async getRef() { return { data: { object: { sha: ledgerHead } } }; },
        async getCommit() { return { data: { tree: { sha: "d".repeat(40) } } }; },
        async getTree() { return { data: { truncated: options.truncated || false,
          tree: state ? [{ path: file, type: "blob", mode: "100644" }] : [] } }; },
      },
      pulls: { async get() { return { data: {
        number: 19, state: "open", user: { id: 42 },
        base: { ref: "main", sha: options.missingBase ? undefined : "1".repeat(40),
          repo: { full_name: "jplane/aw-test" } },
        head: { ref: "factory/issue-7", sha: options.originalHead ? head :
          options.changedHead ? "2".repeat(40) : publishedHead,
          repo: { full_name: "jplane/aw-test" } },
      } }; } },
      repos: { async getContent({ ref, path }) {
        assert.equal(ref, ledgerHead);
        assert.equal(path, file);
        return { data: { type: "file", encoding: "base64", size: content.length,
          content: content.toString("base64") } };
      }, async getCommit() {
        return { data: { sha: publishedHead, author: { id: options.author ?? 42, type: "Bot" },
          commit: { message: `Address factory feedback\n\nFactory-Repair: ${options.wrongFingerprint ? "d".repeat(64) : work.fingerprint}`,
            verification: { verified: !options.unverified, reason: "valid" } },
          parents: [{ sha: options.wrongParent ? "3".repeat(40) : head }] } };
      } },
    },
    async graphql(_query, args) {
      writes++;
      input = args.input;
      if (options.race) throw new Error("expected head changed");
      return { createCommitOnBranch: { commit: { oid: "e".repeat(40) } } };
    },
  };
  return { github, get writes() { return writes; }, get input() { return input; } };
}

test("reserves work against the exact ledger branch head", async () => {
  const f = fixture();
  const result = await reserveDurably({ github: f.github, ...work });
  assert.equal(result.status, "reserved");
  assert.equal(result.ledgerCommit, "e".repeat(40));
  assert.equal(f.input.expectedHeadOid, ledgerHead);
  assert.deepEqual(f.input.branch, {
    repositoryNameWithOwner: "jplane/aw-test", branchName: "factory/automation-ledger",
  });
  assert.equal(f.input.fileChanges.additions[0].path, file);
  assert.deepEqual(JSON.parse(Buffer.from(f.input.fileChanges.additions[0].contents, "base64")), result.state);
});

test("deduplicates persisted work and fails on concurrent updates or missing evidence", async () => {
  const state = reserveRound(initialRounds(7, 19), work).state;
  const f = fixture(state);
  assert.equal((await reserveDurably({ github: f.github, ...work })).status, "duplicate");
  assert.equal(f.writes, 0);
  const raced = fixture(null, { race: true });
  await assert.rejects(reserveDurably({ github: raced.github, ...work }), /expected head changed/);
  const incomplete = fixture(null, { truncated: true });
  await assert.rejects(reserveDurably({ github: incomplete.github, ...work }), /Incomplete/);
  assert.equal(incomplete.writes, 0);
});

test("does not reserve after the persisted budget is exhausted", async () => {
  let state = initialRounds(7, 19);
  state = reserveRound(state, work).state;
  state = reserveRound(state, { ...work, fingerprint: "d".repeat(64) }).state;
  const f = fixture(state);
  assert.equal((await reserveDurably({
    github: f.github, ...work, fingerprint: "e".repeat(64),
  })).status, "exhausted");
  assert.equal(f.writes, 0);
});

test("records only an authenticated direct repair against the exact ledger head", async () => {
  const state = reserveRound(initialRounds(7, 19), work).state;
  const f = fixture(state);
  const result = await recordPublishedDurably({ github: f.github, ...work, publishedHead, botUserId: 42 });
  assert.equal(result.status, "recorded");
  assert.equal(result.state.rounds[0].publishedHead, publishedHead);
  assert.equal(f.input.expectedHeadOid, ledgerHead);
  assert.deepEqual(JSON.parse(Buffer.from(f.input.fileChanges.additions[0].contents, "base64")), result.state);
  const completed = fixture(recordPublished(state, work, publishedHead).state);
  assert.equal((await recordPublishedDurably({
    github: completed.github, ...work, publishedHead, botUserId: 42,
  })).status, "duplicate");
  assert.equal(completed.writes, 0);
});

test("rejects unauthenticated, stale, unreserved and raced repair receipts", async () => {
  const state = reserveRound(initialRounds(7, 19), work).state;
  for (const options of [
    { unverified: true }, { author: 43 }, { wrongParent: true }, { changedHead: true },
    { wrongFingerprint: true }, { missingBase: true },
  ]) {
    const f = fixture(state, options);
    await assert.rejects(recordPublishedDurably({ github: f.github, ...work, publishedHead, botUserId: 42 }));
    assert.equal(f.writes, 0);
  }
  const missing = fixture();
  await assert.rejects(recordPublishedDurably({
    github: missing.github, ...work, publishedHead, botUserId: 42,
  }), /not reserved/);
  const race = fixture(state, { race: true });
  await assert.rejects(recordPublishedDurably({
    github: race.github, ...work, publishedHead, botUserId: 42,
  }), /expected head changed/);
});

test("recovers an interrupted recorded repair only from the matching signed commit", async () => {
  const state = reserveRound(initialRounds(7, 19), work).state;
  const recovered = fixture(state);
  assert.equal((await recoverPublishedDurably({
    github: recovered.github, ...work, botUserId: 42,
  })).status, "recorded");
  const untouched = fixture(state, { originalHead: true });
  assert.equal((await recoverPublishedDurably({
    github: untouched.github, ...work, botUserId: 42,
  })).status, "not_published");
  assert.equal(untouched.writes, 0);
  const unrelated = fixture(state, { wrongFingerprint: true });
  await assert.rejects(recoverPublishedDurably({
    github: unrelated.github, ...work, botUserId: 42,
  }), /authenticated App publication/);
  assert.equal(unrelated.writes, 0);
  const missing = fixture();
  await assert.rejects(recoverPublishedDurably({
    github: missing.github, ...work, botUserId: 42,
  }), /not reserved/);
});
