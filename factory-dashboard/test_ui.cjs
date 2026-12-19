"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class Element {
  constructor(tag = "div") {
    this.tag = tag;
    this.children = [];
    this.dataset = {};
    this.attributes = {};
    this.events = {};
    this.hidden = false;
    this.value = "0";
    this.classes = new Set();
    this.classList = {
      toggle: (name, enabled) => enabled ? this.classes.add(name) : this.classes.delete(name),
      add: (name) => this.classes.add(name),
    };
  }
  set textContent(value) { this.text = value; this.children = []; }
  get textContent() { return (this.text || "") + this.children.map((child) => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.text = ""; this.children = children; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, callback) { this.events[name] = callback; }
  click() { return this.events.click(); }
  focus() { this.ownerDocument.activeElement = this; }
}

function fixture() {
  const result = (data) => ({ data, checked_at: "2026-01-01T00:00:00Z", truncated: false });
  return {
    authenticated: false,
    generated_at: "2026-01-01T00:00:00Z",
    checkout_revision: "abc123",
    workflows: result({ workflows: [
      { id: 1, name: "Test-gap Researcher", state: "active", trigger: { events: ["schedule"], crons: ["25 4 * * 1-5"] } },
      { id: 2, name: "Factory Coding Worker", state: "active", trigger: { events: ["issues"], crons: [] } },
      { id: 3, name: "Pull Request Review Assistant", state: "disabled_manually", trigger: null },
    ] }),
    runs: result({ workflow_runs: [{ id: 11, workflow_id: 1, name: "Test-gap Researcher", status: "waiting", created_at: "2026-01-01T00:00:00Z" }] }),
    issues: result([{ number: 46, title: "<unsafe>", labels: [], pull_request: false }]),
    pulls: result([{ number: 7, title: "Test PR", draft: true }]),
    checks: { 7: result({ check_runs: [{ status: "completed", conclusion: "failure" }] }) },
    checks_limit_reached: false,
    worker_switch: { data: null, error: "Not available" },
  };
}

async function setup(snapshot = fixture()) {
  const ids = ["interval", "refresh", "notice", "attention", "attention-count", "running", "running-count", "workflows", "workflow-count", "stage-detail", "map-research", "map-issues", "map-worker", "map-review", "provenance"];
  const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
  const stages = ["research", "issues", "worker", "review", "merge"].map((stage) => {
    const node = new Element("button");
    node.dataset.stage = stage;
    return node;
  });
  const intervals = [];
  let fetchImpl = async () => ({ ok: true, json: async () => snapshot });
  const document = {
    getElementById: (id) => elements[id],
    createElement: (tag) => { const node = new Element(tag); node.ownerDocument = document; return node; },
    createTextNode: (text) => { const node = new Element("#text"); node.textContent = text; return node; },
    querySelectorAll: () => stages,
  };
  for (const node of Object.values(elements)) node.ownerDocument = document;
  const context = {
    document,
    fetch: (...args) => fetchImpl(...args),
    setInterval: (fn, delay) => { intervals.push({ fn, delay }); return intervals.length; },
    clearInterval: (id) => { if (id) intervals[id - 1].cleared = true; },
    Date,
    console,
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "app.js"), "utf8"), context);
  await new Promise(setImmediate);
  return { document, elements, stages, intervals, setFetch: (fn) => { fetchImpl = fn; } };
}

test("renders actual statuses and safely displays issue text", async () => {
  const { elements, stages } = await setup();
  assert.match(elements.workflows.textContent, /disabled manually/);
  assert.match(elements.attention.textContent, /waiting/);
  assert.match(elements.running.textContent, /waiting/);
  assert.match(elements.attention.textContent, /1 failed/);
  assert.match(elements.attention.textContent, /<unsafe>/);
  assert.match(elements.notice.textContent, /without a token/);
  stages[2].click();
  assert.match(elements["stage-detail"].textContent, /activation variable: unknown/);
  const firstWorkflow = elements.workflows.children[0];
  const button = firstWorkflow.children[0];
  button.click();
  assert.equal(firstWorkflow.children[1].hidden, false);
  assert.match(firstWorkflow.children[1].textContent, /25 4/);
});

test("shows incomplete and stale results rather than healthy status", async () => {
  const snapshot = fixture();
  snapshot.runs = { data: null, error: "HTTP 403" };
  const { elements, setFetch } = await setup(snapshot);
  assert.match(elements.notice.textContent, /Incomplete data: runs/);
  assert.match(elements.attention.textContent, /may be missing/);
  setFetch(async () => { throw new Error("offline"); });
  await elements.refresh.click();
  assert.match(elements.notice.textContent, /Displayed data is stale/);
});

test("auto-refresh is off until selected and uses the selected interval", async () => {
  const { elements, intervals } = await setup();
  assert.equal(intervals.length, 0);
  elements.interval.value = "30";
  elements.interval.events.change();
  assert.equal(intervals[0].delay, 30000);
  elements.interval.value = "10";
  elements.interval.events.change();
  assert.equal(intervals[0].cleared, true);
  assert.equal(intervals[1].delay, 10000);
  elements.interval.value = "0";
  elements.interval.events.change();
  assert.equal(intervals[1].cleared, true);
});

test("refresh preserves expanded workflows and the focused workflow control", async () => {
  const { document, elements, intervals } = await setup();
  const first = elements.workflows.children[0];
  first.children[0].click();
  first.children[0].focus();
  elements.interval.value = "10";
  elements.interval.events.change();
  await intervals[0].fn();

  const updated = elements.workflows.children[0];
  assert.equal(updated.children[1].hidden, false);
  assert.equal(updated.children[0].attributes["aria-expanded"], "true");
  assert.equal(document.activeElement, updated.children[0]);

  const workflowLink = updated.children[1].children.at(-1).children[0];
  workflowLink.focus();
  await intervals[0].fn();
  const refreshed = elements.workflows.children[0];
  assert.equal(document.activeElement, refreshed.children[1].children.at(-1).children[0]);
  assert.equal(refreshed.children[1].hidden, false);
});

test("refresh does not steal focus and falls back when a focused run link changes", async () => {
  const snapshot = fixture();
  const { document, elements, setFetch } = await setup(snapshot);
  const card = elements.workflows.children[0];
  card.children[0].click();
  const runLink = card.children[1].children.at(-1).children[2];
  runLink.focus();
  const next = fixture();
  next.runs.data.workflow_runs[0].id = 12;
  setFetch(async () => ({ ok: true, json: async () => next }));
  await elements.refresh.click();
  assert.equal(document.activeElement, elements.workflows.children[0].children[0]);

  elements.refresh.focus();
  await elements.refresh.click();
  assert.equal(document.activeElement, elements.refresh);
});
