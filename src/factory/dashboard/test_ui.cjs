"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup, evidence } = require("./ui_test_helpers.cjs");

const text = (ui) => ui.elements["issue-flows"].textContent;
const tick = () => new Promise(setImmediate);

test("Flow opens Focus on the selected issue, stage tabs move and Age preserves selection", async () => {
  const ui = await setup();
  assert.equal(ui.stages.length, 5);
  assert.match(ui.control("stage-approve").textContent, /Finalize/);
  assert.doesNotMatch(ui.control("stage-approve").textContent, /optional/i);
  assert.equal(ui.control("issue-448"), undefined);
  ui.control("all-backlog").click();
  assert.ok(ui.control("issue-448"));
  ui.control("stage-validate").click();
  ui.control("issue-438").click();
  assert.equal(ui.control("issue-438").getAttribute("aria-pressed"), "true");
  ui.elements.age.click();
  assert.match(text(ui), /Under 30m/);
  ui.elements.focus.click();
  assert.equal(ui.control("issue-438").getAttribute("aria-pressed"), "true");
  ui.elements.flow.click();
  ui.control("attention-433-445").click();
  assert.equal(ui.control("issue-433").getAttribute("aria-pressed"), "true");
});

test("collector checkpoint remains visible across views and does not imply a browser refresh", async () => {
  const data = fixture();
  const ui = await setup(data);
  assert.match(ui.elements.notice.textContent, /Collector checkpoint: 2025-12-31 23:58 UTC/);
  ui.elements.age.click();
  assert.match(ui.elements.notice.textContent, /Collector checkpoint: 2025-12-31 23:58 UTC/);
  data.flow.checked = null;
  await ui.elements.refresh.click();
  assert.match(ui.elements.notice.textContent, /Collector checkpoint: Unavailable/);
});

test("Flow cards and Age chips expose the complete issue title as plain text", async () => {
  const data = fixture();
  const longTitle = 'Resolve "quoted" and <markup-like> text in a deliberately long issue title';
  data.flow.items.find((issue) => issue.number === 433).title = longTitle;

  const ui = await setup(data);
  assert.equal(ui.control("issue-433").getAttribute("title"), longTitle);

  ui.elements.age.click();
  assert.equal(ui.control("issue-433").getAttribute("title"), longTitle);
});

test("direct issue bookmark, check names and GitHub job links are head scoped and literal", async () => {
  const data = fixture();
  data.checks["445"].data.check_runs[0].name = "<em>untrusted</em>";
  data.checks["445"].truncated = true;
  const ui = await setup(data, { hash: "#view=focus&issue=433" });
  assert.match(text(ui), /<em>untrusted<\/em>/);
  assert.doesNotMatch(text(ui), /Partial/);
  const links = Array.from(ui.elements["issue-flows"].querySelectorAll("a"));
  assert.ok(links.some((l) => l.href.endsWith("/pull/445/checks?check_run_id=4450")));
  assert.equal(ui.elements["issue-flows"].querySelectorAll("em").length, 4);
});

test("Focus keeps review and CI blockers visible together when checks are partial", async () => {
  const data = fixture();
  data.pulls.data.find((pr) => pr.number === 445).changes_requested = true;
  data.checks["445"].error = "Interrupted read";
  data.flow.attention[0].reason = "Changes requested";
  data.flow.load_error = true;
  const ui = await setup(data, { hash: "#view=focus&issue=433" });
  assert.match(ui.control("attention-433-445").textContent, /CI failed.*Changes requested/);
  assert.match(text(ui), /PR 445.*Changes requested.*backend.*failure.*Some data could not be loaded/);
});

test("Focus labels a failed Copilot review as optional", async () => {
  const data = fixture();
  data.checks["445"].data.check_runs.push({
    name: "copilot-pull-request-reviewer",
    status: "completed",
    conclusion: "failure",
    optional_review: true,
  });
  const ui = await setup(data, { hash: "#view=focus&issue=433" });
  assert.match(text(ui), /copilot-pull-request-reviewer.*Optional review · failure/);
});

test("Focus identifies checks with unknown provenance", async () => {
  const data = fixture();
  data.checks["445"].data.check_runs.push({
    name: "Publish review decision",
    status: "completed",
    conclusion: "failure",
    provenance_unknown: true,
  });
  const ui = await setup(data, { hash: "#view=focus&issue=433" });
  assert.match(text(ui), /Publish review decision.*Unverified check · failure/);
});

