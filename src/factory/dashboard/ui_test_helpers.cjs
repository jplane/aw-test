"use strict";

const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const nodeListPrototype = {
  forEach(callback, thisArg) {
    Array.prototype.forEach.call(this, callback, thisArg);
  },
  item(index) {
    return this[index] || null;
  },
  [Symbol.iterator]: Array.prototype[Symbol.iterator],
};

function nodeList(items) {
  const result = Object.assign(Object.create(nodeListPrototype), items);
  result.length = items.length;
  return result;
}

class Element {
  constructor(tag = "div") {
    this.tag = tag;
    this.children = [];
    this.dataset = {};
    this.attributes = {};
    this.style = {};
    this.events = {};
    this.hidden = false;
    this.value = "0";
    this.classes = new Set();
    this.classList = {
      toggle: (name, enabled) => (enabled ? this.classes.add(name) : this.classes.delete(name)),
      add: (name) => this.classes.add(name),
      remove: (name) => this.classes.delete(name),
    };
  }
  set textContent(value) {
    this.text = value;
    this.children = [];
  }
  get textContent() {
    return (this.text || "") + this.children.map((child) => child.textContent).join("");
  }
  append(...children) {
    this.children.push(...children);
  }
  replaceChildren(...children) {
    const active = this.ownerDocument.activeElement;
    if (active && active !== this && this.contains(active)) this.ownerDocument.activeElement = null;
    this.text = "";
    this.children = children;
  }
  get tagName() {
    return this.tag.toUpperCase();
  }
  contains(node) {
    return this === node || this.children.some((child) => child.contains(node));
  }
  querySelectorAll(selector) {
    const selectors = selector.split(",").map((part) => part.trim());
    const matches = [];
    for (const child of this.children) {
      if (selectors.includes(child.tag) || (selectors.includes("[data-key]") && "key" in child.dataset))
        matches.push(child);
      matches.push(...child.querySelectorAll(selector));
    }
    return nodeList(matches);
  }
  setAttribute(name, value) {
    this.attributes[name] = value;
  }
  getAttribute(name) {
    return this.attributes[name] || null;
  }
  addEventListener(name, callback) {
    this.events[name] = callback;
  }
  click() {
    return this.events.click();
  }
  showModal() {
    this.open = true;
  }
  close() {
    this.open = false;
  }
  focus() {
    if (!this.disabled) this.ownerDocument.activeElement = this;
  }
}

function fixture() {
  const now = Date.parse("2026-01-01T00:00:00Z") / 1000;
  const items = [
    [428, "Export project list", "backlog", 4320, "Untriaged"],
    [437, "Improve empty states", "backlog", 1440, "Untriaged"],
    [440, "Add keyboard shortcuts", "backlog", 180, "Untriaged"],
    [448, "Pin recent projects", "backlog", 12, "Untriaged"],
    [439, "Add project filters", "triage", 135, "Ready"],
    [436, "Retry relay delivery", "triage", 81, "Needs input", null, 11],
    [443, "Trim dashboard copy", "triage", 42, "Ready"],
    [441, "Save list preferences", "build", 24, "Worker active", null, 12],
    [444, "Sort archived projects", "build", 9, "Worker active", null, 13],
    [433, "Fix duplicate names", "validate", 159, "CI failed", 445],
    [438, "Paginate audit history", "validate", 38, "CI running", 446],
    [442, "Polish project search", "validate", 17, "Draft", 447],
    [431, "Restore a project", "approve", 66, "Optional review requested", 434],
  ].map(([number, title, stage, m, status, pr, run]) => ({
    number,
    title,
    stage,
    since: now - m * 60,
    status,
    pr,
    prs: pr ? [pr] : [],
    run,
    attempt: 1,
  }));
  const result = (data) => ({ data, checked_at: "2026-01-01T00:00:00Z", truncated: false });
  const runs = Array.from({ length: 12 }, (_, index) => ({
    at: now - (index + 0.5) * 7200,
    run_id: index + 1,
    attempt: 1,
    workflow: "Coding worker",
    aic: [128, 115, 139, 66, 83, 58, 112, 105, 62, 38, 51, 30][index],
    input_tokens: [170, 148, 175, 65, 95, 110, 84, 96, 168, 112, 51, 63][index] * 1000,
    output_tokens: 22800 + index * 1000,
  }));
  const total = (key) => runs.reduce((v, item) => v + item[key], 0);
  const usage = {
    aic: total("aic"),
    input_tokens: total("input_tokens"),
    output_tokens: total("output_tokens"),
  };
  const cycles = Array.from({ length: 7 }, (_, index) => {
    const at = now - index * 50400 - 1800;
    const seconds = [150, 198, 174, 246, 222, 294, 270][index] * 60;
    return { issue: 400 - index, prs: [410 - index], releases: [], at, start: at - seconds, seconds };
  });
  return {
    flow: {
      schema: 1,
      items,
      median: 13320,
      cycles,
      pending: [{ issue: 430, prs: [432] }],
      attention: [
        { issue: 433, pr: 445, action: "CI failed", reason: "Backend" },
        { issue: 436, run: 11, action: "Needs input" },
        { issue: 431, pr: 434, action: "Optional review requested" },
      ],
    },
    ai_usage: { ...usage, runs, by_workflow: [{ workflow: "Coding worker", ...usage }], available: true },
    factory_metrics: { deploys_24h: 6 },
    deployment_history: {
      count: 6,
      components: { app: { count: 4 }, dashboard: { count: 1 }, relay: { count: 1 } },
      events: ["app", "app", "relay", "app", "dashboard", "app"].map((component, i) => ({
        component,
        at: now - i * 14000,
      })),
    },
    relay: { enabled: true, state: "up" },
    authenticated: false,
    azure_links: {
      available: true,
      links: {
        ...Object.fromEntries(
          [
            "application_insights",
            "log_analytics",
            "container_apps",
            "monitor",
            "postgresql",
            "backend",
            "frontend",
            "dashboard",
            "relay",
          ].map((key) => [key, `https://portal.azure.com/#${key}`]),
        ),
      },
    },
    generated_at: "2026-01-01T00:00:00Z",
    checkout_revision: "abc123",
    workflows: result({
      workflows: [
        {
          id: 1,
          name: "Issue Researcher",
          path: ".github/workflows/research-issue.lock.yml",
          state: "active",
          trigger: { events: ["schedule"], crons: ["25 4 * * 1-5"] },
        },
        {
          id: 2,
          name: "Factory Coding Worker",
          path: ".github/workflows/factory-coding-worker.lock.yml",
          state: "active",
          trigger: { events: ["issues"], crons: [] },
        },
        {
          id: 3,
          name: "Dashboard CI",
          path: ".github/workflows/dashboard-ci.yml",
          state: "active",
          trigger: null,
        },
      ],
    }),
    runs: result({
      workflow_runs: [
        {
          id: 11,
          workflow_id: 2,
          name: "Factory Coding Worker",
          display_title: "Factory Coding Worker - Issue #46",
          status: "in_progress",
          created_at: "2026-01-01T00:00:00Z",
          head_branch: "main",
          html_url: "https://github.com/jplane/aw-test/actions/runs/11",
        },
      ],
    }),
    issues: result(items),
    pulls: result(
      items
        .filter((i) => i.pr)
        .map((i) => ({ number: i.pr, title: i.title, draft: i.status === "Draft", issue_numbers: [i.number] })),
    ),
    checks: Object.fromEntries(
      items
        .filter((i) => i.pr)
        .map((i) => [
          i.pr,
          result({
            check_runs: ["frontend", "backend", "dashboard", "factory-policy", "factory-validation"].map(
              (name, j) => ({
                id: i.pr * 10 + j,
                name,
                started_at: "2025-12-31T23:57:45Z",
                completed_at: "2025-12-31T23:59:57Z",
                status: "completed",
                conclusion: (i.pr === 445 && j === 1) || (i.pr === 434 && j === 4) ? "failure" : "success",
                review_outcome: i.pr === 434 && j === 4 ? "approval_required" : null,
              }),
            ),
          }),
        ]),
    ),
    checks_limit_reached: false,
    worker_switch: { data: null, error: "Not available" },
  };
}

