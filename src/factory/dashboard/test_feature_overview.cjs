"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("issue context and its focus survive refresh within the selected stage", async () => {
  const { elements, stages, document } = await setup();
  stages[0].click();
  const details = elements["issue-flows"].querySelectorAll("details")[0];
  const summary = details.children[0];
  details.open = true;
  details.events.toggle();
  summary.focus();
  await elements.refresh.click();
  const replacement = elements["issue-flows"].querySelectorAll("details")[0];
  assert.equal(replacement.open, true);
  assert.equal(document.activeElement, replacement.children[0]);
  assert.match(replacement.textContent, /inferred.*Factory Coding Worker.*PR #7/);
});

test("focus on a shared PR stays in the same issue context, then falls back", async () => {
  const snapshot = fixture();
  snapshot.issues.data.push({ number: 47, title: "Another issue", labels: [], pull_request: false });
  snapshot.pulls.data[0].issue_numbers = [46, 47];
  const { elements, stages, document } = await setup(snapshot);
  stages[0].click();
  const cards = () => [...elements["issue-flows"].querySelectorAll("article")]
    .filter((card) => card.dataset.issueNumber);
  const second = cards().find((card) => card.dataset.issueNumber === "47");
  const details = second.querySelectorAll("details")[0];
  details.open = true;
  details.events.toggle();
  const focused = [...details.querySelectorAll("a")].find((item) => item.href.endsWith("/pull/7"));
  focused.focus();
  await elements.refresh.click();
  const updated = cards().find((card) => card.dataset.issueNumber === "47");
  assert.equal(updated.contains(document.activeElement), true);
  assert.equal(document.activeElement.href, focused.href);
  snapshot.issues.data.pop();
  await elements.refresh.click();
  assert.equal(document.activeElement, elements["issue-flows-title"]);
});

test("shared issue context keeps focus and expansion on the same run", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs.push({
    id: 12, workflow_id: 2, run_attempt: 1, status: "in_progress",
    display_title: "Factory Coding Worker - Issue #46",
  });
  const { elements, document } = await setup(snapshot);
  const cards = () => [...elements["issue-flows"].querySelectorAll("article")]
    .filter((card) => card.dataset.focusKey?.startsWith("run:"));
  const second = cards().find((card) => card.dataset.focusKey === "run:12:1");
  const details = second.querySelectorAll("details")[0];
  details.open = true;
  details.events.toggle();
  details.children[0].focus();
  await elements.refresh.click();
  let updated = cards().find((card) => card.dataset.focusKey === "run:12:1");
  assert.equal(document.activeElement, updated.querySelectorAll("summary")[0]);
  assert.equal(cards().find((card) => card.dataset.focusKey.startsWith("run:11:"))
    .querySelectorAll("details")[0].open, false);
  const link = [...updated.querySelectorAll("a")].find((item) => item.href.endsWith("/issues/46"));
  link.focus();
  await elements.refresh.click();
  updated = cards().find((card) => card.dataset.focusKey === "run:12:1");
  assert.equal(updated.contains(document.activeElement), true);
  assert.equal(document.activeElement.href, link.href);
  snapshot.runs.data.workflow_runs.pop();
  await elements.refresh.click();
  assert.equal(document.activeElement, elements["issue-flows-title"]);
});

test("unavailable issue associations remain explicitly incomplete", async () => {
  const snapshot = fixture();
  snapshot.runs = { data: null, error: "Unavailable" };
  const { elements, stages } = await setup(snapshot);
  stages[0].click();
  assert.match(elements["issue-flows"].textContent, /Associations use loaded issues/);
});

test("stage selection and unavailable state remain visible after initial snapshot failure", async () => {
  const { elements, stages } = await setup(null);
  stages[0].click();
  assert.equal(stages[0].getAttribute("aria-pressed"), "true");
  assert.equal(elements["issue-flows-title"].textContent, "Find");
  assert.match(elements["issue-flows"].textContent, /unavailable/i);
});

