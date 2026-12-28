"use strict";

const { validateState, matchesRepairMessage } = require("./standard_rounds.cjs");

const SHA = /^[a-f0-9]{40}$/;

function matchesRecordedRepairs({ issue, pullRequest, publicationHead, currentHead, botUserId, state, comparison }) {
  if (typeof publicationHead !== "string" || !SHA.test(publicationHead) ||
      typeof currentHead !== "string" || !SHA.test(currentHead) ||
      !Number.isSafeInteger(botUserId) || botUserId < 1) return false;
  try {
    validateState(state, issue, pullRequest);
  } catch {
    return false;
  }
  if (comparison?.base_commit?.sha !== publicationHead ||
      comparison?.merge_base_commit?.sha !== publicationHead ||
      !["identical", "ahead"].includes(comparison.status) ||
      !Number.isSafeInteger(comparison.total_commits) || comparison.total_commits < 0 ||
      comparison.total_commits > 250 || !Array.isArray(comparison.commits) ||
      comparison.commits.length !== comparison.total_commits) return false;
  let tip = publicationHead;
  let index = 0;
  for (const round of state.rounds) {
    if (round.publishedHead === undefined) continue;
    if (round.head !== tip) return false;
    const commit = comparison.commits[index++];
    if (commit?.sha !== round.publishedHead || commit.author?.id !== botUserId ||
        commit.author?.type !== "Bot" || commit.commit?.verification?.verified !== true ||
        commit.commit?.verification?.reason !== "valid" ||
        !matchesRepairMessage(commit.commit?.message, round.fingerprint) ||
        !Array.isArray(commit.parents) || commit.parents.length !== 1 ||
        commit.parents[0].sha !== tip) return false;
    tip = round.publishedHead;
  }
  return tip === currentHead && index === comparison.commits.length &&
    (index === 0 ? comparison.status === "identical" : comparison.status === "ahead");
}

module.exports = { matchesRecordedRepairs };
