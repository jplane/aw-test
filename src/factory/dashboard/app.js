"use strict";

const paths = {
  mark: "M3 19V9l6 4V8l6 4V4h5v15H3Zm4-3h1m3 0h1m3 0h1",
  backlog: "M3 13l3-8h12l3 8v6H3zM3 13h5l2 3h4l2-3h5",
  triage: "M4 6h16M4 12h12M4 18h8m5-2 2 2 3-4",
  build: "m7 7-5 5 5 5M17 7l5 5-5 5M14 4l-4 16",
  validate: "M12 2 4 5v6c0 5 4 9 8 11 4-2 8-6 8-11V5zM8.5 12l2 2 5-5",
  approve: "M15 21H3v-2a6 6 0 0 1 12 0ZM13 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0Zm2.5 5 2 2 4-5",
  out: "M6 18 18 6M7 6h11v11",
  next: "m9 6 6 6-6 6",
  close: "M6 6l12 12M6 18 18 6",
  bad: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM9 9l6 6m0-6-6 6",
  ask: "M12 3 2 20h20L12 3Zm0 6v4m0 3v.1",
  clock: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM12 6v6l4 2",
  good: "m5 12 4 4L19 6",
  active: "M5 5a10 10 0 1 0 7-3M12 8l5 4-5 4z",
  review: "M5 3h14v14H9l-4 4zM9 8h6m-6 4h4",
  cloud: "M7 18a5 5 0 0 1-1-10 7 7 0 0 1 13 2 4 4 0 0 1-1 8z",
  monitor: "M2 12h5l3-8 4 16 3-8h5",
  box: "m12 2 9 5v10l-9 5-9-5V7zm0 20V12l9-5M3 7l9 5",
  data: "M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0",
  book: "M4 4h12a3 3 0 0 1 3 3v13H6a2 2 0 0 1-2-2zm0 14a2 2 0 0 1 2-2h13M8 8h7",
};

const publicationImages = Object.freeze(["app-frontend", "app-backend", "factory-dashboard", "factory-relay"]);
const repo = "https://github.com/jplane/aw-test";
const stages = ["backlog", "triage", "build", "validate", "approve"];
const views = { flow: "board", focus: "queue", age: "age" };
const $ = (id) => document.getElementById(id);
const valid = (n) => Number.isSafeInteger(n) && n > 0;
const title = (s) => (s === "approve" ? "Finalize" : s[0].toUpperCase() + s.slice(1));
const fmt = (n) => (Number.isFinite(n) ? n.toLocaleString("en-US", { maximumFractionDigits: 2 }) : "—");
const compact = (n) =>
  Number.isFinite(n) ? n.toLocaleString("en-US", { notation: "compact", maximumFractionDigits: 2 }) : "—";
const when = (t) =>
  Number.isFinite(t) ? new Date(t * 1000).toISOString().slice(0, 16).replace("T", " ") + " UTC" : "—";
const clock = () => Date.parse(snapshot.generated_at) / 1000;
let snapshot,
  findings,
  snapshotError = false,
  busy = false,
  interval;
let windowSize = "15m",
  healthData = {},
  healthVersion = 0,
  learnVersion = 0,
  learnLoading = false;
let view, stage, selected, page, filter;
const phases = new Map();

function node(tag, cls, ...children) {
  const result = document.createElement(tag);
  if (cls) result.className = cls;
  for (const child of children.flat()) {
    if (child != null && child !== false) {
      result.append(typeof child === "object" ? child : document.createTextNode(String(child)));
    }
  }
  return result;
}
const div = (cls, ...args) => node("div", cls, ...args);
const span = (cls, ...args) => node("span", cls, ...args);
const bold = (text) => node("b", "", text);
const small = (text) => node("small", "", text);
const gap = () => span("grow");
function button(cls, key, action, ...children) {
  const b = node("button", cls, ...children);
  b.dataset.key = key;
  b.type = "button";
  b.addEventListener("click", action);
  return b;
}
function svg(name, attrs) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, String(value));
  return el;
}
function icon(name) {
  const el = svg("svg", {
    viewBox: "0 0 24 24",
    "aria-hidden": true,
    fill: "none",
    stroke: "currentColor",
    "stroke-width": 1.9,
    "stroke-linejoin": "round",
    "stroke-linecap": "round",
  });
  el.append(svg("path", { d: paths[name] }));
  return el;
}
function link(label, url, mark) {
  if (!url || !(url.startsWith(repo + "/") || url.startsWith("https://portal.azure.com/#"))) return null;
  const a = node("a", "link", mark && icon(mark), label, icon("out"));
  a.href = url;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}