test("attention separates approval gates from failed checks and marks stale data", async () => {
  const snapshot = fixture();
  snapshot.checks[7].data.check_runs = [{
    name: "factory-review", status: "completed", conclusion: "failure",
    review_outcome: "approval_required",
  }];
  const { elements, setFetch } = await setup(snapshot);
  assert.match(elements["attention-summary"].textContent, /Approval required · PR #7/);
  assert.match(elements["attention-summary"].textContent, /0 failed check/);
  snapshot.checks[7].truncated = true;
  await elements.refresh.click();
  assert.match(elements["attention-summary"].textContent, /first page loaded/i);
  setFetch(async () => ({ ok: false, status: 503 }));
  await elements.refresh.click();
  assert.match(elements.notice.textContent, /stale/i);
  assert.match(elements["attention-summary"].textContent, /Refresh failed/i);
});

test("attention includes undecided learning findings but not resolved dispositions", async () => {
  const snapshot = fixture();
  snapshot.issues.data.push(
    { number: 70, title: "Needs a decision", labels: [{ name: "learn" }] },
    { number: 71, title: "Already accepted", labels: [{ name: "learn" }, { name: "learn:accepted" }] },
  );
  const { elements } = await setup(snapshot);
  assert.match(elements["attention-summary"].textContent, /Review finding · #70/);
  assert.doesNotMatch(elements["attention-summary"].textContent, /#71/);
});

test("attention counts mapped failures and retains focus across refresh", async () => {
  const snapshot = fixture();
  snapshot.workflows.data.workflows.push({ id: 99, path: ".github/workflows/unmapped.yml" });
  snapshot.runs.data.workflow_runs = [
    { id: 21, workflow_id: 2, name: "Mapped startup failure", status: "completed", conclusion: "startup_failure" },
    { id: 22, workflow_id: 99, name: "Unmapped failure", status: "completed", conclusion: "failure" },
  ];
  snapshot.checks[7].data.check_runs = [{ name: "CI", status: "completed", conclusion: "startup_failure" }];
  const { elements, document } = await setup(snapshot);
  const panel = elements["attention-summary"];
  assert.match(panel.textContent, /1 failed run\(s\), 1 failed check\(s\)/);
  assert.doesNotMatch(panel.textContent, /Unmapped/);
  const original = panel.querySelectorAll("a")[0];
  original.focus();
  await elements.refresh.click();
  assert.notEqual(document.activeElement, original);
  assert.equal(document.activeElement.href, original.href);
});

test("failed refresh retains the observed count and reports stale data", async () => {
  const snapshot = fixture();
  snapshot.runs.truncated = true;
  const { elements, stages, setFetch } = await setup(snapshot);
  stages[0].click();
  setFetch(async () => ({ ok: false, status: 503 }));
  await elements.refresh.click();
  const more = [...elements["issue-flows"].querySelectorAll("button")]
    .find((button) => button.className === "load-more");
  assert.equal(more, undefined);
  assert.match(elements["attention-count"].textContent, /observed/);
  assert.match(elements["attention-summary"].textContent, /previous attention count/i);
  assert.match(elements.notice.textContent, /Refresh failed/);
});

test("unmatched job attempts remain unknown and phase names are literal text", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs[0].run_attempt = 1;
  snapshot.worker_jobs = { runs: [{ run_id: 11, attempt: 2, jobs: [{ name: "<unsafe>", status: "in_progress" }] }] };
  const { elements } = await setup(snapshot);
  assert.match(elements["issue-flows"].textContent, /Phase data unavailable/);
  snapshot.worker_jobs.runs[0].attempt = 1;
  await elements.refresh.click();
  assert.match(elements["issue-flows"].textContent, /<unsafe>/);
  assert.equal(elements["issue-flows"].querySelectorAll("img").length, 0);
});

test("phase timeline shows start order, status colors and full labels on focus", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs[0].run_attempt = 1;
  snapshot.worker_jobs = { runs: [{ run_id: 11, attempt: 1, jobs: [
    { id: 1, name: "Queued", status: "queued" },
    { id: 2, name: "Failed", status: "completed", conclusion: "failure", started_at: "2026-01-01T10:01:00Z", completed_at: "2026-01-01T10:02:00Z" },
    { id: 3, name: "Running", status: "in_progress", started_at: "2026-01-01T10:00:00Z" },
    { id: 4, name: "Succeeded", status: "completed", conclusion: "success", started_at: "2026-01-01T10:00:30Z", completed_at: "2026-01-01T10:01:30Z" },
  ] }] };
  const { elements, document } = await setup(snapshot);
  const track = elements["issue-flows"].querySelectorAll("ol")[0];
  assert.match(track.getAttribute("aria-label"), /overlapping phases/);
  const phases = [...track.querySelectorAll("li")];
  assert.deepEqual(phases.map((phase) => phase.getAttribute("aria-label")), [
    "Running: in progress", "Succeeded: success", "Failed: failure",
  ]);
  assert.deepEqual(phases.map((phase) => phase.className), [
    "stage-phase running", "stage-phase good", "stage-phase bad",
  ]);
  assert.equal(phases[0].getAttribute("tabindex"), "0");
  phases[0].focus();
  phases[0].events.focus();
  const detail = [...elements["issue-flows"].querySelectorAll("p")]
    .find((item) => item.className === "phase-detail");
  assert.equal(detail.textContent, "Running: in progress");
  phases[1].events.mouseenter();
  phases[1].events.mouseleave();
  assert.equal(detail.textContent, "Running: in progress");
  phases[1].events.mouseenter();
  phases[0].events.blur();
  assert.equal(detail.textContent, "Succeeded: success");
  phases[1].events.mouseleave();
  assert.equal(detail.textContent, "");
  phases[0].events.focus();
  await elements.refresh.click();
  assert.equal(document.activeElement.getAttribute("aria-label"), "Running: in progress");
});

test("phase focus follows job ID through reordering and falls back for ambiguous IDs", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs[0].run_attempt = 1;
  const jobs = [
    { id: 101, name: "First", status: "in_progress" },
    { id: 102, name: "Second", status: "in_progress" },
  ];
  snapshot.worker_jobs = { runs: [{ run_id: 11, attempt: 1, jobs }] };
  const { elements, document } = await setup(snapshot);
  elements["issue-flows"].querySelectorAll("li")[0].focus();
  jobs.reverse();
  await elements.refresh.click();
  assert.equal(document.activeElement.getAttribute("aria-label"), "First: in progress");
  jobs[1].id = 102;
  await elements.refresh.click();
  assert.equal(document.activeElement, elements["issue-flows-title"]);
  elements["issue-flows"].querySelectorAll("li")[0].focus();
  await elements.refresh.click();
  assert.equal(document.activeElement, elements["issue-flows-title"]);
});

