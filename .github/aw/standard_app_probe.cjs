"use strict";

const { checkAutomationApp } = require("./standard_app_preflight.cjs");

const REPO = { owner: "jplane", repo: "aw-test" };
const BOT_ID = 374531183;
const SHA = /^[a-f0-9]{40}$/;

async function createAppProbe({ github, context, appSlug, installationId, runAttempt }) {
  const { appId, botUserId } = await checkAutomationApp({ github, context, appSlug, installationId });
  if (appId !== 6427084 || appSlug !== "aw-test-factory-automation" || botUserId !== BOT_ID ||
      !Number.isSafeInteger(context.runId) || context.runId < 1 ||
      typeof runAttempt !== "string" || !/^[1-9][0-9]*$/.test(runAttempt) ||
      !Number.isSafeInteger(Number(runAttempt)) ||
      typeof context.sha !== "string" || !SHA.test(context.sha)) {
    throw new Error("Invalid App probe identity or run.");
  }
  const suffix = `${context.runId}-${runAttempt}`;
  const branch = `factory/app-probe-${suffix}`;
  const path = `docs/factory/.app-probe-${suffix}.md`;
  const { data: base } = await github.rest.repos.getBranch({ ...REPO, branch: "main" });
  if (base?.commit?.sha !== context.sha) throw new Error("Main changed since dispatch.");
  let absent = false;
  try {
    await github.rest.repos.getContent({ ...REPO, path, ref: context.sha });
  } catch (error) {
    if (error?.status !== 404) throw error;
    absent = true;
  }
  if (!absent) throw new Error("Probe file already exists on main.");
  const ref = await github.rest.git.createRef({ ...REPO, ref: `refs/heads/${branch}`, sha: context.sha });
  if (ref.data?.object?.sha !== context.sha || ref.data?.ref !== `refs/heads/${branch}`) {
    throw new Error("Probe branch creation was not confirmed.");
  }
  const content = Buffer.from(`Temporary App event probe for run ${suffix}. Do not merge.\n`).toString("base64");
  const result = await github.graphql(
    `mutation($input: CreateCommitOnBranchInput!) {
      createCommitOnBranch(input: $input) { commit { oid } }
    }`,
    { input: {
      branch: { repositoryNameWithOwner: "jplane/aw-test", branchName: branch },
      expectedHeadOid: context.sha,
      message: { headline: "Create temporary factory App probe" },
      fileChanges: { additions: [{ path, contents: content }] },
    } },
  );
  const head = result?.createCommitOnBranch?.commit?.oid;
  if (typeof head !== "string" || !SHA.test(head)) throw new Error("Probe commit was not confirmed.");
  const { data: commit } = await github.rest.repos.getCommit({ ...REPO, ref: head });
  if (commit?.sha !== head || commit.commit?.verification?.verified !== true ||
      commit.commit?.verification?.reason !== "valid" ||
      commit.author?.id !== BOT_ID || commit.author?.type !== "Bot" ||
      !Array.isArray(commit.parents) || commit.parents.length !== 1 ||
      commit.parents[0]?.sha !== context.sha) {
    throw new Error("Probe commit identity, signature, or parent was not verified.");
  }
  const { data: pr } = await github.rest.pulls.create({
    ...REPO, head: branch, base: "main", draft: true,
    title: `DO NOT MERGE: factory App event probe ${suffix}`,
    body: `Temporary App publication probe for workflow run ${context.runId}. Close without merging.`,
  });
  if (!Number.isSafeInteger(pr?.number) || pr.number < 1 || pr.state !== "open" ||
      pr.draft !== true || pr.user?.id !== BOT_ID || pr.head?.sha !== head ||
      pr.head?.ref !== branch || pr.base?.ref !== "main" ||
      pr.head?.repo?.full_name !== "jplane/aw-test" || pr.base?.repo?.full_name !== "jplane/aw-test") {
    throw new Error("Probe PR identity was not verified; inspect it before cleanup.");
  }
  return { branch, head, pullRequest: pr.number };
}

module.exports = { createAppProbe };
