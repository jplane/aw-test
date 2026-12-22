"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("dashboard omits the header subtitle and flow section heading", () => {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  assert.doesNotMatch(html, /A read-only view of the automation and the people in its loop/);
  assert.doesNotMatch(html, /THE BIG PICTURE|Factory flow<\/h2>|Choose a stage to inspect its evidence/);
});

test("planned stages are disabled and connected to triage and review", () => {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  const stages = [...html.matchAll(/<button class="stage(?: future-stage)?" data-stage="(find|triage|build|verify|review|deploy|observe|learn)"/g)];
  assert.deepEqual(stages.map((match) => match[1]),
    ["find", "triage", "build", "verify", "review", "deploy", "observe", "learn"]);
  const plannedStages = [...html.matchAll(/<button class="stage future-stage" data-stage="(deploy|observe|learn)"[^>]*disabled>/g)];
  assert.deepEqual(plannedStages.map((match) => match[1]), ["deploy", "observe", "learn"]);
  assert.match(html, /data-flow-link="observe-learn" aria-hidden="true">←<\/span>/);
  assert.match(html, /data-flow-link="deploy-observe" aria-hidden="true">←<\/span>/);
  assert.match(html, /data-flow-link="learn-triage" aria-hidden="true">↑<\/span>/);
  assert.match(html, /data-flow-link="review-deploy" aria-hidden="true">↓<\/span>/);
  assert.doesNotMatch(html, /flow-scroll|flow-elbow/);

  const css = fs.readFileSync(path.join(__dirname, "style.css"), "utf8");
  assert.match(css, /\.map\{--flow-arrow:clamp\(10px,2vw,24px\);--flow-gap:clamp\(3px,1vw,8px\);--flow-row-gap:28px;position:relative;display:grid;grid-template-columns:repeat\(4,minmax\(0,1fr\) var\(--flow-arrow\)\) minmax\(0,1fr\);/);
  assert.match(css, /\.map \[data-stage="learn"\]\{grid-column:3 \/ 6;grid-row:2;justify-self:center;width:calc\(/);
  assert.match(css, /\.map \[data-stage="observe"\]\{grid-column:5 \/ 8;grid-row:2;justify-self:center;width:calc\(/);
  assert.match(css, /\.map \[data-stage="deploy"\]\{grid-column:7 \/ 10;grid-row:2;justify-self:center;width:calc\(/);
  assert.match(css, /\.map \[data-flow-link="observe-learn"\]\{grid-column:5;grid-row:2;justify-self:center;z-index:1\}/);
  assert.match(css, /\.map \[data-flow-link="deploy-observe"\]\{grid-column:7;grid-row:2;justify-self:center;z-index:1\}/);
  assert.match(css, /\.map \[data-flow-link="learn-triage"\]\{position:relative;grid-column:3;grid-row:2;justify-self:center;align-self:start;top:calc\(2px - var\(--flow-row-gap\)\);left:25%;/);
  assert.match(css, /\.map \[data-flow-link="review-deploy"\]\{position:relative;grid-column:9;grid-row:2;justify-self:center;align-self:start;top:calc\(2px - var\(--flow-row-gap\)\);left:-25%;/);
  assert.match(css, /\.map \.vertical-arrow\{line-height:24px\}/);
  assert.match(css, /width:100%;overflow:visible;padding:0/);
  assert.doesNotMatch(css, /min-width:1010px/);
  assert.match(css, /@media\(max-width:700px\)\{\.map\{display:flex;flex-direction:column;gap:4px;grid-template-columns:none;grid-template-rows:none\}/);
  assert.match(css, /\.map \.stage\{width:100%;min-height:0;flex:none;padding:12px\}/);
  assert.match(css, /\.map \.stage strong\{font-size:17px;overflow-wrap:anywhere\}/);
  assert.match(css, /\.map \[data-flow-link="find-triage"\][\s\S]*?transform:rotate\(90deg\)/);
  assert.match(css, /\.map \[data-flow-link="observe-learn"\]\{transform:rotate\(-90deg\)\}/);
});

test("renders actual statuses", async () => {
  const { elements, stages } = await setup();
  assert.equal(elements["factory-delivery"].hidden, true);
  assert.equal(elements["issue-flows"].textContent, "");
  assert.equal(elements["factory-delivery-heading"].classes.has("visually-hidden"), false);
  assert.equal(elements["issue-flows-hint"].classes.has("visually-hidden"), false);
  assert.equal(elements.notice.hidden, true);
  assert.equal(elements.notice.textContent, "");
  stages[2].click();
  assert.equal(stages[2].classes.has("selected"), true);
  assert.equal(elements["factory-delivery"].hidden, false);
  assert.match(elements["issue-flows"].textContent, /Factory Coding Worker - Issue #46/);
});

test("hides the delivery header and description in every stage detail view", async () => {
  const { elements, stages } = await setup();
  for (const stage of stages) {
    stage.click();
    assert.equal(elements["factory-delivery-heading"].classes.has("visually-hidden"), true);
    assert.equal(elements["issue-flows-hint"].classes.has("visually-hidden"), true);
  }
});

test("factory stages show their matching delivery lists", async () => {
  const snapshot = fixture();
  snapshot.issues.data.push({
    number: 47, title: "Not ready", labels: [], pull_request: false,
  });
  snapshot.runs.data.workflow_runs.push(
    { id: 12, workflow_id: 1, name: "Researcher", status: "in_progress" },
    { id: 13, workflow_id: 2, name: "Finished worker", status: "completed" },
  );
  snapshot.pulls.data.push({
    number: 8, title: "Review PR", draft: false, issue_numbers: [],
  }, {
    number: 9, title: "Needs checks", draft: false, issue_numbers: [],
  }, {
    number: 10, title: "Unknown checks", draft: false, issue_numbers: [],
  });
  snapshot.checks[8] = {
    data: { check_runs: [{ status: "completed", conclusion: "success" }] },
    truncated: false,
  };
  snapshot.checks[9] = {
    data: { check_runs: [{ status: "completed", conclusion: "failure" }] },
    truncated: false,
  };

  const { elements, stages } = await setup(snapshot);
  stages[0].click();
  assert.match(elements["issue-flows-title"].textContent, /Open issues/);
  assert.match(elements["issue-flows"].textContent, /#46 <unsafe>.*#47 Not ready/);
  assert.match(elements["issue-flows"].textContent, /Researcher/);
  const findColumns = elements["issue-flows"].children[0];
  assert.equal(findColumns.className, "columns stage-columns");
  assert.equal(findColumns.children.length, 2);
  assert.match(findColumns.children[0].textContent, /Open issues/);
  assert.match(findColumns.children[1].textContent, /Discovery workflow runs/);

  stages[1].click();
  assert.match(elements["issue-flows-title"].textContent, /Factory:ready issues/);
  assert.match(elements["issue-flows"].textContent, /#46 <unsafe>/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /#47 Not ready/);
  assert.notEqual(elements["issue-flows"].children[0].className, "columns stage-columns");

  stages[2].click();
  assert.match(elements["issue-flows"].textContent, /Factory Coding Worker - Issue #46/);
  assert.match(elements["issue-flows"].textContent, /Finished worker/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /Researcher/);
  assert.equal(elements["issue-flows"].children[0].className, "columns stage-columns");

  stages[3].click();
  assert.match(elements["issue-flows-title"].textContent, /awaiting verification/);
  assert.match(elements["issue-flows"].textContent, /PR #7 Test PR/);
  assert.match(elements["issue-flows"].textContent, /PR #9 Needs checks.*Needs verification/);
  assert.match(elements["issue-flows"].textContent, /PR #10 Unknown checks.*checks unknown/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /PR #8 Review PR/);
  assert.equal(elements["issue-flows"].children[0].className, "columns stage-columns");

  stages[4].click();
  assert.match(elements["issue-flows-title"].textContent, /ready for human approval/);
  assert.match(elements["issue-flows"].textContent, /PR #8 Review PR.*Ready for approval/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /PR #7 Test PR|PR #9 Needs checks|PR #10 Unknown checks/);
  assert.equal(elements["issue-flows"].children[0].className, "columns stage-columns");
});

test("stage detail columns show ten items per page and page independently", async () => {
  const snapshot = fixture();
  snapshot.issues.data = Array.from({ length: 12 }, (_, i) => ({
    number: i + 1, title: `Issue ${i + 1}`, labels: [], pull_request: false,
  }));
  snapshot.runs.data.workflow_runs = Array.from({ length: 12 }, (_, i) => ({
    id: i + 1,
    workflow_id: 1,
    name: `Research run ${i + 1}`,
    status: "completed",
    conclusion: "success",
  }));

  const { elements, stages } = await setup(snapshot);
  stages[0].click();
  let [issues, runs] = elements["issue-flows"].children[0].children;
  let issuePager = issues.children.at(-1);
  let runPager = runs.children.at(-1);
  assert.match(issuePager.textContent, /Showing 1-10 of 12/);
  assert.match(runPager.textContent, /Showing 1-10 of 12/);
  assert.match(issues.textContent, /Issue 10/);
  assert.doesNotMatch(issues.textContent, /Issue 11/);
  assert.equal(issuePager.children[0].disabled, true);
  assert.equal(issuePager.children[2].disabled, false);

  await issuePager.children[2].click();
  [issues, runs] = elements["issue-flows"].children[0].children;
  issuePager = issues.children.at(-1);
  runPager = runs.children.at(-1);
  assert.match(issuePager.textContent, /Showing 11-12 of 12/);
  assert.match(issues.textContent, /Issue 12/);
  assert.match(runPager.textContent, /Showing 1-10 of 12/);

  await runPager.children[2].click();
  [issues, runs] = elements["issue-flows"].children[0].children;
  assert.match(issues.children.at(-1).textContent, /Showing 11-12 of 12/);
  assert.match(runs.children.at(-1).textContent, /Showing 11-12 of 12/);
  assert.match(runs.textContent, /Research run 12/);

  snapshot.issues.data.forEach((issue) => {
    issue.labels = [{ name: "factory:ready" }];
  });
  stages[1].click();
  const triageItems = elements["issue-flows"];
  assert.doesNotMatch(triageItems.children[0].className, /columns/);
  assert.match(triageItems.children.at(-1).textContent, /Showing 1-10 of 12/);
});

test("run columns load the next GitHub page on demand", async () => {
  const snapshot = fixture();
  snapshot.runs.truncated = true;
  const { elements, stages, setFetch } = await setup(snapshot);
  stages[0].click();
  assert.equal(elements.notice.hidden, true);
  let resolvePage;
  setFetch((url) => {
    assert.equal(url, "/api/runs?page=2");
    return new Promise((resolve) => { resolvePage = resolve; });
  });
  const loadMore = [...elements["issue-flows"].querySelectorAll("button")]
    .find((button) => button.className === "load-more");
  assert.ok(loadMore);
  const request = loadMore.click();
  assert.equal(loadMore.disabled, true);
  assert.equal(loadMore.textContent, "Loading…");
  resolvePage({
    ok: true,
    json: async () => ({
      data: { workflow_runs: [{
        id: 21, workflow_id: 1, name: "Older Research", status: "completed", conclusion: "success",
      }] },
      page: 2,
      truncated: false,
    }),
  });
  await request;
  assert.match(elements["issue-flows"].textContent, /Older Research/);
  assert.match(elements.provenance.textContent, /2 loaded/);
  assert.equal([...elements["issue-flows"].querySelectorAll("button")]
    .some((button) => button.className === "load-more"), false);
});

test("failed run-page requests keep the data and show a retry cue", async () => {
  const snapshot = fixture();
  snapshot.runs.truncated = true;
  const { elements, stages, setFetch } = await setup(snapshot);
  stages[2].click();
  setFetch(async () => ({ ok: false, status: 503 }));
  const loadMore = [...elements["issue-flows"].querySelectorAll("button")]
    .find((button) => button.className === "load-more");
  await loadMore.click();
  assert.equal(elements.notice.hidden, false);
  assert.match(elements.notice.textContent, /GitHub fetch failed: runs/);
  assert.match(elements["issue-flows"].textContent, /Could not load more runs \(HTTP 503\)/);
  assert.match(elements["issue-flows"].textContent, /Load more runs/);
  assert.match(elements["issue-flows"].textContent, /Factory Coding Worker - Issue #46/);
});

test("shows incomplete and stale results rather than healthy status", async () => {
  const snapshot = fixture();
  snapshot.runs = { data: null, error: "HTTP 403" };
  const { elements, stages, setFetch } = await setup(snapshot);
  stages[2].click();
  assert.equal(elements.notice.hidden, false);
  assert.match(elements.notice.textContent, /GitHub fetch failed: runs/);
  assert.match(elements["issue-flows"].textContent, /Run list unknown/);
  setFetch(async () => { throw new Error("offline"); });
  await elements.refresh.click();
  assert.equal(elements.notice.hidden, false);
  assert.match(elements.notice.textContent, /Displayed data is stale/);
});

test("refresh preserves issue flow without an unassociated activity card", async () => {
  const snapshot = fixture();
  const { document, elements, stages, setFetch } = await setup(snapshot);
  stages[0].click();
  elements.refresh.focus();
  await elements.refresh.click();
  assert.equal(document.activeElement, elements.refresh);

  const next = fixture();
  next.runs.data.workflow_runs[0].display_title = "Factory Coding Worker - Issue #99";
  setFetch(async () => ({ ok: true, json: async () => next }));
  await elements.refresh.click();
  assert.match(elements["issue-flows"].textContent, /#46 <unsafe>/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /Unassociated activity/);
});

test("refresh restores focus to a matching issue link or the detail title", async () => {
  const snapshot = fixture();
  const { document, elements, stages, setFetch } = await setup(snapshot);
  stages[0].click();
  const findIssueLink = () => [...elements["issue-flows"].querySelectorAll("a")]
    .find((link) => link.href.endsWith("/issues/46"));
  const original = findIssueLink();
  original.focus();
  setFetch(async () => ({ ok: true, json: async () => snapshot }));
  await elements.refresh.click();
  const replacement = findIssueLink();
  assert.notEqual(replacement, original);
  assert.equal(document.activeElement, replacement);

  const emptySnapshot = fixture();
  emptySnapshot.issues.data = [];
  findIssueLink().focus();
  setFetch(async () => ({ ok: true, json: async () => emptySnapshot }));
  await elements.refresh.click();
  assert.equal(document.activeElement, elements["issue-flows-title"]);
});

test("refresh restores focus to the same pagination control", async () => {
  const snapshot = fixture();
  snapshot.issues.data = Array.from({ length: 12 }, (_, i) => ({
    number: i + 1, title: `Issue ${i + 1}`, labels: [], pull_request: false,
  }));
  const { document, elements, stages, setFetch } = await setup(snapshot);
  stages[0].click();
  const findNext = () => [...elements["issue-flows"].querySelectorAll("button")]
    .find((button) => button.getAttribute("aria-label") === "Next page of issues");
  const original = findNext();
  original.focus();
  setFetch(async () => ({ ok: true, json: async () => snapshot }));
  await elements.refresh.click();
  const replacement = findNext();
  assert.notEqual(replacement, original);
  assert.equal(document.activeElement, replacement);
});

test("refresh falls back to the detail title when a pagination control becomes disabled", async () => {
  const snapshot = fixture();
  snapshot.issues.data = Array.from({ length: 25 }, (_, i) => ({
    number: i + 1, title: `Issue ${i + 1}`, labels: [], pull_request: false,
  }));
  const { document, elements, stages, setFetch } = await setup(snapshot);
  stages[0].click();
  const findNext = () => [...elements["issue-flows"].querySelectorAll("button")]
    .find((button) => button.getAttribute("aria-label") === "Next page of issues");
  findNext().click();
  const next = findNext();
  next.focus();

  const fewerIssues = fixture();
  fewerIssues.issues.data = snapshot.issues.data.slice(0, 20);
  setFetch(async () => ({ ok: true, json: async () => fewerIssues }));
  await elements.refresh.click();

  const replacement = findNext();
  assert.equal(replacement.disabled, true);
  assert.equal(document.activeElement, elements["issue-flows-title"]);
});