const gh = (label, path) => link(label, `${repo}/${path}`);
const issueLink = (id) => gh(`#${id}`, `issues/${id}`);
const prLink = (id) => gh(`PR ${id}`, `pull/${id}`);
const azureLink = (name, key, mark) => link(name, snapshot.azure_links?.links?.[key], mark);
function elapsed(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const m = Math.floor(seconds / 60);
  if (m < 1) return `${Math.floor(seconds)}s`;
  if (m < 60) return `${m}m`;
  if (m < 1440) return `${Math.floor(m / 60)}h` + (m % 60 ? ` ${m % 60}m` : "");
  return `${Math.floor(m / 1440)}d` + (m % 1440 >= 60 ? ` ${Math.floor((m % 1440) / 60)}h` : "");
}
const ageOf = (row) => (row.since ? clock() - row.since : null);
const items = () =>
  snapshot.flow.items.filter(
    (row) =>
      !filter || `#${row.number} ${row.title} ${row.status}`.toLowerCase().includes(filter.toLowerCase()),
  );
const list = (name) => items().filter((i) => i.stage === name);
const tone = (i) =>
  i.status.includes("failed") || i.status.includes("stopped") || i.status.includes("timed out")
    ? "bad"
    : i.stage === "approve" || ["Needs input", "Changes requested", "Check worker result"].includes(i.status)
      ? "ask"
      : i.stage === "build" || i.status === "CI running"
        ? "active"
        : "";
const tag = (i) => span(`tag ${tone(i)}`, tone(i) && icon(tone(i)), i.status);
const row = (...children) => div("row record", ...children);
const h2 = (...children) => node("h2", "row", ...children);
function modal(name, ...body) {
  const heading = h2(name);
  heading.id = "detail";
  const close = button("", "close", () => $("dialog").close(), icon("close"));
  close.setAttribute("aria-label", "Close");
  $("dialog").replaceChildren(div("row spread", heading, close), ...body.flat().filter(Boolean));
  $("dialog").showModal();
}

