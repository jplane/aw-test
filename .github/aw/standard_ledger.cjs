"use strict";

const { initialRounds, reserveRound, recordPublished, matchesRepairMessage } = require("./standard_rounds.cjs");

const OWNER = "jplane";
const REPO = "aw-test";
const BRANCH = "factory/automation-ledger";
const SHA = /^[a-f0-9]{40}$/;
const MAX_STATE_BYTES = 65536;

function matchesTarget(pr, issue, pullRequest, botUserId) {
  return pr?.number === pullRequest && pr.state === "open" && pr.user?.id === botUserId &&
    pr.base?.ref === "main" && pr.base?.repo?.full_name === `${OWNER}/${REPO}` &&
    SHA.test(pr.base?.sha || "") && SHA.test(pr.head?.sha || "") &&
    pr.head?.ref === `factory/issue-${issue}` && pr.head?.repo?.full_name === `${OWNER}/${REPO}`;
}

async function loadLedger({ github, issue, pullRequest }) {
  const empty = initialRounds(issue, pullRequest);
  const file = `ledger/issues/${issue}/pr-${pullRequest}.json`;
  const { data: ref } = await github.rest.git.getRef({ owner: OWNER, repo: REPO, ref: `heads/${BRANCH}` });
  const ledgerHead = ref.object?.sha;
  if (typeof ledgerHead !== "string" || !SHA.test(ledgerHead)) throw new Error("Missing ledger head.");
  const { data: commit } = await github.rest.git.getCommit({ owner: OWNER, repo: REPO, commit_sha: ledgerHead });
  if (!SHA.test(commit.tree?.sha || "")) throw new Error("Missing ledger tree.");
  const { data: tree } = await github.rest.git.getTree({
    owner: OWNER, repo: REPO, tree_sha: commit.tree.sha, recursive: "1",
  });
  if (tree.truncated !== false || !Array.isArray(tree.tree)) throw new Error("Incomplete ledger tree.");
  const entries = new Map(tree.tree.map((entry) => [entry.path, entry]));
  const parts = file.split("/");
  for (let i = 1; i < parts.length; i++) {
    const parent = entries.get(parts.slice(0, i).join("/"));
    if (parent && (parent.type !== "tree" || parent.mode !== "040000")) {
      throw new Error("Invalid ledger directory.");
    }
  }
  let state = empty;
  const existing = entries.get(file);
  if (existing) {
    if (existing.type !== "blob" || existing.mode !== "100644") throw new Error("Invalid ledger file.");
    const { data } = await github.rest.repos.getContent({
      owner: OWNER, repo: REPO, path: file, ref: ledgerHead,
    });
    if (data.type !== "file" || data.encoding !== "base64" ||
        typeof data.content !== "string" || !Number.isSafeInteger(data.size) ||
        data.size < 0 || data.size > MAX_STATE_BYTES) throw new Error("Invalid ledger content.");
    const encoded = data.content.replace(/\s/g, "");
    const bytes = Buffer.from(encoded, "base64");
    if (bytes.length !== data.size || bytes.toString("base64") !== encoded) {
      throw new Error("Invalid ledger encoding.");
    }
    state = JSON.parse(bytes.toString("utf8"));
  }
  return { state, file, ledgerHead };
}

async function saveLedger({ github, issue, file, ledgerHead, state, headline }) {
  const content = Buffer.from(`${JSON.stringify(state)}\n`, "utf8");
  if (content.length > MAX_STATE_BYTES) throw new Error("Ledger is too large.");
  const result = await github.graphql(
    `mutation($input: CreateCommitOnBranchInput!) {
      createCommitOnBranch(input: $input) { commit { oid } }
    }`,
    { input: {
      branch: { repositoryNameWithOwner: `${OWNER}/${REPO}`, branchName: BRANCH },
      expectedHeadOid: ledgerHead,
      message: { headline },
      fileChanges: { additions: [{ path: file, contents: content.toString("base64") }] },
    } },
  );
  const oid = result?.createCommitOnBranch?.commit?.oid;
  if (typeof oid !== "string" || !SHA.test(oid)) throw new Error("Missing ledger commit receipt.");
  return oid;
}

