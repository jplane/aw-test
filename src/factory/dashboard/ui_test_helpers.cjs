"use strict";

const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const nodeListPrototype = {
  forEach(callback, thisArg) { Array.prototype.forEach.call(this, callback, thisArg); },
  item(index) { return this[index] || null; },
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
      toggle: (name, enabled) => enabled ? this.classes.add(name) : this.classes.delete(name),
      add: (name) => this.classes.add(name),
      remove: (name) => this.classes.delete(name),
    };
  }
  set textContent(value) { this.text = value; this.children = []; }
  get textContent() { return (this.text || "") + this.children.map((child) => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.text = ""; this.children = children; }
  get tagName() { return this.tag.toUpperCase(); }
  contains(node) { return this === node || this.children.some((child) => child.contains(node)); }
  querySelectorAll(tag) {
    const matches = [];
    for (const child of this.children) {
      if (child.tag === tag) matches.push(child);
      matches.push(...child.querySelectorAll(tag));
    }
    return nodeList(matches);
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  getAttribute(name) { return this.attributes[name] || null; }
  addEventListener(name, callback) { this.events[name] = callback; }
  click() { return this.events.click(); }
  focus() { if (!this.disabled) this.ownerDocument.activeElement = this; }
}

function fixture() {
  const result = (data) => ({ data, checked_at: "2026-01-01T00:00:00Z", truncated: false });
  return {
    authenticated: false,
    azure_links: {
      available: true,
      links: {
        application_insights: "https://portal.azure.com/app-insights",
        log_analytics: "https://portal.azure.com/log-analytics",
        container_apps: "https://portal.azure.com/container-apps",
      },
    },
    generated_at: "2026-01-01T00:00:00Z",
    checkout_revision: "abc123",
    workflows: result({ workflows: [
      { id: 1, name: "Issue Researcher", path: ".github/workflows/research-issue.lock.yml", state: "active", trigger: { events: ["schedule"], crons: ["25 4 * * 1-5"] } },
      { id: 2, name: "Factory Coding Worker", path: ".github/workflows/factory-coding-worker.lock.yml", state: "active", trigger: { events: ["issues"], crons: [] } },
      { id: 3, name: "Dashboard CI", path: ".github/workflows/dashboard-ci.yml", state: "active", trigger: null },
    ] }),
    runs: result({ workflow_runs: [{
      id: 11,
      workflow_id: 2,
      name: "Factory Coding Worker",
      display_title: "Factory Coding Worker - Issue #46",
      status: "in_progress",
      created_at: "2026-01-01T00:00:00Z",
      head_branch: "main",
      html_url: "https://github.com/jplane/aw-test/actions/runs/11",
    }] }),
    issues: result([{ number: 46, title: "<unsafe>", labels: [{ name: "factory:ready" }], pull_request: false }]),
    pulls: result([{ number: 7, title: "Test PR", draft: true, head_branch: "factory/issue-46", issue_numbers: [46] }]),
    checks: { 7: result({ check_runs: [{ status: "completed", conclusion: "failure" }] }) },
    checks_limit_reached: false,
    worker_switch: { data: null, error: "Not available" },
  };
}

async function setup(snapshot = fixture(), options = {}) {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map((match) => match[1]);
  const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
  const stages = ["find", "triage", "build", "verify", "review", "deploy", "learn"].map((stage) => {
    const node = new Element("button");
    node.dataset.stage = stage;
    return node;
  });
  const intervals = [];
  let fetchImpl = options.initialFetch || (async (url) => ({ ok: true, json: async () => url.startsWith("/api/observe")
    ? { enabled: false, window: "15m" } : snapshot }));
  const observers = [];
  class TestResizeObserver {
    constructor(callback) { this.callback = callback; this.targets = new Set(); observers.push(this); }
    observe(target) { this.targets.add(target); }
    disconnect() { this.targets.clear(); }
    resize(target, width) { if (this.targets.has(target)) this.callback([{ target, contentRect: { width } }]); }
  }
  const document = {
    getElementById: (id) => elements[id],
    createElement: (tag) => { const node = new Element(tag); node.ownerDocument = document; return node; },
    createTextNode: (text) => { const node = new Element("#text"); node.textContent = text; return node; },
    querySelectorAll: () => nodeList(stages),
  };
  for (const node of Object.values(elements)) node.ownerDocument = document;
  const context = {
    document,
    fetch: (...args) => fetchImpl(...args),
    setInterval: (fn, delay) => { intervals.push({ fn, delay }); return intervals.length; },
    clearInterval: (id) => { if (id) intervals[id - 1].cleared = true; },
    AbortController,
    ResizeObserver: TestResizeObserver,
    Date,
    console,
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "app.js"), "utf8"), context);
  await new Promise(setImmediate);
  return { document, elements, stages, intervals, observers, setFetch: (fn) => { fetchImpl = fn; } };
}

module.exports = { fixture, setup };