function chart(rows, seconds, key, color, aggregate) {
  const bins = Array.from({ length: 12 }, () => []);
  for (const r of rows) {
    const index = Math.min(11, Math.floor((1 - (clock() - r.at) / seconds) * 12));
    if (index >= 0 && Number.isFinite(key(r))) bins[index].push(key(r));
  }
  const values = bins.map((b) => (b.length ? aggregate(b) : null));
  if (!values.some(Number.isFinite)) return null;
  const graph = svg("svg", { viewBox: "0 0 96 32", "aria-hidden": true });
  const max = Math.max(...values, 0.001);
  values.forEach((v, i) => {
    if (v == null) return;
    const height = Math.max(2, (27 * v) / max);
    if (key === deploymentCount) {
      graph.append(
        svg("rect", { x: i * 8, y: 30 - height, width: 5, height, rx: 1.5, fill: `var(--${color})` }),
      );
      return;
    }
    const point = { x: 3 + i * 8, y: 30 - height };
    if (Number.isFinite(values[i - 1])) {
      graph.append(
        svg("line", {
          x1: point.x - 8,
          y1: 30 - Math.max(2, (27 * values[i - 1]) / max),
          x2: point.x,
          y2: point.y,
          stroke: `var(--${color})`,
          "stroke-width": 1.8,
        }),
      );
    }
    graph.append(svg("circle", { cx: point.x, cy: point.y, r: 1.5, fill: `var(--${color})` }));
  });
  return graph;
}
const sum = (a) => a.reduce((v, n) => v + n, 0);
const deploymentCount = () => 1;
function median(a) {
  a.sort((x, y) => x - y);
  return (a[Math.floor((a.length - 1) / 2)] + a[Math.floor(a.length / 2)]) / 2;
}
function tokens(u) {
  return Number.isFinite(u.input_tokens) && Number.isFinite(u.output_tokens)
    ? u.input_tokens + u.output_tokens
    : null;
}
function usageDetail() {
  const usage = snapshot.ai_usage;
  const error = usage.error && !usage.error.startsWith("No GH-AW runs") ? usage.error : null;
  modal(
    "Agent usage · 24h",
    row(bold(`${fmt(error ? null : usage.aic)} AIC`), `${fmt(error ? null : tokens(usage))} tokens`),
    error && row(error),
    ...usage.by_workflow.map((u) =>
      row(
        bold(u.workflow),
        gap(),
        `${fmt(u.aic)} AIC`,
        small(`${fmt(u.input_tokens)} in · ${fmt(u.output_tokens)} out`),
      ),
    ),
    row("Cache", small(`${fmt(usage.cache_read_tokens)} read · ${fmt(usage.cache_write_tokens)} written`)),
    ...usage.runs.map((r) =>
      row(
        gh(`${r.workflow} · ${r.attempt}`, `actions/runs/${r.run_id}/attempts/${r.attempt}`),
        r.issue && issueLink(r.issue),
        gap(),
        `${fmt(r.aic)} AIC`,
        small(`${fmt(tokens(r))} tokens`),
      ),
    ),
    row(gh("Workflow runs", "actions")),
  );
}
function cycleDetail() {
  navigate("age");
  modal(
    "Ready → deployed · 7d",
    row(
      bold(elapsed(snapshot.flow.cycle_error ? null : snapshot.flow.median)),
      snapshot.flow.cycle_error ? small(snapshot.flow.cycle_error) : `${snapshot.flow.cycles.length} issues`,
    ),
    ...snapshot.flow.cycles.map((c) =>
      row(
        issueLink(c.issue),
        c.prs.map(prLink),
        gap(),
        bold(elapsed(c.seconds)),
        small(`${when(c.start)} → ${when(c.at)}`),
        c.releases.map((r) => gh(r.component, `actions/runs/${r.publication}/attempts/${r.attempt}`)),
      ),
    ),
  );
}
function deployDetail() {
  const parts = snapshot.deployments?.components || {};
  const release = snapshot.release?.data;
  modal(
    "Deployments",
    node("h3", "", "Waiting to ship"),
    snapshot.flow.error && row(snapshot.flow.error),
    snapshot.flow.pending.length
      ? snapshot.flow.pending.map((p) => row(issueLink(p.issue), p.prs.map(prLink)))
      : !snapshot.flow.error && row("None observed"),
    node("h3", "", "Serving revisions"),
    ...["app", "dashboard"].map((name) =>
      row(
        bold(title(name)),
        parts[name]?.state || "—",
        (parts[name]?.revisions || []).map((r) => gh(r.revision, `commit/${r.source_sha}`)),
      ),
    ),
    node("h3", "", "Verified · 24h"),
    ...(snapshot.deployment_history?.events || []).map((r) =>
      row(
        title(r.component),
        small(when(r.at)),
        r.sha && gh(r.sha.slice(0, 8), `commit/${r.sha}`),
        r.publication && gh("Publication", `actions/runs/${r.publication}/attempts/${r.attempt}`),
      ),
    ),
    row(
      gh("Deploy runs", "actions/workflows/deploy-azure.yml"),
      gh("Publications", "actions/workflows/publish-images.yml"),
    ),
    release && node("h3", "", "Published images"),
    ...(release ? publicationImages.filter((name) => name in release.images).map((name) => row(name, span("meta", release.images[name]))) : []),
  );
}
function metrics() {
  const u = snapshot.ai_usage,
    f = snapshot.flow,
    d = snapshot.deployment_history;
  const component = (name) => d?.components?.[name]?.count;
  const counts = ["app", "dashboard"].map(component);
  const usageError = u.error && !u.error.startsWith("No GH-AW runs") ? u.error : null;
  const deploymentError =
    !d || ["app", "dashboard"].some((name) => !d.components?.[name] || d.components[name].error)
      ? "Could not load deployment data"
      : null;
  function stat(label, period, value, detail, action, graph) {
    return button(
      "metric",
      label,
      action,
      span(
        "",
        bold(span("", label, icon("next"))),
        node("em", "", period),
        node("strong", "", value),
        span("small", detail),
      ),
      graph,
    );
  }

  return node(
    "section",
    "metrics panel",
    stat(
      "AI credits",
      "24h",
      `${fmt(usageError ? null : u.aic)} AIC`,
      usageError || (u.available ? `${u.runs.length} agent runs` : "No samples"),
      usageDetail,
      !usageError && chart(u.runs, 86400, (r) => r.aic, "accent", sum),
    ),
    stat(
      "Tokens",
      "24h",
      compact(usageError ? null : tokens(u)),
      usageError || `${compact(u.input_tokens)} in · ${compact(u.output_tokens)} out`,
      usageDetail,
      !usageError && chart(u.runs, 86400, tokens, "violet", sum),
    ),
    stat(
      "Median cycle",
      "7d",
      elapsed(f.cycle_error ? null : f.median),
      f.cycle_error || `Ready → deployed · ${f.cycles.length} issues`,
      cycleDetail,
      !f.cycle_error && chart(f.cycles, 604800, (r) => r.seconds, "green", median),
    ),
    stat(
      "Deployments",
      "24h",
      !deploymentError && counts.some(Number.isFinite) ? fmt(snapshot.factory_metrics.deploys_24h) : "—",
      deploymentError || `${fmt(counts[0])} app · ${fmt(counts[1])} factory`,
      deployDetail,
      !deploymentError && chart(d?.events || [], 86400, deploymentCount, "green", sum),
    ),
  );
}

