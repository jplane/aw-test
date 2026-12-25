"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("PR rows keep check status and GitHub links without displaying raw heads", async () => {
  const snapshot = fixture();
  snapshot.pulls.data[0].head_sha = "abcdef1234567890abcdef1234567890abcdef12";
  snapshot.checks[7].data.check_runs[0].name = "backend";
  const { elements, stages } = await setup(snapshot);
  stages[3].click();
  const panel = elements["issue-flows"];
  assert.match(panel.textContent, /Draft pull request.*1 failed.*backend/);
  assert.doesNotMatch(panel.textContent, /abcdef1|PR head/);
  assert.ok([...panel.querySelectorAll("a")].some((item) => item.href.endsWith("/pull/7")));
});
