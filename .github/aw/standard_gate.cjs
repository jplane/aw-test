"use strict";

const { classifyWorkerScope, checkReview } = require("./factory_review.cjs");
const { standardEvidence } = require("./standard_evidence.cjs");
const { reviewEvidence } = require("./standard_review_evidence.cjs");

const REPO = { owner: "jplane", repo: "aw-test" };
const SHA = /^[a-f0-9]{40}$/;
const COPILOT_REVIEWER_ID = 175728472;

async function publishStandardGate({
  github, context, core, pullRequest, appSlug, activatedAt,
  readAdmission = standardEvidence, readReview = reviewEvidence,
  readOwnerReview = checkReview,
}) {
  if (context.repo?.owner !== REPO.owner || context.repo?.repo !== REPO.repo ||
      context.ref !== "refs/heads/main" ||
      !Number.isSafeInteger(pullRequest) || pullRequest < 1 ||
      typeof appSlug !== "string" || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(appSlug)) {
    throw new Error("Invalid standard gate invocation.");
  }
  const { data: bot } = await github.rest.users.getByUsername({ username: `${appSlug}[bot]` });
  if (!Number.isSafeInteger(bot.id) || bot.id < 1 || bot.type !== "Bot" ||
      bot.login !== `${appSlug}[bot]`) throw new Error("Cannot verify the automation App identity.");
  const { data: pr } = await github.rest.pulls.get({ ...REPO, pull_number: pullRequest });
  if (pr.number !== pullRequest || pr.state !== "open" || pr.base?.ref !== "main" ||
      typeof pr.head?.sha !== "string" || !SHA.test(pr.head.sha) ||
      typeof pr.base?.sha !== "string" || !SHA.test(pr.base.sha) ||
      !Number.isSafeInteger(pr.user?.id) || pr.user.id < 1) {
    throw new Error("Invalid standard gate target.");
  }
  const head = pr.head.sha;
  const base = pr.base.sha;
  const { data: check } = await github.rest.checks.create({
    ...REPO, name: "factory-standard", head_sha: head, status: "in_progress",
    details_url: `https://github.com/jplane/aw-test/actions/runs/${context.runId}`,
  });
  if (!Number.isSafeInteger(check?.id) || check.id < 1) throw new Error("Missing check receipt.");
  let title = "Factory standard check failed";
  let summary = "Eligibility or review evidence is missing or changed; investigate this run.";
  let success = false;
  try {
    if (pr.user.id !== bot.id) {
      throw new Error("Non-candidate pass-through is not implemented.");
    } else {
      if (!/^factory\/issue-[1-9][0-9]*$/.test(pr.head.ref || "") ||
          pr.head.repo?.full_name !== "jplane/aw-test" ||
          pr.base.repo?.full_name !== "jplane/aw-test") {
        throw new Error("Invalid factory branch.");
      }
      const files = await github.paginate(github.rest.pulls.listFiles, {
        ...REPO, pull_number: pullRequest, per_page: 100,
      });
      if (!Array.isArray(files) || files.length < 1 || files.length !== pr.changed_files ||
          files.length >= 3000 || files.some((file) => !file || typeof file.filename !== "string")) {
        throw new Error("Incomplete changed-file inventory.");
      }
      if (classifyWorkerScope(files) === "elevated") {
        const decision = await readOwnerReview({
          github, context: { ...context, repo: REPO, payload: { pull_request: { number: pullRequest } } },
          core, expectedHead: head,
        });
        if (decision.state !== "accepted") throw new Error("Elevated owner review is required.");
        title = "Elevated review satisfied";
        summary = "This PR is outside unattended standard scope; the independent owner-review policy applies.";
        success = true;
      } else {
        const args = { github, pullRequest, activatedAt, botUserId: bot.id };
        const admitted = await readAdmission(args);
        if (admitted.head !== head || admitted.base !== base || pr.draft !== false) {
          throw new Error("Automation candidate revision is not ready.");
        }
        if (!await readReview({ github, pullRequest, head, base, botUserId: COPILOT_REVIEWER_ID })) {
          throw new Error("Copilot review is incomplete.");
        }
        const fresh = await readAdmission(args);
        if (fresh.issue !== admitted.issue || fresh.run !== admitted.run ||
            fresh.head !== head || fresh.base !== base ||
            !await readReview({ github, pullRequest, head, base, botUserId: COPILOT_REVIEWER_ID })) {
          throw new Error("Automation evidence changed.");
        }
        title = "Factory standard review satisfied";
        summary = "Admission, scope and current-head Copilot review evidence passed.";
        success = true;
      }
    }
    const { data: latest } = await github.rest.pulls.get({ ...REPO, pull_number: pullRequest });
    if (latest.state !== "open" || latest.head?.sha !== head || latest.base?.sha !== base) {
      throw new Error("PR revision changed.");
    }
  } catch {
    success = false;
    title = "Factory standard check failed";
    summary = "Eligibility or review evidence is missing or changed; investigate this run.";
  }
  await github.rest.checks.update({
    ...REPO, check_run_id: check.id, status: "completed",
    conclusion: success ? "success" : "failure",
    output: { title, summary: `Evaluated head: ${head}\n\n${summary}` },
  });
  if (!success) core.warning(summary);
}

module.exports = { publishStandardGate };