test("visible run phases load progressively in bounded batches", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs = [];
  snapshot.workflows.data.workflows.push({ id: 4, path: ".github/workflows/factory-review-gate.yml" });
  const { elements, stages, setFetch } = await setup(snapshot);
  stages[4].click();
  snapshot.runs.data.workflow_runs = Array.from({ length: 11 }, (_, index) => ({
    id: index + 100, workflow_id: 4, run_attempt: 1, status: "in_progress",
  }));
  const pending = [];
  setFetch(async (url) => {
    if (url === "/api/snapshot") return { ok: true, json: async () => snapshot };
    if (url.startsWith("/api/run-phases?")) {
      return new Promise((resolve) => pending.push({ url, resolve }));
    }
    return { ok: true, json: async () => ({ enabled: false }) };
  });
  await elements.refresh.click();
  assert.equal(pending.length, 1);
  assert.equal((pending[0].url.match(/run=/g) || []).length, 5);
  assert.match(elements["issue-flows"].textContent, /Loading phases/);
  pending[0].resolve({ ok: true, json: async () => ({
    runs: Array.from({ length: 5 }, (_, i) => ({
      run_id: i + 100, attempt: 1, jobs: [{ name: `job-${i}`, status: "completed", conclusion: "success" }],
    })),
  }) });
  await new Promise(setImmediate);
  assert.match(elements["issue-flows"].textContent, /job-0: success/);
  assert.equal(pending.length, 2);
  pending[1].resolve({ ok: true, json: async () => ({
    runs: Array.from({ length: 5 }, (_, i) => ({
      run_id: i + 105, attempt: 1, jobs: [{ name: `job-${i + 5}`, status: "completed", conclusion: "success" }],
    })),
  }) });
  await new Promise(setImmediate);
  assert.match(elements["issue-flows"].textContent, /job-9: success/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /Loading phases/);
  assert.equal(pending.length, 2);
  const next = [...elements["issue-flows"].querySelectorAll("button")]
    .find((button) => button.getAttribute("aria-label") === "Next page of workflow runs");
  next.click();
  await new Promise(setImmediate);
  assert.equal(pending.length, 3);
  assert.match(pending[2].url, /run=110%3A1/);
  pending[2].resolve({ ok: true, json: async () => ({
    runs: [{ run_id: 110, attempt: 1, jobs: [{ name: "older-job", status: "completed", conclusion: "success" }] }],
  }) });
  await new Promise(setImmediate);
  assert.match(elements["issue-flows"].textContent, /older-job: success/);
});

