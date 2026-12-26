"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("10-second auto-refresh option is not offered", () => {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  assert.doesNotMatch(html, /value="10">10 seconds/);
});

test("HUD includes retained refresh and relay controls plus light/dark theme switch", () => {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  assert.match(html, /id="theme-toggle"/);
  assert.match(html, /id="refresh"/);
  assert.match(html, /id="interval"/);
  assert.match(html, /id="relay-state"/);
  assert.match(html, /metric-strip/);
  assert.equal((html.match(/metric-card/g) || []).length >= 5, true);
});

test("HUD keeps health in the rail and removes standalone journeys", () => {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  assert.doesNotMatch(html, /data-stage="observe"|id="journeys-view"/);
  assert.match(html, /id="health-title"/);
  assert.doesNotMatch(html, /· 2 open/);
  assert.match(html, /id="attention-count"/);
});

test("HUD labels partial usage and unknown measurements honestly", async () => {
  const snapshot = fixture();
  snapshot.ai_usage = {
    available: true,
    incomplete: true,
    aic: 2.5,
    input_tokens: null,
    output_tokens: null,
    cache_read_tokens: null,
  };
  const { elements } = await setup(snapshot);
  assert.match(elements["metric-ai"].textContent, /2\.5 AIC/);
  assert.match(elements["metric-ai-detail"].textContent, /Not available.*reported artifacts only/);
});

test("usage labels reported input and output without assuming cache semantics", async () => {
  const snapshot = fixture();
  snapshot.ai_usage = { available: true, incomplete: false, aic: 1,
    input_tokens: 10, output_tokens: 5, cache_read_tokens: 100 };
  const { elements } = await setup(snapshot);
  assert.match(elements["metric-ai-detail"].textContent, /15 reported input \+ output tokens/);
  assert.doesNotMatch(elements["metric-ai-detail"].textContent, /%|cache read/);
});

test("queue and active counts disclose truncated source pages", async () => {
  const snapshot = fixture();
  snapshot.factory_metrics = { ready: 1, active_runs: 1 };
  snapshot.issues.truncated = true;
  snapshot.runs.truncated = true;
  const { elements } = await setup(snapshot);
  assert.match(elements["metric-ready-detail"].textContent, /more available/);
  assert.match(elements["metric-active-detail"].textContent, /more available/);
});

test("HUD deduplicates action-required runs and reports unknown attention counts", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs = [
    { id: 21, workflow_id: 2, name: "Mapped", status: "waiting" },
  ];
  snapshot.checks_limit_reached = true;
  const { elements } = await setup(snapshot);
  assert.match(elements["attention-count"].textContent, /2 observed/);
  assert.match(elements["attention-summary"].textContent, /first 20 pull requests/);
});

test("auto-refresh is off until selected and uses the selected interval", async () => {
  const { elements, intervals } = await setup();
  assert.equal(intervals.length, 0);
  elements.interval.value = "30";
  elements.interval.events.change();
  assert.equal(intervals[0].delay, 30000);
  elements.interval.value = "60";
  elements.interval.events.change();
  assert.equal(intervals[0].cleared, true);
  assert.equal(intervals[1].delay, 60000);
  elements.interval.value = "0";
  elements.interval.events.change();
  assert.equal(intervals[1].cleared, true);
});

test("Find lists issues and Build lists Factory Coding Worker runs", async () => {
  const snapshot = fixture();
  const { elements, stages } = await setup(snapshot);
  stages[0].click();
  assert.match(elements["issue-flows"].textContent, /#46 <unsafe>/);
  assert.match(elements["issue-flows"].textContent, /Issue #46 context/);

  stages[2].click();
  assert.match(elements["issue-flows"].textContent, /Factory Coding Worker - Issue #46/);
  assert.match([...elements["issue-flows"].querySelectorAll("a")].map((link) => link.href).join(" "),
    /actions\/runs\/11/);
});

test("Build marks nonempty truncated phase lists as incomplete", async () => {
  const snapshot = fixture();
  snapshot.runs.data.workflow_runs[0].run_attempt = 1;
  snapshot.worker_jobs = {
    runs: [{
      run_id: 11, attempt: 1, truncated: true,
      jobs: [{ name: "Agent", status: "in_progress" }],
    }],
  };
  const { elements, stages } = await setup(snapshot);
  stages[2].click();
  assert.match(elements["issue-flows"].textContent, /Agent/);
  assert.match([...elements["issue-flows"].querySelectorAll("li")]
    .find((phase) => phase.textContent.startsWith("Agent: in progress")).getAttribute("aria-label"), /^Agent: in progress/);
  assert.match(elements["issue-flows"].textContent, /First 100 phases loaded; more are available/);
  snapshot.worker_jobs.runs[0].truncated = false;
  await elements.refresh.click();
  assert.match(elements["issue-flows"].textContent, /Agent/);
  assert.doesNotMatch(elements["issue-flows"].textContent, /Phase data incomplete/);
});

test("refresh shows pending state and suppresses a simultaneous request", async () => {
  const snapshot = fixture();
  const { elements, setFetch } = await setup(snapshot);
  let resolveFetch;
  let fetchCount = 0;
  setFetch((url) => {
    if (url.startsWith("/api/observe")) return Promise.resolve({ ok: true, json: async () => ({ enabled: false, window: "15m" }) });
    fetchCount++;
    return new Promise((resolve) => { resolveFetch = resolve; });
  });

  const first = elements.refresh.click();
  assert.equal(elements.refresh.disabled, true);
  assert.equal(elements.refresh.textContent, "Refreshing...");

  await elements.refresh.click();
  assert.equal(fetchCount, 1);

  resolveFetch({ ok: true, json: async () => snapshot });
  await first;
  assert.equal(elements.refresh.disabled, false);
  assert.equal(elements.refresh.textContent, "Refresh now");
});

test("refresh restores the idle label after success and failure", async () => {
  const snapshot = fixture();
  const { elements, setFetch } = await setup(snapshot);

  setFetch(async () => ({ ok: true, json: async () => snapshot }));
  await elements.refresh.click();
  assert.equal(elements.refresh.disabled, false);
  assert.equal(elements.refresh.textContent, "Refresh now");

  setFetch(async () => ({ ok: false, status: 503 }));
  await elements.refresh.click();
  assert.equal(elements.refresh.disabled, false);
  assert.equal(elements.refresh.textContent, "Refresh now");
  assert.match(elements.notice.textContent, /Refresh failed \(HTTP 503\).*stale/i);
});