async function reserveDurably({ github, issue, pullRequest, head, fingerprint, categories }) {
  const ledger = await loadLedger({ github, issue, pullRequest });
  const reservation = reserveRound(ledger.state, { issue, pullRequest, head, fingerprint, categories });
  if (reservation.status !== "reserved") return reservation;
  const ledgerCommit = await saveLedger({
    github, issue, ...ledger, state: reservation.state,
    headline: `Reserve factory repair round for issue ${issue}`,
  });
  return { ...reservation, ledgerCommit };
}

async function recordPublishedDurably({
  github, issue, pullRequest, head, fingerprint, categories, publishedHead, botUserId,
}) {
  if (!Number.isSafeInteger(botUserId) || botUserId < 1 ||
      typeof publishedHead !== "string" || !SHA.test(publishedHead)) {
    throw new Error("Invalid repair publication identity.");
  }
  const ledger = await loadLedger({ github, issue, pullRequest });
  const publication = recordPublished(ledger.state, { issue, pullRequest, head, fingerprint, categories }, publishedHead);
  const repo = { owner: OWNER, repo: REPO };
  const { data: pr } = await github.rest.pulls.get({ ...repo, pull_number: pullRequest });
  if (!matchesTarget(pr, issue, pullRequest, botUserId) || pr.head?.sha !== publishedHead) {
    throw new Error("Repair publication target changed.");
  }
  const { data: commit } = await github.rest.repos.getCommit({ ...repo, ref: publishedHead });
  if (commit.sha !== publishedHead || commit.author?.id !== botUserId ||
      commit.author?.type !== "Bot" || commit.commit?.verification?.verified !== true ||
      commit.commit?.verification?.reason !== "valid" ||
      !matchesRepairMessage(commit.commit?.message, fingerprint) ||
      !Array.isArray(commit.parents) || commit.parents.length !== 1 || commit.parents[0].sha !== head) {
    throw new Error("Repair commit is not an authenticated App publication.");
  }
  const { data: latest } = await github.rest.pulls.get({ ...repo, pull_number: pullRequest });
  if (latest.state !== "open" || latest.head?.sha !== publishedHead ||
      latest.base?.sha !== pr.base?.sha) throw new Error("Repair target changed during evaluation.");
  if (publication.status !== "recorded") return publication;
  const ledgerCommit = await saveLedger({
    github, issue, ...ledger, state: publication.state,
    headline: `Record factory repair for issue ${issue}`,
  });
  return { ...publication, ledgerCommit };
}

async function recoverPublishedDurably({ github, issue, pullRequest, head, fingerprint, categories, botUserId }) {
  if (!Number.isSafeInteger(botUserId) || botUserId < 1) throw new Error("Invalid repair publication identity.");
  const ledger = await loadLedger({ github, issue, pullRequest });
  if (reserveRound(ledger.state, { issue, pullRequest, head, fingerprint, categories }).status !== "duplicate") {
    throw new Error("Repair was not reserved.");
  }
  const { data: pr } = await github.rest.pulls.get({ owner: OWNER, repo: REPO, pull_number: pullRequest });
  if (!matchesTarget(pr, issue, pullRequest, botUserId) || !SHA.test(pr.head?.sha || "")) {
    throw new Error("Repair publication target changed.");
  }
  if (pr.head.sha === head) {
    const round = ledger.state.rounds.find((item) => item.head === head && item.fingerprint === fingerprint);
    if (round.publishedHead !== undefined) throw new Error("Recorded repair head is no longer current.");
    return { status: "not_published" };
  }
  return recordPublishedDurably({
    github, issue, pullRequest, head, fingerprint, categories, botUserId, publishedHead: pr.head.sha,
  });
}

module.exports = { reserveDurably, recordPublishedDurably, recoverPublishedDurably };