function evidence(url) {
  const service = (request_rate, error_rate, p95_ms) => ({
    available: true,
    data: { request_rate, error_rate, p95_ms },
  });
  if (url.includes("/api/learn"))
    return {
      issues: [
        {
          number: 403,
          title: "Flaky tests cluster in backend CI",
          labels: ["learn:accepted"],
          state: "closed",
          last_evidence_at: "2025-12-31T22:00:00Z",
        },
        {
          number: 404,
          title: "Smaller PRs clear review faster",
          labels: ["learn:fixed"],
          state: "closed",
          last_evidence_at: "2025-12-30T22:00:00Z",
        },
      ],
    };
  if (url.includes("/api/run-phases")) return { runs: [] };
  return url.includes("source=factory")
    ? { services: { dashboard: service(1.2, 0, 94), relay: service(0.4, 0, 62) } }
    : { sources: { metrics: service(24.8, 0.0008, 186) } };
}

async function setup(snapshot = fixture(), options = {}) {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map((match) => match[1]);
  const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
  const intervals = [];
  let fetchImpl =
    options.initialFetch ||
    (async (url) => ({ ok: true, json: async () => (url === "/api/snapshot" ? snapshot : evidence(url)) }));
  const document = {
    documentElement: new Element("html"),
    getElementById: (id) => elements[id],
    createElement: (tag) => {
      const node = new Element(tag);
      node.ownerDocument = document;
      return node;
    },
    createTextNode: (text) => {
      const node = new Element("#text");
      node.textContent = text;
      return node;
    },
    createElementNS: (_, tag) => document.createElement(tag),
  };
  for (const node of Object.values(elements)) node.ownerDocument = document;
  const context = {
    document,
    location: { hash: options.hash || "" },
    history: { pushState() {}, replaceState() {} },
    window: { addEventListener() {} },
    URLSearchParams,
    fetch: (...args) => fetchImpl(...args),
    setInterval: (fn, delay) => {
      intervals.push({ fn, delay });
      return intervals.length;
    },
    clearInterval: (id) => {
      if (id) intervals[id - 1].cleared = true;
    },
    AbortController,
    Date,
    console,
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "app.js"), "utf8"), context);
  await new Promise(setImmediate);
  const controls = () => Array.from(elements["issue-flows"].querySelectorAll("button"));
  const stages = controls().filter((b) => b.dataset.key?.startsWith("stage-"));
  const control = (key) => controls().find((b) => b.dataset.key === key);
  return {
    document,
    elements,
    stages,
    intervals,
    control,
    setFetch: (fn) => {
      fetchImpl = fn;
    },
  };
}

module.exports = { fixture, setup, evidence };