function alerts() {
  const result = [...snapshot.flow.attention];
  const workflows = new Set(
    (snapshot.workflows?.data?.workflows || [])
      .filter((w) => /\/(factory-|publish-images|deploy-azure|research-issue)/.test(w.path))
      .map((w) => w.id),
  );
  const seen = new Set([...result.map((a) => a.run), ...(snapshot.flow.superseded_runs || [])]);
  for (const run of runs()) {
    const startupFailed = run.conclusion === "startup_failure";
    if (!valid(run.id) || seen.has(run.id) || (!startupFailed && !workflows.has(run.workflow_id))) continue;
    if (
      startupFailed ||
      ["failure", "timed_out", "action_required"].includes(run.conclusion) ||
      run.status === "waiting"
    ) {
      result.push({
        action: startupFailed ? "Failed to start" : run.name || "Workflow",
        run: run.id,
        reason: startupFailed ? run.name : run.conclusion || run.status,
      });
      seen.add(run.id);
    }
  }
  for (const issue of findings?.issues || []) {
    if (
      issue.state === "open" &&
      !issue.labels.some((l) => /^learn:(accepted|fixed|duplicate|rejected|expected)$/.test(l))
    ) {
      result.push({ action: "Review finding", finding: issue.number, reason: issue.title });
    }
  }
  return result;
}
function alertButton(a) {
  const action = () => {
    if ($("dialog").open) $("dialog").close();
    const issue = snapshot.flow.items.find((i) => i.number === a.issue);
    if (issue) {
      filter = "";
      navigate("focus", issue.stage, issue.number);
    } else if (a.pr) modal(a.action, row(prLink(a.pr)));
    else if (a.finding) modal(a.action, row(issueLink(a.finding), a.reason));
    else if (a.run) modal(a.action, row(gh("Workflow run", `actions/runs/${a.run}`), a.reason));
    else activity();
  };
  const type = a.action.toLowerCase().includes("review")
    ? "review"
    : a.action.toLowerCase().includes("failed") ||
        a.action.includes("timed out") ||
        ["failure", "timed_out"].includes(a.reason)
      ? "bad"
      : "ask";
  const summary = [a.issue && `#${a.issue}`, a.pr && `PR ${a.pr}`, a.reason || (a.run && `Run ${a.run}`)]
    .filter(Boolean)
    .join(" · ");
  return button(
    "row",
    `attention-${a.issue || a.run || a.finding || "other"}-${a.pr || 0}`,
    action,
    span(`symbol ${type}`, icon(type === "review" ? "approve" : type)),
    span("", bold(a.action), small(summary)),
    gap(),
    icon("next"),
  );
}
function attention(vertical = false) {
  const all = alerts();
  const unavailable =
    snapshotError ||
    snapshot.flow.attention_partial ||
    !Array.isArray(snapshot.issues?.data) ||
    !Array.isArray(snapshot.pulls?.data) ||
    !Array.isArray(snapshot.runs?.data?.workflow_runs) ||
    !Array.isArray(snapshot.workflows?.data?.workflows) ||
    [snapshot.issues, snapshot.pulls, snapshot.runs, snapshot.workflows].some((source) => source.error || source.truncated) ||
    snapshot.flow.error ||
    snapshot.flow.read_error ||
    learnLoading ||
    !Array.isArray(findings?.issues) ||
    findings.incomplete;
  const count = unavailable ? (all.length ? `${all.length}+` : "—") : all.length;
  return node(
    "section",
    `${vertical ? "alert pad stack" : "attention"} panel`,
    h2(
      button(
        "row",
        "attention",
        () => modal("Needs attention", unavailable && small("Attention data unavailable"), ...all.map(alertButton)),
        "Needs attention",
        span("count bad", count),
        all.length > 3 && icon("next"),
      ),
    ),
    all.length ? all.slice(0, 3).map(alertButton) : small(unavailable ? "Attention data unavailable" : "Nothing waiting"),
  );
}