test("phase reads retry budget omissions and discard results from before refresh", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs = [];
  const { elements, setFetch } = await setup(snapshot);
  snapshot.runs.data.workflow_runs = [{
    id: 11, workflow_id: 2, run_attempt: 1, status: "in_progress",
  }];
  const pending = [];
  setFetch(async (url) => {
    if (url === "/api/snapshot") return { ok: true, json: async () => snapshot };
    if (url.startsWith("/api/run-phases?")) {
      return new Promise((resolve) => pending.push(resolve));
    }
    return { ok: true, json: async () => ({ enabled: false }) };
  });
  await elements.refresh.click();
  assert.equal(pending.length, 1);
  await elements.refresh.click();
  await new Promise(setImmediate);
  assert.equal(pending.length, 2);
  pending[0]({ ok: true, json: async () => ({
    runs: [{ run_id: 11, attempt: 1, jobs: [{ name: "stale", status: "completed", conclusion: "success" }] }],
  }) });
  await new Promise(setImmediate);
  assert.doesNotMatch(elements["issue-flows"].textContent, /stale: success/);
  assert.equal(pending.length, 2);
  pending[1]({ ok: true, json: async () => ({
    runs: [{ run_id: 11, attempt: 1, error: "Job read budget exhausted." }],
  }) });
  await new Promise(setImmediate);
  assert.equal(pending.length, 3);
  pending[2]({ ok: true, json: async () => ({
    runs: [{ run_id: 11, attempt: 1, jobs: [{ name: "fresh", status: "completed", conclusion: "success" }] }],
  }) });
  await new Promise(setImmediate);
  assert.match(elements["issue-flows"].textContent, /fresh: success/);
});

test("phase queue drops hidden pages and does not retry after switching to Learn", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs = [];
  snapshot.workflows.data.workflows.push({ id: 4, path: ".github/workflows/factory-review-gate.yml" });
  const { elements, stages, setFetch } = await setup(snapshot);
  stages[4].click();
  snapshot.runs.data.workflow_runs = Array.from({ length: 11 }, (_, i) => ({
    id: i + 100, workflow_id: 4, run_attempt: 1, status: "in_progress",
  }));
  const pending = [];
  setFetch(async (url) => {
    if (url === "/api/snapshot") return { ok: true, json: async () => snapshot };
    if (url.startsWith("/api/run-phases?")) {
      return new Promise((resolve) => pending.push({ url, resolve }));
    }
    return { ok: true, json: async () => ({ enabled: false, runs: [], issues: [] }) };
  });
  await elements.refresh.click();
  const next = [...elements["issue-flows"].querySelectorAll("button")]
    .find((button) => button.getAttribute("aria-label") === "Next page of workflow runs");
  next.click();
  pending[0].resolve({ ok: true, json: async () => ({
    runs: Array.from({ length: 5 }, (_, i) => ({
      run_id: i + 100, attempt: 1, error: "Job read budget exhausted.",
    })),
  }) });
  await new Promise(setImmediate);
  assert.equal(pending.length, 2);
  assert.match(pending[1].url, /run=110%3A1/);
  assert.doesNotMatch(pending[1].url, /run=10[0-9]/);
  stages[6].click();
  pending[1].resolve({ ok: true, json: async () => ({
    runs: [{ run_id: 110, attempt: 1, error: "Job read budget exhausted." }],
  }) });
  await new Promise(setImmediate);
  assert.equal(pending.length, 2);
});

