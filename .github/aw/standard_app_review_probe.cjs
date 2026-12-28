"use strict";

const { checkAutomationApp } = require("./standard_app_preflight.cjs");

const REPO = { owner: "jplane", repo: "aw-test" };
const BOT_ID = 374531183;
const MAINTAINER_ID = 3279259;
const SHA = /^[a-f0-9]{40}$/;

async function requestProbeReview({ github, context, appSlug, installationId, pullRequest, expectedHead }) {
  const identity = await checkAutomationApp({ github, context, appSlug, installationId });
  if (identity.appId !== 6427084 || appSlug !== "aw-test-factory-automation" ||
      identity.botUserId !== BOT_ID) {
    throw new Error("Invalid App review probe identity.");
  }
  return requestForProbe({ github, pullRequest, expectedHead });
}

async function requestMaintainerProbeReview({ github, context, pullRequest, expectedHead, actorId, triggeringActor }) {
  if (context?.eventName !== "workflow_dispatch" || context.ref !== "refs/heads/main" ||
      context.repo?.owner !== REPO.owner || context.repo.repo !== REPO.repo ||
      context.actor !== "jplane" || actorId !== String(MAINTAINER_ID) || triggeringActor !== "jplane") {
    throw new Error("Invalid maintainer review probe invocation.");
  }
  const { data: user } = await github.rest.users.getAuthenticated();
  if (user?.id !== MAINTAINER_ID || user.login !== "jplane" || user.type !== "User") {
    throw new Error("Invalid maintainer review probe identity.");
  }
  return requestForProbe({ github, pullRequest, expectedHead });
}

async function requestForProbe({ github, pullRequest, expectedHead }) {
  if (typeof pullRequest !== "string" ||
      !/^[1-9][0-9]*$/.test(pullRequest) || !Number.isSafeInteger(Number(pullRequest)) ||
      typeof expectedHead !== "string" || !SHA.test(expectedHead)) {
    throw new Error("Invalid review probe target.");
  }
  const number = Number(pullRequest);
  const target = { ...REPO, pull_number: number };
  const verifyTarget = async () => {
    const { data: pr } = await github.rest.pulls.get(target);
    if (pr?.number !== number || pr.state !== "open" || pr.draft !== true ||
        pr.user?.id !== BOT_ID || pr.head?.sha !== expectedHead ||
        !/^factory\/app-probe-[1-9][0-9]*-[1-9][0-9]*$/.test(pr.head?.ref || "") ||
        pr.head?.repo?.full_name !== "jplane/aw-test" || pr.base?.ref !== "main" ||
        pr.base?.repo?.full_name !== "jplane/aw-test") {
      throw new Error("PR is not the selected App-authored draft probe.");
    }
  };
  await verifyTarget();
  let result;
  try {
    result = await github.request("POST /repos/{owner}/{repo}/pulls/{pull_number}/copilot-code-review", {
      ...target, headers: { "X-GitHub-Api-Version": "2026-03-10" },
    });
  } catch (error) {
    if (error?.status !== 409 || error.response?.data?.failure_reason !== "REQUEST_CONFLICT") throw error;
    await verifyTarget();
    return { status: "already_pending", pullRequest: number, head: expectedHead };
  }
  if (result?.status !== 201 || result.data?.state !== "PENDING" ||
      typeof result.data?.node_id !== "string" || !result.data.node_id) {
    throw new Error("Review request was not confirmed; inspect before retrying.");
  }
  await verifyTarget();
  return { status: "requested", pullRequest: number, head: expectedHead };
}

module.exports = { requestProbeReview, requestMaintainerProbeReview };