function health() {
  const select = node("select", "health-window");
  select.setAttribute("aria-label", "Health window");
  select.dataset.key = "window";
  for (const option of ["15m", "1h", "24h"]) select.append(node("option", "", option));
  select.value = windowSize;
  select.addEventListener("change", () => {
    windowSize = select.value;
    healthData = {};
    render();
    loadHealth();
  });
  const body = node("tbody", "");
  for (const [key, name] of [
    ["app", "Application"],
    ["dashboard", "Factory · Dashboard"],
  ]) {
    const status = healthData[key],
      m = status?.data;
    const empty = !status
      ? "Loading…"
      : status.error || !status.available
        ? "Unavailable"
        : !Number.isFinite(m?.request_rate)
          ? "No samples"
          : null;
    const value = (n, suffix = "") => (Number.isFinite(n) ? `${fmt(n)}${suffix}` : "—");
    const muted = node("td", "small", empty);
    muted.colSpan = 3;
    body.append(
      node(
        "tr",
        "",
        node("td", "", !empty && span("dot"), name),
        empty
          ? muted
          : [
              node("td", "", m.request_rate > 0 && m.request_rate < 0.01 ? "<0.01" : value(m.request_rate)),
              node("td", "", value(Number.isFinite(m.error_rate) ? m.error_rate * 100 : null, "%")),
              node("td", "", value(m.p95_ms, " ms")),
            ],
      ),
    );
  }
  return node(
    "section",
    "panel pad",
    div("row spread", h2("Service health", select), azureLink("Monitor", "monitor")),
    node(
      "table",
      "health",
      node(
        "thead",
        "",
        node(
          "tr",
          "",
          ["Service", "Rate /s", "Errors", "p95"].map((v) => node("th", "", v)),
        ),
      ),
      body,
    ),
  );
}
function azure() {
  const apps = () =>
    modal(
      "Container Apps",
      ...["backend", "frontend", "dashboard"].map((key) => row(azureLink(title(key), key, "box"))),
    );
  return node(
    "section",
    "panel pad azure",
    div("row spread", h2("Azure resources"), azureLink("All apps", "container_apps")),
    snapshot.azure_links?.available
      ? div(
          "resource",
          button("link", "apps", apps, icon("box"), "Container Apps", icon("next")),
          azureLink("PostgreSQL", "postgresql", "data"),
          azureLink("App Insights", "application_insights", "monitor"),
          azureLink("Log Analytics", "log_analytics", "book"),
        )
      : small("Not configured"),
  );
}
function insights() {
  const records = findings?.issues || [];
  return node(
    "section",
    "panel pad",
    div("row spread", h2("Latest insights"), gh("All findings", "issues?q=is%3Aissue+label%3Alearn")),
    records.length
      ? records
          .slice(0, 2)
          .map((i) =>
            button(
              "row spread insight",
              `finding-${i.number}`,
              () =>
                modal(
                  i.title,
                  row(issueLink(i.number), i.labels.join(" · ")),
                  row("Last evidence", when(Date.parse(i.last_evidence_at) / 1000)),
                  row(gh("Learner runs", "actions/workflows/factory-learn.lock.yml")),
                ),
              span("", bold(i.title), small(`${i.state} · ${when(Date.parse(i.last_evidence_at) / 1000)}`)),
              icon("next"),
            ),
          )
      : div("record small", findings?.issues ? "No findings" : "Findings unavailable"),
  );
}
const support = () => div("support", health(), azure(), insights());
const stageLabel = (name) => [
  span(`stage-icon ${name}`, icon(name)),
  title(name),
  span("count", list(name).length),
];
function pick(i) {
  navigate("focus", i.stage, i.number);
}
function card(i) {
  const card = button(
    `card panel ${tone(i)}-edge`,
    `issue-${i.number}`,
    () => pick(i),
    span("row spread meta", `#${i.number}`, span("", elapsed(ageOf(i)))),
    bold(i.title),
    span("row spread", tag(i), i.pr && small(`PR ${i.pr}`)),
  );
  card.setAttribute("title", i.title);
  return card;
}
function ageChip(i) {
  const chip = button(
    `chip ${tone(i) || "active"}`,
    `issue-${i.number}`,
    () => pick(i),
    span("row meta", `#${i.number}`, gap(), tone(i) && icon(tone(i)), elapsed(ageOf(i))),
    bold(i.title),
  );
  chip.setAttribute("title", i.title);
  return chip;
}
function board() {
  return [
    metrics(),
    attention(),
    div(
      "row title",
      node("h1", "", "Issue flow"),
      small(`${items().length} issues`),
      gap(),
      span("small row", icon("clock"), "Time in stage · Oldest first"),
    ),
    div(
      "lanes",
      stages.map((name) => {
        const rows = list(name);
        return node(
          "section",
          "lane",
          button(
            "row lane-heading",
            `stage-${name}`,
            () => navigate("focus", name, null),
            stageLabel(name),
            gap(),
            icon("next"),
          ),
          rows.length ? rows.slice(0, 3).map(card) : div("empty small", "—"),
          rows.length > 3 &&
            button(
              "link more",
              `all-${name}`,
              () => navigate("focus", name, null),
              `View all ${rows.length}`,
              icon("next"),
            ),
        );
      }),
    ),
    support(),
  ];
}
function ageMatrix() {
  const unknown = items().filter((i) => !i.since);
  const ranges = ["Under 30m", "30m – 2h", "2h – 24h", "1d or more"];
  const bucket = (i) => [1800, 7200, 86400, Infinity].findIndex((limit) => ageOf(i) < limit);
  const grid = node(
    "table",
    "matrix",
    node(
      "thead",
      "",
      node(
        "tr",
        "",
        ["Stage", ...ranges].map((r) => node("th", "", r)),
      ),
    ),
    node(
      "tbody",
      "",
      stages.map((name) =>
        node(
          "tr",
          "",
          node(
            "th",
            "",
            button("row", `stage-${name}`, () => navigate("focus", name, null), stageLabel(name)),
          ),
          ranges.map((_, k) => {
            const cell = list(name).filter((i) => i.since && bucket(i) === k);
            return node(
              "td",
              "",
              cell
                .slice(0, 3)
                .map(ageChip),
              cell.length > 3 &&
                button(
                  "link",
                  `more-${name}-${k}`,
                  () =>
                    modal(
                      `${title(name)} · ${ranges[k]}`,
                      cell.map((i) => row(issueLink(i.number), i.title, elapsed(ageOf(i)))),
                    ),
                  `+${cell.length - 3} more`,
                ),
            );
          }),
        ),
      ),
    ),
  );
  return [
    metrics(),
    div(
      "gridview",
      node(
        "section",
        "work panel",
        div(
          "pad row spread",
          node("h1", "", "Time in stage"),
          small(`${items().length} issues · Newest → Oldest`),
        ),
        grid,
        unknown.length > 0 &&
          button(
            "link pad",
            "unknown",
            () =>
              modal(
                "Unknown age",
                unknown.map((i) => row(issueLink(i.number), title(i.stage), i.title)),
              ),
            `${unknown.length} without stage timing`,
          ),
      ),
      node("aside", "stack", attention(true), insights()),
    ),
    div("bottom", health(), azure()),
  ];
}

