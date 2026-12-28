"use strict";

const { standardPath } = require("./standard_scope.cjs");
const { repairMessage } = require("./standard_rounds.cjs");

const MAX_FILES = 100;
const MAX_BYTES = 4 * 1024 * 1024;
const OID = /^[0-9a-f]{40}$/;

function validateChanges(changes, policy) {
  if (!changes || !Array.isArray(changes.additions) || !Array.isArray(changes.deletions) ||
      changes.additions.length + changes.deletions.length < 1 ||
      changes.additions.length + changes.deletions.length > MAX_FILES) {
    throw new Error("Invalid patch file count.");
  }
  const seen = new Set();
  let bytes = 0;
  for (const [kind, entries] of Object.entries({
    additions: changes.additions, deletions: changes.deletions,
  })) {
    for (const entry of entries) {
      if (!entry || !standardPath(entry.path, policy) || seen.has(entry.path)) {
        throw new Error("Patch contains a duplicate or out-of-scope path.");
      }
      seen.add(entry.path);
      if (kind === "additions") {
        if (typeof entry.contents !== "string" ||
            entry.contents.length > Math.ceil(MAX_BYTES / 3) * 4 ||
            entry.contents.length % 4 !== 0 || /[^A-Za-z0-9+/=]/.test(entry.contents)) {
          throw new Error("Patch content must be canonical base64.");
        }
        const content = Buffer.from(entry.contents, "base64");
        if (content.toString("base64") !== entry.contents) throw new Error("Noncanonical base64 content.");
        bytes += content.length;
        if (bytes > MAX_BYTES) throw new Error("Patch exceeds the size limit.");
      }
    }
  }
  if (bytes > MAX_BYTES) throw new Error("Patch exceeds the size limit.");
  return {
    additions: changes.additions.map(({ path, contents }) => ({ path, contents })),
    deletions: changes.deletions.map(({ path }) => ({ path })),
  };
}

async function publishStandardPatch({ github, issueNumber, expectedHead, fingerprint, changes, policy, assertEligible }) {
  if (!Number.isSafeInteger(issueNumber) || issueNumber < 1 ||
      typeof expectedHead !== "string" || !OID.test(expectedHead) ||
      typeof assertEligible !== "function") {
    throw new Error("Missing trusted publication target.");
  }
  const message = repairMessage(fingerprint);
  const fileChanges = validateChanges(changes, policy);
  await assertEligible();
  const { data: commit } = await github.rest.git.getCommit({
    owner: "jplane", repo: "aw-test", commit_sha: expectedHead,
  });
  if (!OID.test(commit?.tree?.sha || "")) throw new Error("Missing expected head tree.");
  const { data: tree } = await github.rest.git.getTree({
    owner: "jplane", repo: "aw-test", tree_sha: commit.tree.sha, recursive: "1",
  });
  if (tree.truncated !== false || !Array.isArray(tree.tree)) {
    throw new Error("Cannot verify complete head tree.");
  }
  const existing = new Map(tree.tree.map((entry) => [entry.path, entry]));
  for (const entry of [...fileChanges.additions, ...fileChanges.deletions]) {
    const parts = entry.path.split("/");
    for (let i = 1; i < parts.length; i++) {
      const parent = existing.get(parts.slice(0, i).join("/"));
      if (parent && (parent.type !== "tree" || parent.mode !== "040000")) {
        throw new Error("Cannot publish below a non-directory.");
      }
    }
    const current = existing.get(entry.path);
    if (current && (current.type !== "blob" || current.mode !== "100644")) {
      throw new Error("Cannot modify a non-regular file.");
    }
    if (!current && fileChanges.deletions.includes(entry)) {
      throw new Error("Cannot delete a missing file.");
    }
  }
  await assertEligible();
  const result = await github.graphql(
    `mutation($input: CreateCommitOnBranchInput!) {
      createCommitOnBranch(input: $input) { commit { oid } }
    }`,
    { input: {
      branch: { repositoryNameWithOwner: "jplane/aw-test", branchName: `factory/issue-${issueNumber}` },
      expectedHeadOid: expectedHead,
      message,
      fileChanges,
    } },
  );
  const oid = result?.createCommitOnBranch?.commit?.oid;
  if (typeof oid !== "string" || !OID.test(oid)) {
    throw new Error("GitHub did not confirm the published commit.");
  }
  return oid;
}

module.exports = { validateChanges, publishStandardPatch };