test("refresh keeps focused cached phases visible while revalidating", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs = [];
  snapshot.worker_jobs = { runs: [] };
  const { elements, document, setFetch } = await setup(snapshot);
  snapshot.runs.data.workflow_runs = [{
    id: 11, workflow_id: 2, run_attempt: 1, status: "in_progress",
  }];
  const pending = [];
  setFetch(async (url) => {
    if (url === "/api/snapshot") return { ok: true, json: async () => snapshot };
    if (url.startsWith("/api/run-phases?")) return new Promise((resolve) => pending.push(resolve));
    return { ok: true, json: async () => ({ enabled: false }) };
  });
  await elements.refresh.click();
  pending[0]({ ok: true, json: async () => ({
    runs: [{ run_id: 11, attempt: 1, jobs: [{ id: 87, name: "Agent", status: "in_progress" }] }],
  }) });
  await new Promise(setImmediate);
  elements["issue-flows"].querySelectorAll("li")[0].focus();
  await elements.refresh.click();
  assert.equal(document.activeElement.getAttribute("aria-label"), "Agent: in progress");
  assert.match(elements["issue-flows"].textContent, /Refreshing phases; previous data shown/);
  pending[1]({ ok: true, json: async () => ({
    runs: [{ run_id: 11, attempt: 1, jobs: [{ id: 87, name: "Agent", status: "completed", conclusion: "success" }] }],
  }) });
  await new Promise(setImmediate);
  assert.equal(document.activeElement.getAttribute("aria-label"), "Agent: success");
  await elements.refresh.click();
  pending[2]({ ok: false, status: 503 });
  await new Promise(setImmediate);
  assert.equal(document.activeElement.getAttribute("aria-label"), "Agent: success");
  assert.match(elements["issue-flows"].textContent, /Phase data unavailable:.*Previous data shown/);
});

test("run row omits elapsed time and attempt metadata", async () => {
  const snapshot = fixture();
  const run = snapshot.runs.data.workflow_runs[0];
  const recent = new Date(Date.now() - 150_000).toISOString();
  run.created_at = new Date(Date.now() - 172_800_000).toISOString();
  run.run_started_at = recent;
  run.run_attempt = 2;
  const { elements } = await setup(snapshot);
  assert.doesNotMatch(elements["issue-flows"].textContent, /2m elapsed/);
  delete run.run_started_at;
  await elements.refresh.click();
  assert.doesNotMatch(elements["issue-flows"].textContent, /elapsed/);
  run.created_at = recent;
  run.run_attempt = 1;
  await elements.refresh.click();
  assert.doesNotMatch(elements["issue-flows"].textContent, /2m elapsed/);
});

test("Learn run row omits elapsed time", async () => {
  const { elements, stages, setFetch } = await setup();
  setFetch(async () => ({ ok: true, json: async () => ({
    checked_at: new Date().toISOString(), issues: [], incomplete: false,
    runs: [{ id: 25, run_attempt: 2, status: "in_progress",
      created_at: new Date(Date.now() - 172_800_000).toISOString(),
      run_started_at: new Date(Date.now() - 150_000).toISOString() }],
    collection: { state: "unknown" },
  }) }));
  stages[6].click();
  await new Promise(setImmediate);
  assert.doesNotMatch(elements["issue-flows"].textContent, /2m elapsed/);
});