const runs = () => snapshot.runs?.data?.workflow_runs || [];
function activity() {
  const active = runs()
    .filter((r) => r.status !== "completed")
    .filter((r) => valid(r.id));
  const enabled = snapshot.worker_switch?.data?.enabled;
  modal(
    "Activity",
    row(
      "Worker",
      enabled == null ? "—" : enabled ? "Enabled" : "Disabled",
    ),
    row("Snapshot", when(clock())),
    ...active.map((r) => row(gh(r.name, `actions/runs/${r.id}`), r.status)),
    row(gh("All runs", "actions"), gh("Learning", "actions/workflows/factory-learn.lock.yml")),
    ...(snapshot.workflows?.data?.workflows || []).map((w) =>
      row(gh(w.name, `actions/workflows/${w.id}`), w.state, small(w.trigger?.events?.join(", ") || "—")),
    ),
  );
}
function jobs(items, base) {
  return div(
    "jobs",
    items.map((job) => {
      const status = job.conclusion || job.status || "Unknown";
      const style =
        job.optional_review || job.provenance_unknown
          ? "review"
          : status === "success"
          ? "good"
          : ["failure", "startup_failure", "timed_out"].includes(status)
            ? "bad"
            : "review";
      const end = job.status === "in_progress" ? clock() * 1000 : Date.parse(job.completed_at);
      const duration = elapsed((end - Date.parse(job.started_at)) / 1000);
      const item = div(
        style,
        node(
          "b",
          "row",
          icon(style),
          valid(job.id) ? gh(job.name || "Check", base + job.id) : job.name || "Check",
        ),
        small(`${job.optional_review ? "Optional review · " : job.provenance_unknown ? "Unverified check · " : ""}${status} · ${duration}`),
      );
      item.title = [job.name, job.started_at, job.completed_at].filter(Boolean).join(" · ");
      return item;
    }),
  );
}
function runDetails(id, attempt) {
  const key = `${id}:${attempt}`;
  const u = snapshot.ai_usage.runs.find((r) => r.run_id === id && r.attempt === attempt);
  const live = runs().some((r) => r.id === id && r.run_attempt === attempt);
  if (live && !phases.has(key)) {
    phases.set(key, null);
    const generation = snapshot;
    read(`/api/run-phases?run=${key}`)
      .then((data) => data.runs?.find((r) => r.run_id === id && r.attempt === attempt))
      .catch(() => null)
      .then((value) => {
        if (snapshot !== generation) return;
        phases.set(key, value || { error: true });
        if (view === "focus" && selected && list(stage).find((i) => i.number === selected)?.run === id)
          render();
      });
  }
  const phase = phases.get(key);
  return div(
    "",
    row(
      gh(`Worker · attempt ${attempt}`, `actions/runs/${id}/attempts/${attempt}`),
      u && small(`${fmt(u.aic)} AIC · ${compact(tokens(u))} tokens`),
    ),
    phase?.jobs && jobs(phase.jobs, `actions/runs/${id}/job/`),
    phase?.error ? small("Could not load worker jobs") : null,
    phase?.truncated ? small("Job list exceeds the read limit") : null,
  );
}
function inspector(i) {
  const panel = div(
    "inspector",
    div("row spread", node("h3", "", issueLink(i.number), " · ", i.title), tag(i)),
    small(`In ${title(i.stage)} · ${elapsed(ageOf(i))}`),
  );
  for (const id of i.prs) {
    const pr = snapshot.pulls?.data?.find((p) => p.number === id);
    const result = snapshot.checks[String(id)];
    const checks = result?.data?.check_runs || [];
    panel.append(
      row(
        prLink(id),
        pr?.draft && small("Draft"),
        pr?.changes_requested && small("Changes requested"),
        pr?.title,
        gap(),
        gh("Changes", `pull/${id}/files`),
        gh("Checks", `pull/${id}/checks`),
      ),
      checks.length ? jobs(checks, `pull/${id}/checks?check_run_id=`) : small("Checks unavailable"),
    );
    if (result?.error && checks.length) panel.append(small("Could not load all checks"));
    if (result?.truncated) panel.append(small("Check list exceeds the read limit"));
  }
  if (i.merged?.length) panel.append(row("Merged", i.merged.map(prLink)));
  if (valid(i.run) && valid(i.attempt)) panel.append(runDetails(i.run, i.attempt));
  return panel;
}
function queue() {
  const rows = list(stage);
  const idx = rows.findIndex((i) => i.number === selected);
  if (idx >= 0) page = Math.floor(idx / 10);
  page = Math.max(0, Math.min(page, Math.ceil(rows.length / 10) - 1));
  const chosen = rows[idx >= 0 ? idx : page * 10];
  selected = chosen?.number;
  const tabs = node(
    "nav",
    "tabs",
    stages.map((name) => {
      const b = button("row", `stage-${name}`, () => navigate("focus", name, null), stageLabel(name));
      b.setAttribute("aria-pressed", String(name === stage));
      return b;
    }),
  );
  const table = node(
    "section",
    "work panel",
    tabs,
    div(
      "title row spread",
      node("h1", "", title(stage), small(`· ${rows.length} issues`)),
      span("small row", icon("clock"), "Oldest first"),
    ),
    div(
      "ticket label",
      ["Issue", "Context", "State", "In stage"].map((label) => span("", label)),
    ),
    rows.slice(page * 10, page * 10 + 10).map((i) => {
      const ticket = button(
        "ticket",
        `issue-${i.number}`,
        () => pick(i),
        node("b", "", span("meta", `#${i.number}`), i.title),
        span("small", i.pr ? `PR ${i.pr}` : i.run ? `Run ${i.run}` : "—"),
        tag(i),
        span("meta", elapsed(ageOf(i))),
      );
      ticket.setAttribute("aria-pressed", String(i === chosen));
      return ticket;
    }),
    rows.length > 10 &&
      div(
        "pad row spread",
        page > 0 && button("link", "previous", () => pick(rows[page * 10 - 10]), "Previous"),
        small(`${page + 1} / ${Math.ceil(rows.length / 10)}`),
        (page + 1) * 10 < rows.length && button("link", "next", () => pick(rows[page * 10 + 10]), "Next"),
      ),
    chosen ? inspector(chosen) : div("pad small", "No issues"),
  );
  return [
    metrics(),
    div(
      "workspace",
      div("stack", table, azure()),
      node("aside", "stack", attention(true), health(), insights()),
    ),
  ];
}

