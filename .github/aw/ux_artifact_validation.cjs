"use strict";

const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { isEligiblePullRequest } = require("./ux_screenshot_scope.cjs");

const repositoryNamePattern = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
const shaPattern = /^[a-f0-9]{40}$/;
const expectedScreenshots = new Map([
  ["projects-full.png", "projects"],
  ["projects-preview.png", "projects"],
  ["dashboard-full.png", "dashboard"],
  ["dashboard-preview.png", "dashboard"],
]);
const pngSignature = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);

function assertCaptureContext({ repository, captureRunId, pullRequestNumber, associatedHeadSha, pr }) {
  if (!repositoryNamePattern.test(repository)
    || !Number.isSafeInteger(captureRunId) || captureRunId <= 0
    || !Number.isSafeInteger(pullRequestNumber) || pullRequestNumber <= 0
    || !shaPattern.test(associatedHeadSha)
    || !pr || typeof pr !== "object"
    || !shaPattern.test(pr.base?.sha)
    || !shaPattern.test(pr.head?.sha)) {
    throw new Error("Capture run does not match a valid associated PR revision.");
  }
}

function readManifest(root) {
  const manifestPath = path.join(root, "manifest.json");
  const fileStat = fs.lstatSync(manifestPath);
  if (!fileStat.isFile() || fileStat.size > 8192) {
    throw new Error("Capture manifest is not a regular file or exceeds the size limit.");
  }
  const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
  if (!manifest || typeof manifest !== "object" || Array.isArray(manifest)) {
    throw new Error("Capture manifest must be a JSON object.");
  }
  return manifest;
}

function readScreenshot(root, metadata) {
  if (!expectedScreenshots.has(metadata.file)
    || metadata.app !== expectedScreenshots.get(metadata.file)
    || !Number.isSafeInteger(metadata.size_bytes)
    || metadata.size_bytes <= 0
    || metadata.size_bytes > 15 * 1024 * 1024
    || !/^[a-f0-9]{64}$/.test(metadata.sha256)) {
    throw new Error("Screenshot metadata failed validation.");
  }
  const file = path.join(root, metadata.file);
  const fileStat = fs.lstatSync(file);
  if (!fileStat.isFile() || fileStat.size !== metadata.size_bytes) {
    throw new Error("Screenshot bytes do not match the capture manifest.");
  }
  const bytes = fs.readFileSync(file);
  if (bytes.length < pngSignature.length || !bytes.subarray(0, pngSignature.length).equals(pngSignature)
    || crypto.createHash("sha256").update(bytes).digest("hex") !== metadata.sha256) {
    throw new Error("Screenshot bytes do not match the capture manifest.");
  }
  return fileStat.size;
}

function validateCapture({ root, repository, captureRunId, pullRequestNumber, associatedHeadSha, pr }) {
  assertCaptureContext({ repository, captureRunId, pullRequestNumber, associatedHeadSha, pr });

  if (!isEligiblePullRequest(pr, repository)) {
    const runUrl = `https://github.com/${repository}/actions/runs/${captureRunId}`;
    return {
      context: {
        status: "noop",
        reason: "pull_request_no_longer_eligible",
        pull_request_number: pullRequestNumber,
        head_sha: pr.head.sha,
        attachments: [],
      },
      report: [
        "# UX screenshot evidence",
        "",
        `- Pull request: #${pullRequestNumber}`,
        `- PR head: \`${pr.head.sha}\``,
        `- Capture run: [View full-size screenshots and capture logs](${runUrl})`,
        "",
        "No current screenshots are published because the pull request is no longer eligible for publication.",
        "",
      ].join("\n"),
    };
  }

  const manifest = readManifest(root);
  const actualFiles = fs.readdirSync(root).sort();
  const expectedFiles = new Set(["manifest.json", ...expectedScreenshots.keys()]);
  if (actualFiles.some((file) => !expectedFiles.has(file)) || !actualFiles.includes("manifest.json")) {
    throw new Error("Capture artifact contains an unexpected file layout.");
  }
  if (manifest.schema_version !== 1
    || manifest.repository !== repository
    || manifest.workflow_run_id !== captureRunId
    || manifest.pull_request_number !== pullRequestNumber
    || !shaPattern.test(manifest.head_sha)
    || manifest.head_sha !== associatedHeadSha
    || !shaPattern.test(manifest.base_sha)
    || !shaPattern.test(manifest.captured_merge_sha)
    || typeof manifest.relevant !== "boolean"
    || !["ui_paths_changed", "factory_ux_override", "no_ui_changes"].includes(manifest.relevance_reason)
    || !Number.isSafeInteger(manifest.matched_path_count)
    || manifest.matched_path_count < 0) {
    throw new Error("Capture manifest does not match the associated PR and workflow run.");
  }

  const result = {
    status: "noop",
    reason: manifest.relevant ? "capture_not_current" : "no_ui_changes",
    pull_request_number: pullRequestNumber,
    head_sha: pr.head.sha,
    attachments: [],
  };
  if (manifest.relevant) {
    if (manifest.capture_status !== "succeeded" || !Array.isArray(manifest.screenshots)
      || manifest.screenshots.length !== expectedScreenshots.size) {
      throw new Error("Relevant capture is incomplete.");
    }
    const seen = new Set();
    for (const screenshot of manifest.screenshots) {
      if (seen.has(screenshot.file)) {
        throw new Error("Capture manifest contains a duplicate screenshot.");
      }
      seen.add(screenshot.file);
      readScreenshot(root, screenshot);
    }
    if (seen.size !== expectedScreenshots.size) {
      throw new Error("Capture artifact is missing a required screenshot.");
    }
    if (manifest.head_sha !== pr.head.sha || manifest.base_sha !== pr.base.sha
      || manifest.captured_merge_sha !== pr.merge_commit_sha) {
      result.reason = "capture_revision_is_stale";
    } else {
      result.status = "publish";
      result.reason = "actions_artifact_link";
    }
  } else if (actualFiles.length !== 1 || manifest.capture_status !== "not_applicable"
    || !Array.isArray(manifest.screenshots) || manifest.screenshots.length !== 0) {
    throw new Error("Non-UI capture unexpectedly contains screenshot evidence.");
  }

  const runUrl = `https://github.com/${repository}/actions/runs/${captureRunId}`;
  const sections = [
    "# UX screenshot evidence",
    "",
    `- Pull request: #${pullRequestNumber}`,
    `- PR head: \`${pr.head.sha}\``,
    `- Captured merge revision: \`${manifest.captured_merge_sha}\``,
    `- Capture run: [View full-size screenshots and capture logs](${runUrl})`,
    `- Scope: ${manifest.relevance_reason}; ${manifest.matched_path_count} UI path(s) matched`,
    "",
  ];
  if (result.status === "publish") {
    sections.push("Download the screenshot evidence from the linked Actions run artifact. Inline previews are temporarily unavailable.");
  } else {
    sections.push("No current screenshots are published. This capture is stale or no UI paths were selected.");
  }

  return { context: result, report: sections.join("\n") + "\n" };
}

module.exports = { validateCapture };