test("Learn displays only phases for its observed attempt", async () => {
  for (const [attempt, expected] of [[2, /collect: in progress/], [1, /Phase data unavailable/]]) {
    const { elements, stages, setFetch } = await setup();
    setFetch(async () => ({ ok: true, json: async () => ({
      checked_at: new Date().toISOString(), issues: [], incomplete: false,
      runs: [{ id: 25, run_attempt: 2, status: "in_progress" }],
      worker_job: { run_id: 25, attempt, jobs: [{ name: "collect", status: "in_progress" }] },
      collection: { state: "unknown" },
    }) }));
    stages[6].click();
    await new Promise(setImmediate);
    assert.match(elements["issue-flows"].textContent, expected);
  }
});

test("run usage is shown only for the matching attempt", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs[0].run_attempt = 1;
  snapshot.ai_usage = { runs: [{ run_id: 11, attempt: 2, aic: 2.5, input_tokens: 10, output_tokens: 5 }] };
  const { elements } = await setup(snapshot);
  assert.match(elements["issue-flows"].textContent, /AIC not reported/);
  snapshot.ai_usage.runs[0].attempt = 1;
  await elements.refresh.click();
  assert.match(elements["issue-flows"].textContent, /2\.5 AIC/);
  assert.match(elements["issue-flows"].textContent, /15 reported input \+ output tokens/);
  snapshot.runs.data.workflow_runs[0].run_attempt = 2;
  await elements.refresh.click();
  assert.match(elements["issue-flows"].textContent, /AIC not reported/);
});

test("run usage marks missing producer evidence as partial", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs[0].run_attempt = 1;
  snapshot.ai_usage = { runs: [{ run_id: 11, attempt: 1, aic: 2.5,
    input_tokens: 10, output_tokens: 5, incomplete: true }] };
  const { elements } = await setup(snapshot);
  assert.match(elements["issue-flows"].textContent, /2\.5 AIC/);
  assert.match(elements["issue-flows"].textContent, /15 reported input \+ output tokens · reported artifacts only/);
  snapshot.ai_usage.runs[0].output_tokens = null;
  await elements.refresh.click();
  assert.match(elements["issue-flows"].textContent, /2\.5 AIC.*Tokens not reported · reported artifacts only/);
});

test("known conventional workflows show that GH-AW usage is not tracked", async () => {
  const snapshot = fixture();
  snapshot.workflows.data.workflows.push({ id: 4, path: ".github/workflows/factory-review-gate.yml" });
  snapshot.runs.data.workflow_runs.push({
    id: 12, workflow_id: 4, run_attempt: 1, status: "in_progress",
  });
  const { elements, stages } = await setup(snapshot);
  stages[4].click();
  assert.match(elements["issue-flows"].textContent, /Non-GH-AW workflow.*AI usage not tracked/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /AIC not reported|Tokens not reported/);
  stages[2].click();
  assert.match(elements["issue-flows"].textContent, /AIC not reported.*Tokens not reported/);
});

test("Learn matches usage to an observed attempt and not an unknown or different attempt", async () => {
  for (const [attempt, expected] of [[1, /3\.0 AIC.*15 reported input \+ output tokens/], [2, /AIC not reported.*Tokens not reported/], [null, /AIC not reported.*Tokens not reported/]]) {
    const snapshot = fixture();
    snapshot.ai_usage = { runs: [{ run_id: 25, attempt: 1, aic: 3, input_tokens: 10, output_tokens: 5 }] };
    const { elements, stages, setFetch } = await setup(snapshot);
    setFetch(async () => ({ ok: true, json: async () => ({
      checked_at: new Date().toISOString(), issues: [], incomplete: false,
      runs: [{ id: 25, run_attempt: attempt, status: "in_progress" }],
      collection: { state: "unknown" },
    }) }));
    stages[6].click();
    await new Promise(setImmediate);
    assert.match(elements["issue-flows"].textContent, expected);
  }
});
