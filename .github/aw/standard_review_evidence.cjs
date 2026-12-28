"use strict";

const { completedCopilotReview } = require("./standard_review.cjs");

async function reviewEvidence({ github, pullRequest, head, base, botUserId }) {
  if (!Number.isSafeInteger(pullRequest) || pullRequest < 1 ||
      typeof head !== "string" || !/^[a-f0-9]{40}$/.test(head) ||
      typeof base !== "string" || !/^[a-f0-9]{40}$/.test(base)) {
    throw new Error("Invalid review target.");
  }
  const repo = { owner: "jplane", repo: "aw-test", pull_number: pullRequest };
  const reviews = await github.paginate(github.rest.pulls.listReviews, { ...repo, per_page: 100 });
  if (reviews.length >= 3000) throw new Error("Review inventory is too large.");
  const { data: requested } = await github.rest.pulls.listRequestedReviewers({ ...repo, per_page: 100 });
  if (!Array.isArray(requested.users) || !Array.isArray(requested.teams) ||
      requested.users.length + requested.teams.length >= 100 ||
      requested.users.some((user) => !Number.isSafeInteger(user.id) || user.id < 1)) {
    throw new Error("Incomplete requested-reviewer inventory.");
  }
  const threads = [];
  const seen = new Set();
  let cursor = null;
  let total = null;
  let pages = 0;
  for (;;) {
    if (++pages > 31) throw new Error("Review-thread pagination exceeded its limit.");
    const result = await github.graphql(
      `query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
        repository(owner: $owner, name: $name) {
          pullRequest(number: $number) {
            reviewThreads(first: 100, after: $cursor) {
              totalCount
              nodes { id isResolved }
              pageInfo { hasNextPage endCursor }
            }
          }
        }
      }`,
      { owner: repo.owner, name: repo.repo, number: pullRequest, cursor },
    );
    const page = result?.repository?.pullRequest?.reviewThreads;
    if (!page || !Number.isSafeInteger(page.totalCount) || page.totalCount < 0 ||
        page.totalCount > 3000 || !Array.isArray(page.nodes) ||
        typeof page.pageInfo?.hasNextPage !== "boolean") {
      throw new Error("Incomplete review-thread inventory.");
    }
    if (total !== null && total !== page.totalCount) throw new Error("Review threads changed during evaluation.");
    total = page.totalCount;
    for (const thread of page.nodes) {
      if (typeof thread?.id !== "string" || !thread.id || seen.has(thread.id) ||
          typeof thread.isResolved !== "boolean") throw new Error("Invalid review thread.");
      seen.add(thread.id);
      threads.push(thread);
    }
    if (!page.pageInfo.hasNextPage) {
      if (threads.length !== page.totalCount) throw new Error("Incomplete review-thread inventory.");
      break;
    }
    if (threads.length >= page.totalCount || typeof page.pageInfo.endCursor !== "string" ||
        !page.pageInfo.endCursor || page.pageInfo.endCursor === cursor) {
      throw new Error("Invalid review-thread pagination.");
    }
    cursor = page.pageInfo.endCursor;
  }
  const { data: latest } = await github.rest.pulls.get(repo);
  if (latest.state !== "open" || latest.head?.sha !== head || latest.base?.sha !== base) {
    throw new Error("PR revision changed during review evaluation.");
  }
  return completedCopilotReview({
    head, botUserId, reviews, reviewsComplete: true, threads, threadsComplete: true,
    reviewRequested: requested.users.some((user) => user.id === botUserId),
  });
}

module.exports = { reviewEvidence };
