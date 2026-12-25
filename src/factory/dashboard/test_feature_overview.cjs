"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("journey disclosures and focus survive refresh", async () => {
  const { elements, document } = await setup();
  const details = elements["issue-flows"].querySelectorAll("details")[0];
  const summary = details.children[0];
  details.open = true;
  details.events.toggle();
  summary.focus();
  await elements.refresh.click();
  const replacement = elements["issue-flows"].querySelectorAll("details")[0];
  assert.equal(replacement.open, true);
  assert.equal(document.activeElement, replacement.children[0]);
});

test("refresh restores a shared PR link in the same expanded journey", async () => {
  const snapshot = fixture();
  snapshot.issues.data.push({ number: 47, title: "Another issue", labels: [], pull_request: false });
  snapshot.pulls.data[0].issue_numbers = [46, 47];
  const { elements, document } = await setup(snapshot);
  let cards = [...elements["issue-flows"].querySelectorAll("article")];
  const details = cards[1].querySelectorAll("details")[0];
  details.open = true;
  details.events.toggle();
  const focused = [...details.querySelectorAll("a")].find((item) => item.href.endsWith("/pull/7"));
  focused.focus();
  await elements.refresh.click();
  cards = [...elements["issue-flows"].querySelectorAll("article")];
  assert.equal(cards[0].querySelectorAll("details")[0].open, false);
  assert.equal(cards[1].querySelectorAll("details")[0].open, true);
  assert.equal(cards[1].contains(document.activeElement), true);
  assert.equal(document.activeElement.href, focused.href);

  snapshot.issues.data.pop();
  await elements.refresh.click();
  assert.equal(document.activeElement, elements["issue-flows-title"]);
});

test("view switching remains usable before the first snapshot", async () => {
  const { elements, stages, setFetch } = await setup(null);
  stages[2].click();
  assert.equal(stages[2].getAttribute("aria-pressed"), "true");
  assert.equal(elements["worker-timeline"].hidden, true);
  setFetch(async () => ({ ok: true, json: async () => ({ enabled: false, window: "15m" }) }));
  await stages[6].click();
  assert.equal(elements["factory-delivery"].hidden, false);
  elements["journeys-view"].click();
  assert.equal(elements["factory-delivery"].hidden, true);
  assert.equal(elements["worker-timeline"].hidden, false);
  assert.equal(elements["journeys-view"].getAttribute("aria-pressed"), "true");
});

test("attention distinguishes failures, approval gates, incomplete data and stale refresh", async () => {
  const snapshot = fixture();
  snapshot.checks[7].data.check_runs = [{
    name: "factory-review", status: "completed", conclusion: "failure",
    review_outcome: "approval_required",
  }];
  const { elements, setFetch } = await setup(snapshot);
  assert.match(elements["summary-attention"].textContent, /0 failures/);
  assert.doesNotMatch(elements["attention-summary"].textContent, /1 failed check/);
  snapshot.checks[7].truncated = true;
  setFetch(async () => ({ ok: true, json: async () => snapshot }));
  await elements.refresh.click();
  assert.match(elements["attention-summary"].textContent, /incomplete/i);
  setFetch(async () => ({ ok: false, status: 503 }));
  await elements.refresh.click();
  assert.match(elements["summary-freshness"].textContent, /Stale/);
  assert.match(elements["attention-summary"].textContent, /unknown/i);
});

test("attention counts mapped startup failures but ignores unmapped runs", async () => {
  const snapshot = fixture();
  snapshot.workflows.data.workflows.push({ id: 99, path: ".github/workflows/unmapped.yml" });
  snapshot.runs.data.workflow_runs = [
    { id: 21, workflow_id: 2, name: "Mapped startup failure", status: "completed", conclusion: "startup_failure" },
    { id: 22, workflow_id: 99, name: "Unmapped failure", status: "completed", conclusion: "failure" },
    { id: 23, workflow_id: 99, name: "Unmapped waiting", status: "waiting" },
  ];
  snapshot.checks[7].data.check_runs = [
    { name: "CI", status: "completed", conclusion: "startup_failure" },
  ];
  const { elements, stages } = await setup(snapshot);
  assert.match(elements["summary-attention"].textContent, /2 failures observed/);
  assert.match(elements["attention-summary"].textContent, /1 failed run\(s\), 1 failed check\(s\), 0 waiting/);
  assert.doesNotMatch(elements["attention-summary"].textContent, /Unmapped/);
  stages[3].click();
  assert.match(elements["issue-flows"].textContent, /1 failed \/ 0 pending checks: CI/);
});

test("attention focus follows refreshed links or falls back when unavailable", async () => {
  const snapshot = fixture();
  const { elements, document, setFetch } = await setup(snapshot);
  const panel = elements["attention-summary"];
  const original = panel.querySelectorAll("a")[0];
  original.focus();
  await elements.refresh.click();
  assert.notEqual(document.activeElement, original);
  assert.equal(document.activeElement.href, original.href);
  snapshot.checks[7].data.check_runs[0].conclusion = "success";
  await elements.refresh.click();
  assert.equal(document.activeElement, elements["attention-title"]);

  snapshot.checks[7].data.check_runs[0].conclusion = "failure";
  await elements.refresh.click();
  panel.querySelectorAll("a")[0].focus();
  setFetch(async () => ({ ok: false, status: 503 }));
  await elements.refresh.click();
  assert.equal(document.activeElement, elements["attention-title"]);
});