test("age excludes untracked work from time buckets but keeps it accessible", async () => {
  const data = fixture();
  data.flow.items[0].since = null;
  const ui = await setup(data, { hash: "#view=age" });
  assert.equal(ui.control("issue-428"), undefined);
  ui.control("unknown").click();
  assert.match(ui.elements.dialog.textContent, /Export project list/);
});

test("unknown or inherited view names fall back to the board", async () => {
  for (const name of ["constructor", "toString", "__proto__", "missing"]) {
    const ui = await setup(fixture(), { hash: `#view=${name}` });
    assert.equal(ui.elements.hud.className, "board");
    assert.equal(ui.elements.flow.getAttribute("aria-pressed"), "true");
    assert.ok(ui.control("issue-440"));
  }
});

test("layout dispatch renders the board for unknown or inherited names", async () => {
  const ui = await setup();
  const board = ui.app.layout("flow").map((node) => node.textContent);
  for (const name of ["constructor", "toString", "__proto__", "hasOwnProperty", "missing", undefined]) {
    const nodes = ui.app.layout(name);
    assert.deepEqual(
      nodes.map((node) => node.textContent),
      board,
      String(name),
    );
  }
});

test("filters apply across layouts, and alerts can leave an unrelated filter", async () => {
  const ui = await setup();
  ui.elements.filter.value = "keyboard";
  ui.elements.filter.events.input();
  assert.ok(ui.control("issue-440"));
  assert.equal(ui.control("issue-433"), undefined);
  ui.elements.age.click();
  assert.equal(ui.control("issue-433"), undefined);
  ui.control("attention-433-445").click();
  assert.equal(ui.elements.filter.value, "");
  assert.ok(ui.control("issue-433"));
});

test("paging a busy queue changes the inspector and preserves selection after refresh", async () => {
  const data = fixture();
  for (let i = 1; i <= 9; i++) data.flow.items.push({ ...data.flow.items[0], number: i });
  const ui = await setup(data, { hash: "#view=focus&stage=backlog" });
  ui.control("next").click();
  assert.equal(ui.control("issue-7").getAttribute("aria-pressed"), "true");
  await ui.elements.refresh.click();
  assert.ok(ui.control("previous"));
  ui.control("previous").click();
  assert.ok(ui.control("issue-428"));
});

test("automatic refresh restores keyboard focus to replacement controls and links", async () => {
  const ui = await setup(fixture(), { hash: "#view=focus&issue=433" });
  ui.elements.interval.value = "30";
  ui.elements.interval.events.change();
  const main = ui.elements["issue-flows"];
  for (const find of [
    () => ui.control("issue-438"),
    () => main.querySelectorAll("select")[0],
    () => Array.from(main.querySelectorAll("a")).find((a) => a.href.endsWith("/pull/445/files")),
  ]) {
    const before = find();
    before.focus();
    await ui.intervals[0].fn();
    await tick();
    assert.ok(!main.contains(before));
    assert.ok(ui.document.activeElement === find(), "focus should follow the replacement element");
  }
});

test("refresh falls back to the issue panel only when its focused item disappears", async () => {
  const data = fixture();
  const ui = await setup(data);
  ui.elements.interval.value = "30";
  ui.elements.interval.events.change();
  ui.control("issue-428").focus();
  data.flow.items = data.flow.items.filter((item) => item.number !== 428);
  await ui.intervals[0].fn();
  await tick();
  assert.ok(ui.document.activeElement === ui.elements["issue-flows"]);
  ui.elements.filter.focus();
  await ui.intervals[0].fn();
  await tick();
  assert.ok(ui.document.activeElement === ui.elements.filter);
});

