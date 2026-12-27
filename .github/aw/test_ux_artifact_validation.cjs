"use strict";

const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { it } = require("node:test");
const { validateCapture } = require("./ux_artifact_validation.cjs");

const repository = "jplane/aw-test";
const headSha = "a".repeat(40);
const baseSha = "b".repeat(40);
const mergeSha = "c".repeat(40);
const runId = 123456;
const pullNumber = 789;
const pngSignature = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
const screenshotFiles = [
  ["projects-full.png", "projects"],
  ["projects-preview.png", "projects"],
  ["dashboard-full.png", "dashboard"],
  ["dashboard-preview.png", "dashboard"],
];

function makeCapture({ previewBytes = 32, relevant = true } = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ux-capture-test-"));
  const screenshots = screenshotFiles.map(([file, app]) => {
    const paddingLength = file.endsWith("-preview.png") ? previewBytes : 32;
    const bytes = Buffer.concat([pngSignature, Buffer.alloc(paddingLength, 1)]);
    fs.writeFileSync(path.join(root, file), bytes);
    return {
      file,
      app,
      viewport: { width: 1280, height: 900 },
      size_bytes: bytes.length,
      sha256: crypto.createHash("sha256").update(bytes).digest("hex"),
    };
  });
  const manifest = {
    schema_version: 1,
    repository,
    pull_request_number: pullNumber,
    head_sha: headSha,
    base_sha: baseSha,
    captured_merge_sha: mergeSha,
    workflow_run_id: runId,
    relevant,
    relevance_reason: relevant ? "ui_paths_changed" : "no_ui_changes",
    matched_path_count: relevant ? 1 : 0,
    capture_status: relevant ? "succeeded" : "not_applicable",
    screenshots: relevant ? screenshots : [],
  };
  if (!relevant) {
    for (const [file] of screenshotFiles) fs.unlinkSync(path.join(root, file));
  }
  fs.writeFileSync(path.join(root, "manifest.json"), JSON.stringify(manifest));
  return { root, manifest, screenshots };
}

function currentPullRequest() {
  return {
    state: "open",
    base: { ref: "main", sha: baseSha },
    head: { repo: { full_name: repository }, sha: headSha },
    merge_commit_sha: mergeSha,
  };
}

function validate(root, pr = currentPullRequest()) {
  return validateCapture({
    root,
    repository,
    captureRunId: runId,
    pullRequestNumber: pullNumber,
    associatedHeadSha: headSha,
    pr,
  });
}

it("links current screenshots instead of attempting unavailable attachments", () => {
  const { root } = makeCapture();
  const result = validate(root);
  assert.equal(result.context.status, "publish");
  assert.equal(result.context.reason, "actions_artifact_link");
  assert.deepEqual(result.context.attachments, []);
  assert.match(result.report, /download the screenshot evidence/i);
  assert.match(result.report, /https:\/\/github\.com\/jplane\/aw-test\/actions\/runs\/123456/);
  assert.match(result.report, /inline previews are temporarily unavailable/i);
});

it("links screenshot evidence even when previews exceed the attachment budget", () => {
  const { root } = makeCapture({ previewBytes: 17 * 1024 });
  const result = validate(root);
  assert.equal(result.context.status, "publish");
  assert.equal(result.context.reason, "actions_artifact_link");
  assert.deepEqual(result.context.attachments, []);
  assert.match(result.report, /download the screenshot evidence/i);
});

it("does not publish screenshots captured from a superseded PR revision", () => {
  const { root } = makeCapture();
  const pr = currentPullRequest();
  pr.base.sha = "d".repeat(40);
  const result = validate(root, pr);
  assert.equal(result.context.status, "noop");
  assert.equal(result.context.reason, "capture_revision_is_stale");

  const updatedHead = currentPullRequest();
  updatedHead.head.sha = "d".repeat(40);
  const staleHead = validate(root, updatedHead);
  assert.equal(staleHead.context.status, "noop");
  assert.equal(staleHead.context.reason, "capture_revision_is_stale");
});

it("returns a no-op when the PR closes before screenshot publication", () => {
  const { root } = makeCapture();
  const pr = currentPullRequest();
  pr.state = "closed";
  const result = validate(root, pr);
  assert.equal(result.context.status, "noop");
  assert.equal(result.context.reason, "pull_request_no_longer_eligible");
  assert.deepEqual(result.context.attachments, []);
  assert.match(result.report, /pull request is no longer eligible/i);
});

it("rejects tampered screenshot bytes and mismatched run provenance", () => {
  const tampered = makeCapture();
  fs.appendFileSync(path.join(tampered.root, "projects-preview.png"), Buffer.from([0]));
  assert.throws(() => validate(tampered.root), /Screenshot bytes do not match/);

  const wrongRun = makeCapture();
  wrongRun.manifest.workflow_run_id++;
  fs.writeFileSync(path.join(wrongRun.root, "manifest.json"), JSON.stringify(wrongRun.manifest));
  assert.throws(() => validate(wrongRun.root), /manifest does not match/);
});

it("ignores a valid non-UI capture without publishing an artifact", () => {
  const { root } = makeCapture({ relevant: false });
  const result = validate(root);
  assert.equal(result.context.status, "noop");
  assert.equal(result.context.reason, "no_ui_changes");
  assert.deepEqual(result.context.attachments, []);
});