function render() {
  if (!snapshot) return;
  const active = document.activeElement;
  const main = $("issue-flows");
  const restore = main.contains(active);
  const current = snapshot.flow.items.find((i) => i.number === selected);
  if (current) stage = current.stage;
  $("hud").className = views[view];
  $("activity").textContent = "Activity";
  for (const id of Object.keys(views)) $(id).setAttribute("aria-pressed", String(view === id));
  $("notice").textContent = [
    `Collector checkpoint: ${Number.isFinite(snapshot.flow.checked) && snapshot.flow.checked > 0 ? when(snapshot.flow.checked) : "Unavailable"}`,
    snapshotError && "Snapshot refresh failed; showing previous data",
    snapshot.flow.error || snapshot.flow.cycle_error,
    snapshot.flow.read_error,
    snapshot.issues?.error && "Issues unavailable",
    snapshot.pulls?.error && "Pull requests unavailable",
    snapshot.checks_limit_reached && "Some pull request checks exceed the read limit",
  ]
    .filter(Boolean)
    .join(" · ");
  main.replaceChildren(...{ flow: board, focus: queue, age: ageMatrix }[view]());
  if (restore) {
    const target = Array.from(main.querySelectorAll("[data-key],a")).find((el) =>
      active.dataset.key ? el.dataset.key === active.dataset.key : active.href && el.href === active.href,
    );
    (target || main).focus({ preventScroll: true });
  }
}
function navigate(next, lane = stage, number = selected, replace = false) {
  view = next;
  stage = lane;
  selected = number;
  page = 0;
  $("filter").value = filter;
  const hash = new URLSearchParams({ view, stage });
  if (valid(number)) hash.set("issue", number);
  if (filter) hash.set("filter", filter);
  history[replace ? "replaceState" : "pushState"](null, "", `#${hash}`);
  render();
}
function restore() {
  const params = new URLSearchParams(location.hash.slice(1));
  view = Object.hasOwn(views, params.get("view")) ? params.get("view") : "flow";
  stage = stages.includes(params.get("stage")) ? params.get("stage") : "backlog";
  selected = Number(params.get("issue")) || null;
  page = 0;
  filter = (params.get("filter") || "").slice(0, 120);
  $("filter").value = filter;
  render();
}
async function read(url) {
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) throw new Error("Unavailable");
  return response.json();
}
async function loadHealth() {
  const version = ++healthVersion;
  await Promise.all(
    ["metrics", "factory"].map(async (source) => {
      let value;
      try {
        value = await read(`/api/observe?source=${source}&window=${windowSize}`);
      } catch {
        value = null;
      }
      if (version !== healthVersion) return;
      for (const key of source === "metrics" ? ["app"] : ["dashboard"]) {
        const result = key === "app" ? value?.sources?.metrics : value?.services?.[key];
        healthData[key] = result?.available ? result : { available: false };
      }
      render();
    }),
  );
}
async function loadLearn() {
  const version = ++learnVersion;
  learnLoading = true;
  const result = await read("/api/learn").catch(() => ({ incomplete: true }));
  if (version !== learnVersion) return;
  learnLoading = false;
  findings = result;
  render();
}
async function refresh() {
  if (busy) return;
  busy = true;
  $("refresh").disabled = true;
  $("refresh").textContent = "Refreshing…";
  loadHealth();
  loadLearn();
  try {
    const data = await read("/api/snapshot");
    if (data.flow?.schema !== 1) throw new Error("No flow");
    snapshot = data;
    phases.clear();
    snapshotError = false;
  } catch {
    snapshotError = true;
    $("notice").textContent = "Snapshot unavailable";
  } finally {
    busy = false;
    $("refresh").disabled = false;
    $("refresh").textContent = "Refresh";
    render();
  }
}
function theme(value) {
  document.documentElement.setAttribute("data-theme", value);
  $("theme").textContent = value === "dark" ? "Light" : "Dark";
}
$("brand").replaceChildren(icon("mark"), document.createTextNode("Factory"));
for (const name of Object.keys(views)) $(name).addEventListener("click", () => navigate(name));
$("filter").addEventListener("input", () => {
  filter = $("filter").value.slice(0, 120);
  navigate(view, stage, null, true);
});
$("theme").addEventListener("click", () => {
  const value = $("theme").textContent.toLowerCase();
  theme(value);
  try {
    localStorage.setItem("factory-theme", value);
  } catch {
    /* Storage disabled. */
  }
});
$("interval").addEventListener("change", () => {
  clearInterval(interval);
  const seconds = Number($("interval").value);
  if ([30, 60].includes(seconds)) interval = setInterval(refresh, seconds * 1000);
});
$("activity").addEventListener("click", () => {
  if (snapshot) activity();
});
$("refresh").addEventListener("click", refresh);
window.addEventListener("popstate", restore);
try {
  theme(localStorage.getItem("factory-theme") === "dark" ? "dark" : "light");
} catch {
  theme("light");
}
restore();
refresh();