test("timeline focus follows refreshed links or falls back when jobs become unavailable", async () => {
  const snapshot = fixture();
  snapshot.worker_jobs = { omitted: 0, runs: [{ run_id: 11, attempt: 1, jobs: [] }] };
  const { elements, document } = await setup(snapshot);
  const panel = elements["worker-timeline-content"];
  const original = panel.querySelectorAll("a")[0];
  original.focus();
  await elements.refresh.click();
  assert.notEqual(document.activeElement, original);
  assert.equal(document.activeElement.href, original.href);
  snapshot.worker_jobs = { runs: [], error: "Jobs unavailable." };
  await elements.refresh.click();
  assert.equal(document.activeElement, elements["worker-timeline-title"]);
});

test("pagination cannot make a failed snapshot refresh appear fresh", async () => {
  const snapshot = fixture();
  snapshot.runs.truncated = true;
  const { elements, stages, setFetch } = await setup(snapshot);
  stages[0].click();
  setFetch(async () => ({ ok: false, status: 503 }));
  await elements.refresh.click();
  setFetch(async () => ({
    ok: true, json: async () => ({ data: { workflow_runs: [] }, page: 2, truncated: false }),
  }));
  const more = [...elements["issue-flows"].querySelectorAll("button")]
    .find((button) => button.className === "load-more");
  await more.click();
  assert.match(elements["summary-freshness"].textContent, /Stale/);
  assert.match(elements["attention-summary"].textContent, /unknown/i);
  assert.match(elements.notice.textContent, /Refresh failed/);
});

test("job timeline shows observed attempts, phases and incomplete evidence as text", async () => {
  const snapshot = fixture();
  snapshot.worker_jobs = {
    omitted: 2,
    runs: [{
      run_id: 11, attempt: 2, truncated: true,
      jobs: [{ name: "<unsafe>", status: "in_progress", started_at: null, completed_at: null }],
    }, { run_id: 12, attempt: 1, error: "Unavailable" }],
  };
  const { elements } = await setup(snapshot);
  const timeline = elements["worker-timeline-content"];
  assert.match(timeline.textContent, /Attempt 2.*<unsafe>.*in progress.*unknown time/);
  assert.match(timeline.textContent, /share a time scale.*incomplete/);
  assert.match(timeline.textContent, /Unavailable.*2 active worker run/);
  assert.equal(timeline.querySelectorAll("img").length, 0);
});

test("pagination labels active workers without matching job attempts as unknown", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs[0].run_attempt = 1;
  snapshot.runs.truncated = true;
  snapshot.worker_jobs = { omitted: 0, runs: [{ run_id: 11, attempt: 1, jobs: [] }] };
  const { elements, stages, setFetch } = await setup(snapshot);
  stages[2].click();
  setFetch(async () => ({
    ok: true, json: async () => ({
      data: { workflow_runs: [{ id: 12, workflow_id: 2, status: "in_progress", run_attempt: 2 }] },
      page: 2, truncated: false,
    }),
  }));
  const more = [...elements["issue-flows"].querySelectorAll("button")]
    .find((button) => button.className === "load-more");
  await more.click();
  elements["journeys-view"].click();
  const timeline = elements["worker-timeline-content"];
  assert.match(timeline.textContent, /Job coverage is unknown for 1 loaded active worker/);
  assert.doesNotMatch(timeline.textContent, /Run history is incomplete/);
  snapshot.worker_jobs.runs.push({ run_id: 12, attempt: 1, jobs: [] });
  setFetch(async () => ({ ok: true, json: async () => snapshot }));
  await elements.refresh.click();
  assert.match(timeline.textContent, /Job coverage is unknown for 1 loaded active worker/);
  snapshot.worker_jobs.runs[1].attempt = 2;
  await elements.refresh.click();
  assert.doesNotMatch(timeline.textContent, /Job coverage is unknown/);
});

test("timeline bars use observed timestamps and ongoing jobs end at job check time", async () => {
  const snapshot = fixture();
  snapshot.generated_at = "2026-01-01T00:10:00Z";
  snapshot.worker_jobs = {
    omitted: 0,
    runs: [{
      run_id: 11, attempt: 1, checked_at: "2026-01-01T00:10:00Z", jobs: [
        { name: "First", status: "completed", conclusion: "success",
          started_at: "2026-01-01T00:00:00Z", completed_at: "2026-01-01T00:05:00Z" },
        { name: "Second", status: "in_progress",
          started_at: "2026-01-01T00:05:00Z", completed_at: null },
      ],
    }],
  };
  const { elements } = await setup(snapshot);
  const timeline = elements["worker-timeline-content"];
  const tracks = [...timeline.querySelectorAll("div")].filter((node) => node.className === "timeline-bar");
  assert.equal(tracks[0].style.marginLeft, "0%");
  assert.equal(tracks[0].style.width, "50%");
  assert.equal(tracks[1].style.marginLeft, "50%");
  assert.equal(tracks[1].style.width, "50%");
  assert.match(timeline.textContent, /Running when checked/);
});

test("HUD responsive and dark surfaces remain readable", () => {
  const css = fs.readFileSync(path.join(__dirname, "style.css"), "utf8");
  assert.equal(css.includes("min-width:701px") && css.includes("max-width:850px"), true);
  assert.equal(css.includes(':root[data-theme="dark"] #worker-timeline'), true);
  assert.equal(css.includes("flex-wrap:wrap"), true);
});

test("running indicator respects reduced motion", () => {
  const css = fs.readFileSync(path.join(__dirname, "style.css"), "utf8");
  assert.match(css, /prefers-reduced-motion:reduce[\s\S]*animation:none/);
});

test("selected map stages retain a distinct keyboard focus indicator", () => {
  const css = fs.readFileSync(path.join(__dirname, "style.css"), "utf8");
  assert.match(css, /\.map \.stage\.selected:focus-visible\{[^}]*outline:3px solid/);
});