test("incomplete metrics have no partial label and missing values show a dash", async () => {
  const data = fixture();
  data.ai_usage.incomplete = true;
  data.ai_usage.input_tokens = null;
  data.deployment_history = { count: 0, components: { dashboard: { error: "Failed" } } };
  const ui = await setup(data);
  assert.match(ui.control("Tokens").textContent, /—/);
  assert.doesNotMatch(ui.control("Tokens").textContent, /Partial/);
  assert.match(ui.control("Deployments").textContent, /—.*— app · — factory/);
  ui.control("Deployments").click();
  assert.match(ui.elements.dialog.textContent, /Waiting to ship.*#430/);
  ui.control("Median cycle").click();
  assert.match(text(ui), /Time in stage/);
  assert.match(ui.elements.dialog.textContent, /3h 42m/);
});

test("any load failure shows one warning and keeps the loaded values", async () => {
  for (const change of [
    (s) => {
      s.ai_usage.error = "Could not load agent usage data.";
    },
    (s) => {
      s.flow.load_error = true;
    },
    (s) => {
      s.issues.error = "Unavailable";
    },
    (s) => {
      s.deployment_history.components.dashboard.error = "Failed";
    },
  ]) {
    const data = fixture();
    change(data);
    const ui = await setup(data);
    assert.match(ui.elements.notice.textContent, /Some data could not be loaded/);
    assert.doesNotMatch(ui.control("AI credits").textContent, /— AIC/);
    assert.match(ui.control("Median cycle").textContent, /3h 42m/);
    assert.match(ui.control("Deployments").textContent, /5 app · 1 factory/);
  }
  const limited = fixture();
  for (const source of ["issues", "pulls", "runs", "workflows"]) limited[source].truncated = true;
  limited.deployment_history.components.app.limit_reached = true;
  assert.doesNotMatch((await setup(limited)).elements.notice.textContent, /could not be loaded/);
});

test("history gaps still show the metrics that loaded without a warning", async () => {
  const data = fixture();
  data.flow.partial = data.flow.cycle_partial = data.flow.stale = true;
  data.flow.attention = [];
  const ui = await setup(data);
  assert.match(ui.control("Median cycle").textContent, /3h 42m/);
  assert.match(text(ui), /Nothing waiting/);
});

test("independent health query errors do not display old samples", async () => {
  const ui = await setup();
  assert.match(text(ui), /186 ms/);
  const requested = [];
  ui.setFetch(async (url) => {
    requested.push(url);
    if (url.includes("source=metrics")) throw new Error("unavailable");
    return { ok: true, json: async () => (url === "/api/snapshot" ? fixture() : evidence(url)) };
  });
  await ui.elements.refresh.click();
  await tick();
  assert.match(text(ui), /ApplicationUnavailable/);
  assert.doesNotMatch(text(ui), /186 ms/);
  const select = Array.from(ui.elements["issue-flows"].querySelectorAll("select"))[0];
  select.value = "24h";
  select.events.change();
  await tick();
  assert.doesNotMatch(text(ui), /186 ms/);
  assert.match(text(ui), /Unavailable.*94 ms/);
  assert.ok(requested.includes("/api/observe?source=factory&window=24h"));
  assert.ok(requested.includes("/api/observe?source=metrics&window=24h"));
});

test("refresh can recover from missing data and retains the current queue on a later failure", async () => {
  const unavailable = async () => ({ ok: false });
  const ui = await setup(fixture(), { initialFetch: unavailable });
  assert.match(ui.elements.notice.textContent, /unavailable/);
  ui.setFetch(async (url) => ({
    ok: true,
    json: async () => (url === "/api/snapshot" ? fixture() : evidence(url)),
  }));
  await ui.elements.refresh.click();
  ui.control("issue-431").click();
  ui.setFetch(unavailable);
  await ui.elements.refresh.click();
  assert.match(ui.elements.notice.textContent, /Some data could not be loaded/);
  assert.match(text(ui), /Restore a project/);
  assert.equal(ui.elements.refresh.disabled, false);
});

test("automatic refresh starts off and theme remains shared", async () => {
  const ui = await setup();
  assert.equal(ui.intervals.length, 0);
  ui.elements.interval.value = "30";
  ui.elements.interval.events.change();
  assert.equal(ui.intervals[0].delay, 30000);
  ui.elements.interval.value = "0";
  ui.elements.interval.events.change();
  assert.ok(ui.intervals[0].cleared);
  ui.elements.theme.click();
  ui.elements.age.click();
  assert.equal(ui.document.documentElement.getAttribute("data-theme"), "dark");
});

test("phase details and spend use the exact observed attempt, not another retry", async () => {
  const data = fixture();
  data.runs.data.workflow_runs[0].id = 12;
  data.runs.data.workflow_runs[0].run_attempt = 2;
  data.flow.items.find((i) => i.number === 441).attempt = 2;
  const ui = await setup(data);
  ui.setFetch(async (url) => {
    assert.equal(url, "/api/run-phases?run=12:2");
    return {
      ok: true,
      json: async () => ({
        runs: [
          { run_id: 12, attempt: 1, jobs: [{ name: "wrong" }] },
          {
            run_id: 12,
            attempt: 2,
            jobs: [
              {
                name: "Worker phase",
                status: "completed",
                started_at: "2025-12-31T23:57:00Z",
                completed_at: "2025-12-31T23:59:00Z",
              },
            ],
          },
        ],
      }),
    };
  });

  ui.control("issue-441").click();
  await tick();
  assert.match(text(ui), /Worker phase.*2m/);
  assert.doesNotMatch(text(ui), /wrong|attempt 2.*30 AIC/);
});

test("a workflow startup failure links to the failed run even before worker admission", async () => {
  const data = fixture();
  data.flow.attention = [];
  Object.assign(data.runs.data.workflow_runs[0], { status: "completed", conclusion: "startup_failure" });
  data.workflows = { data: null, error: "Unavailable" };
  const ui = await setup(data);
  const alert = ui.control("attention-11-0");
  assert.match(alert.textContent, /Failed to start/);
  alert.click();
  const links = Array.from(ui.elements.dialog.querySelectorAll("a"));
  assert.ok(links.some((l) => l.href.endsWith("/actions/runs/11")));
  data.flow.attention = [{ issue: 436, run: 11, action: "Worker failed to start" }];
  const linked = await setup(data);
  assert.equal(linked.control("attention-11-0"), undefined);
  assert.ok(linked.control("attention-436-0"));
});

test("a worker timeout links to the issue and does not duplicate the failed run", async () => {
  const data = fixture();
  const worker = data.flow.items.find((i) => i.number === 436);
  worker.status = "Worker timed out";
  data.flow.attention = [{ issue: worker.number, run: 11, action: worker.status }];
  Object.assign(data.runs.data.workflow_runs[0], { status: "completed", conclusion: "timed_out" });
  const ui = await setup(data);
  assert.equal(ui.control("attention-11-0"), undefined);
  const alert = ui.control("attention-436-0");
  assert.match(alert.textContent, /Worker timed out/);
  alert.click();
  assert.equal(ui.control("issue-436").getAttribute("aria-pressed"), "true");
  assert.match(text(ui), /Worker timed out/);
});

test("a superseded worker failure does not return as a standalone run alert", async () => {
  const data = fixture();
  data.flow.attention = [];
  data.flow.superseded_runs = [11];
  const old = data.runs.data.workflow_runs[0];
  Object.assign(old, { status: "completed", conclusion: "failure" });
  data.runs.data.workflow_runs.push({ ...old, id: 21 });
  const ui = await setup(data);
  assert.equal(ui.control("attention-11-0"), undefined);
  assert.ok(ui.control("attention-21-0"));
});

test("Learn decisions and workflow alerts are actionable without duplicating a worker failure", async () => {
  const data = fixture();
  data.runs.data.workflow_runs[0].status = "completed";
  data.runs.data.workflow_runs[0].conclusion = "failure";
  const issues = [
    { number: 41, title: "Needs review", state: "open", labels: [] },
    { number: 42, title: "Already accepted", state: "open", labels: ["learn:accepted"] },
  ];
  const ui = await setup(data, {
    initialFetch: async (url) => ({
      ok: true,
      json: async () => (url === "/api/snapshot" ? data : url === "/api/learn" ? { issues } : evidence(url)),
    }),
  });
  ui.control("attention").click();
  assert.match(ui.elements.dialog.textContent, /Needs review/);
  assert.doesNotMatch(ui.elements.dialog.textContent, /Already accepted/);
  assert.equal(ui.elements.dialog.textContent.split("Run 11").length, 2);
});

test("an earlier Learn success or failure cannot replace newer findings and attention", async () => {
  for (const fail of [false, true]) {
    const data = fixture();
    const findings = (title) => ({
      ok: true,
      json: async () => ({ issues: [{ number: 41, title, state: "open", labels: [] }] }),
    });
    const pending = Promise.withResolvers();
    const ui = await setup(data, {
      initialFetch: async (url) =>
        url === "/api/learn"
          ? pending.promise
          : { ok: true, json: async () => (url === "/api/snapshot" ? data : evidence(url)) },
    });
    ui.setFetch(async (url) =>
      url === "/api/learn"
        ? findings("Current finding")
        : { ok: true, json: async () => (url === "/api/snapshot" ? data : evidence(url)) },
    );
    await ui.elements.refresh.click();
    await tick();
    assert.match(text(ui), /Current finding/);
    if (fail) pending.reject(new Error("Late failure"));
    else pending.resolve(findings("Old finding"));
    await tick();
    assert.match(text(ui), /Current finding/);
    ui.control("attention").click();
    assert.match(ui.elements.dialog.textContent, /Current finding/);
  }
});

test("attention distinguishes an empty queue from failed sources", async () => {
  const clean = fixture();
  clean.flow.attention = [];
  assert.match(text(await setup(clean)), /Nothing waiting/);
  for (const change of [
    (s) => {
      s.runs.error = "Unavailable";
    },
    (s) => {
      s.workflows = { data: null, error: "Unavailable" };
    },
    (s) => {
      s.flow.load_error = true;
    },
  ]) {
    const data = fixture();
    data.flow.attention = [];
    change(data);
    const ui = await setup(data);
    assert.doesNotMatch(text(ui), /Nothing waiting/);
    assert.match(ui.control("attention").textContent, /—/);
    ui.control("attention").click();
    assert.match(ui.elements.dialog.textContent, /Some data could not be loaded/);
  }
  const failed = await setup(clean, {
    initialFetch: async (url) => ({
      ok: url !== "/api/learn",
      json: async () => (url === "/api/snapshot" ? clean : evidence(url)),
    }),
  });

  assert.doesNotMatch(text(failed), /Nothing waiting/);
  assert.match(failed.control("attention").textContent, /—/);
});

test("untracked security alerts use one attention entry and link to GitHub", async () => {
  const data = fixture();
  data.flow.items.find((issue) => issue.number === 433).security = true;
  data.flow.attention = [
    { security: true, action: "Security alerts need triage", reason: "3 untracked" },
  ];
  const ui = await setup(data, { hash: "#filter=status%3Asecurity" });
  assert.match(ui.control("issue-433").textContent, /Security/);
  assert.equal(ui.control("issue-438"), undefined);
  assert.match(ui.control("attention").textContent, /Needs attention\s*1/);
  ui.control("attention-security-0").click();
  assert.match(ui.elements.dialog.textContent, /GitHub Security.*3 untracked/);
});

test("deployment totals show app and dashboard counts without a relay", async () => {
  const ui = await setup(fixture());
  assert.match(text(ui), /5 app · 1 factory/);
});

test("deployment details support current and historical release images", async () => {
  for (const legacy of [false, true]) {
    const data = fixture();
    data.release = { data: { images: {
      "app-frontend": "frontend-digest",
      "app-backend": "backend-digest",
      "factory-dashboard": "dashboard-digest",
      ...(legacy ? { "factory-relay": "legacy-digest" } : {}),
    } } };
    const ui = await setup(data);
    ui.control("Deployments").click();
    const details = ui.elements.dialog.textContent;
    assert.match(details, /dashboard-digest/);
    if (legacy) assert.match(details, /factory-relay.*legacy-digest/);
    else assert.doesNotMatch(details, /factory-relay/);
  }
});

test("zero, missing and independently failed health samples stay distinct", async () => {
  const data = fixture();
  const ui = await setup(data, {
    initialFetch: async (url) => ({
      ok: true,
      json: async () => {
        if (url.includes("source=factory"))
          return { services: { dashboard: { available: true, data: {} } } };
        if (url.includes("source=metrics"))
          return {
            sources: { metrics: { available: true, data: { request_rate: 0, error_rate: 0, p95_ms: null } } },
          };
        return url === "/api/snapshot" ? data : evidence(url);
      },
    }),
  });
  assert.match(text(ui), /Application00%—Factory · DashboardNo samples/);
});

test("resource shortcuts use fixed Azure URLs and exclude foreign targets", async () => {
  const data = fixture();
  data.azure_links.links.relay = "https://untrusted.example/";
  const ui = await setup(data);
  ui.control("apps").click();
  const links = Array.from(ui.elements.dialog.querySelectorAll("a"));
  assert.equal(links.length, 3);
  assert.ok(links.every((link) => link.href.startsWith("https://portal.azure.com/#")));
});
