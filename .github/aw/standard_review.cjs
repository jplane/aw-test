"use strict";

const SHA = /^[a-f0-9]{40}$/;
const INCOMPLETE = /\b(?:unable|failed|unable to|could not|couldn't|did not|didn't|cannot|can't)\b[\s\S]{0,80}\breview\b|\breview(?:ed)?\s+0\s+(?:out\s+of|\/)\s*\d+/i;

function submittedAt(value) {
  if (typeof value !== "string" ||
      !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?Z$/.test(value)) return NaN;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) && new Date(parsed).toISOString().slice(0, 19) === value.slice(0, 19)
    ? parsed : NaN;
}

function completedCopilotReview({ head, botUserId, reviews, reviewsComplete, threads, threadsComplete, reviewRequested }) {
  if (typeof head !== "string" || !SHA.test(head) ||
      !Number.isSafeInteger(botUserId) || botUserId < 1 ||
      reviewsComplete !== true || threadsComplete !== true || reviewRequested !== false ||
      !Array.isArray(reviews) || !Array.isArray(threads)) return false;
  if (threads.some((thread) => !thread || thread.isResolved !== true)) return false;
  const botReviews = reviews.filter((review) => review?.user?.id === botUserId);
  if (!botReviews.length) return false;
  const times = new Set();
  for (const review of botReviews) {
    const time = submittedAt(review.submitted_at);
    if (review.user.type !== "Bot" || review.is_copilot_code_review !== true ||
        !Number.isFinite(time) || times.has(time)) return false;
    times.add(time);
  }
  botReviews.sort((a, b) => submittedAt(b.submitted_at) - submittedAt(a.submitted_at));
  const latest = botReviews[0];
  return latest.state === "APPROVED" && latest.commit_id === head &&
    typeof latest.body === "string" && latest.body.trim().length > 0 && !INCOMPLETE.test(latest.body);
}

module.exports = { completedCopilotReview };
