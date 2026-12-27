"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { classifyWorkerScope, ownerApproved, validationSettings, checkReview, reviewTarget, publishReview } = require("./factory_review.cjs");
const MERGE_BASE = "a".repeat(40);

test("manual/relay refresh uses a validated PR number from trusted main only", async () => {
  const context = {
    eventName: "workflow_dispatch", ref: "refs/heads/main",
    payload: { inputs: { pull_request_number: "77" } },
  };
  assert.equal(await reviewTarget({ context }), 77);
  for (const value of [undefined, null, true, {}, ["77"], "0", "-1", "01", "1.5",
    " 77 ", "1e2", Number.MAX_SAFE_INTEGER + 1]) {
    await assert.rejects(reviewTarget({
      context: { ...context, payload: { inputs: { pull_request_number: value } } },
    }), /positive safe-integer/);
  }
  await assert.rejects(reviewTarget({
    context: { ...context, ref: "refs/heads/untrusted" },
  }), /execute from main/);
});

test("standard feature changes are standard scope; mixed and renamed elevated changes are elevated scope", () => {
  assert.equal(classifyWorkerScope([{ filename: "src/app/frontend/src/components/Widget.tsx" },
    { filename: "src/factory/dashboard/README.md" }]), "standard");
  assert.equal(classifyWorkerScope([{ filename: "src/app/backend/app/projects/__init__.py" }]), "standard");
  for (const filename of ["src/factory/dashboard/server.py", "src/app/backend/app/main.py",
    "src/app/frontend/src/App.tsx", "src/app/frontend/src/api.ts", "src/app/backend/app/project_routes.py",
    "src/app/backend/app/reports/routes.py", "src/app/backend/app/project_model.py",
    "src/app/backend/app/projects/routes.py", "src/app/backend/app/projects/models.py",
    "src/app/backend/app/projects/validation.py", "src/app/backend/app/projects/nested/routes.py",
    "src/app/backend/migrations/versions/0002.py", "src/app/frontend/package-lock.json", "src/app/backend/uv.lock"]) {
    assert.equal(classifyWorkerScope([{ filename: "src/factory/dashboard/app.js" }, { filename }]), "elevated");
    assert.equal(classifyWorkerScope([{ filename: "docs/old.md", previous_filename: filename }]), "elevated");
  }
});

test("legacy paths retain the same worker scope classification after relocation", () => {
  assert.equal(classifyWorkerScope([{ filename: "backend/app/projects/__init__.py" }]), "standard");
  for (const filename of ["factory-dashboard/server.py", "factory-dashboard/index.html",
    "frontend/src/App.tsx", "frontend/src/api.ts", "backend/app/project_routes.py",
    "factory-dashboard/ui_test_helpers.cjs", "frontend/index.html", "backend/app/main.py",
    "backend/app/projects/routes.py", "backend/migrations/versions/0002.py",
    "frontend/package.json", "frontend/package-lock.json", "backend/pyproject.toml", "backend/uv.lock"]) {
    assert.equal(classifyWorkerScope([{ filename }]), "elevated");
    assert.equal(classifyWorkerScope([{ filename: "docs/old.md", previous_filename: filename }]), "elevated");
  }
});

test("UX scenario fixtures distinguish standard features from mixed integration edits", () => {
  for (const files of [
    ["src/app/frontend/src/projects/Projects.tsx", "src/app/frontend/src/projects/api.ts"],
    ["src/app/frontend/src/projects/Projects.tsx", "src/app/frontend/src/projects/Projects.test.tsx"],
  ]) {
    assert.equal(classifyWorkerScope(files.map(filename => ({ filename }))), "standard");
  }
  for (const files of [
    ["src/app/frontend/src/projects/Projects.tsx", "src/app/backend/app/project_routes.py"],
    ["src/app/frontend/src/shell/AppShell.tsx", "src/app/frontend/src/App.tsx"],
  ]) {
    assert.equal(classifyWorkerScope(files.map(filename => ({ filename }))), "elevated");
  }
});

const approval = { id: 1, state: "APPROVED", commit_id: "head",
  submitted_at: "2026-12-19T20:00:00Z",
  user: { login: "jplane", type: "User" } };

test("sensitive review requires independent designated human approval on the current head", () => {
  assert.equal(ownerApproved([approval], "head", "github-actions[bot]"), true);
  assert.equal(ownerApproved([approval], "new-head", "github-actions[bot]"), false);
  assert.equal(ownerApproved([approval], "head", "jplane"), false);
  assert.equal(ownerApproved([{ ...approval, user: { login: "other", type: "User" } }],
    "head", "github-actions[bot]"), false);
  assert.equal(ownerApproved([{ ...approval, user: { login: "jplane", type: "Bot" } }],
    "head", "github-actions[bot]"), false);
  for (const state of ["DISMISSED", "CHANGES_REQUESTED"]) {
    assert.equal(ownerApproved([approval, { ...approval, id: 2, state,
      submitted_at: "2026-12-19T20:01:00Z" }],
      "head", "github-actions[bot]"), false);
  }
  assert.equal(ownerApproved([approval, { ...approval, id: 2, state: "COMMENTED" }],
    "head", "github-actions[bot]"), true);
});

test("decisive reviews follow submission time, not creation IDs or input order", () => {
  const approved = { ...approval, id: 20 };
  const requested = { ...approval, id: 10, state: "CHANGES_REQUESTED",
    submitted_at: "2026-12-19T20:01:00Z" };
  for (const reviews of [[approved, requested], [requested, approved]]) {
    assert.equal(ownerApproved(reviews, "head", "github-actions[bot]"), false);
  }
  const laterApproval = { ...approval, id: 5, submitted_at: "2026-12-19T20:02:00Z" };
  assert.equal(ownerApproved([laterApproval, requested, approved],
    "head", "github-actions[bot]"), true);
});

test("missing, invalid and ambiguous owner submission timestamps fail closed", () => {
  for (const submitted_at of [undefined, null, "", "invalid", "1", "2026-12-19", 1797710400000]) {
    assert.equal(ownerApproved([{ ...approval, submitted_at }],
      "head", "github-actions[bot]"), false);
    assert.equal(ownerApproved([approval, { ...approval, id: 2,
      state: "CHANGES_REQUESTED", submitted_at }],
    "head", "github-actions[bot]"), false);
  }
  assert.equal(ownerApproved([approval, { ...approval, id: 2, state: "CHANGES_REQUESTED" }],
    "head", "github-actions[bot]"), false);
  assert.equal(ownerApproved([approval, { ...approval, id: 2,
    submitted_at: "2026-12-19T15:00:00-05:00" }],
  "head", "github-actions[bot]"), false);
  assert.equal(ownerApproved([approval, { id: 2, state: "COMMENTED",
    user: approval.user }], "head", "github-actions[bot]"), true);
});

function fixture(files, reviews = [], nextHead = "head") {
  let calls = 0;
  const failures = [];
  const warnings = [];
  const pr = { head: { ref: "factory/issue-67", sha: "head" },
    base: { ref: "main", sha: "target-tip" }, state: "open",
    changed_files: files.length, user: { login: "github-actions[bot]" } };
  const summary = {
    addHeading() { return this; }, addRaw() { return this; }, async write() {},
  };
  const listFiles = Symbol("files"), listReviews = Symbol("reviews");
  return {
    failures, warnings, pr,
    context: { repo: { owner: "jplane", repo: "aw-test" },
      payload: { pull_request: { number: 67 } } },
    core: { info() {}, summary, warning(message) { warnings.push(message); },
      setFailed(message) { failures.push(message); } },
    github: {
      rest: { pulls: { listFiles, listReviews, async get() {
        calls += 1;
        return { data: calls === 1 ? pr : { ...pr, head: { ...pr.head, sha: nextHead } } };
      } } },
      async paginate(method) { return method === listFiles ? files : reviews; },
    },
  };
}

test("gate fails sensitive work without fresh approval and detects head races", async () => {
  const missing = fixture([{ filename: "src/factory/dashboard/server.py" }]);
  const blocked = await checkReview(missing);
  assert.equal(blocked.state, "approval_required");
  assert.match(blocked.messages[0], /approval/);
  const approved = fixture([{ filename: "src/factory/dashboard/server.py" }], [approval]);
  assert.deepEqual(await checkReview(approved), { state: "accepted", messages: [] });
  const raced = fixture([{ filename: "src/factory/dashboard/server.py" }], [approval], "new");
  const changed = await checkReview(raced);
  assert.equal(changed.state, "head_changed");
  assert.match(changed.messages[0], /head changed/);
});

test("gate rejects incomplete file evidence instead of defaulting to routine", async () => {
  const incomplete = fixture([{ filename: "src/factory/dashboard/app.js" }]);
  incomplete.pr.changed_files = 2;
  await assert.rejects(checkReview(incomplete), /incomplete/);
});

test("dependency proposals cannot modify validation commands or Python tool settings", async () => {
  const base = '[project]\ndependencies = ["old"]\n[tool.coverage.report]\nfail_under = 80\n';
  const deps = base.replace('"old"', '"new"');
  assert.equal(validationSettings("src/app/backend/pyproject.toml", base),
    validationSettings("src/app/backend/pyproject.toml", deps));
  assert.notEqual(validationSettings("src/app/backend/pyproject.toml", base),
    validationSettings("src/app/backend/pyproject.toml", base.replace("80", "0")));
  const unchanged = fixture([{ filename: "src/app/frontend/package.json" }], [approval]);
  unchanged.github.rest.repos = {
    async compareCommits({ base, head }) {
      assert.equal(base, "target-tip");
      assert.equal(head, "head");
      return { data: { merge_base_commit: { sha: MERGE_BASE } } };
    },
    async getContent({ ref }) {
    assert.notEqual(ref, "target-tip");
    return { data: { type: "file", encoding: "base64", content: Buffer.from(JSON.stringify({
      scripts: { test: "vitest" }, dependencies: { example: ref },
    })).toString("base64") } };
  } };
  await checkReview(unchanged);
  assert.deepEqual(unchanged.failures, []);
  unchanged.github.rest.repos.getContent = async ({ ref }) => ({
    data: { type: "file", encoding: "base64",
      content: Buffer.from(JSON.stringify({ scripts: { test: ref === MERGE_BASE ? "vitest" : "true" } }))
        .toString("base64") },
  });
  await assert.rejects(checkReview(unchanged), /protected validation settings/);
});

test("divergent target-branch validation updates do not block dependency-only PRs", async () => {
  const input = fixture([{ filename: "src/app/backend/pyproject.toml" }], [approval]);
  input.github.rest.repos = {
    async compareCommits() { return { data: { merge_base_commit: { sha: MERGE_BASE } } }; },
    async getContent({ ref }) {
      const floor = ref === "target-tip" ? 90 : 80;
      const dependency = ref === "head" ? "new" : "old";
      return { data: { type: "file", encoding: "base64",
        content: Buffer.from(`[project]\ndependencies = ["${dependency}"]\n[tool.coverage.report]\nfail_under = ${floor}\n`)
          .toString("base64") } };
    },
  };
  await checkReview(input);
  assert.deepEqual(input.failures, []);
  input.github.rest.repos.compareCommits = async () => ({ data: {} });
  await assert.rejects(checkReview(input), /merge base/);
});

test("legacy manifests still protect validation settings on older worker branches", async () => {
  for (const path of ["frontend/package.json", "backend/pyproject.toml"]) {
    const input = fixture([{ filename: path }], [approval]);
    let changeValidation = false;
    input.github.rest.repos = {
      async compareCommits() { return { data: { merge_base_commit: { sha: MERGE_BASE } } }; },
      async getContent({ path: requestedPath, ref }) {
        assert.equal(requestedPath, path);
        const changed = changeValidation && ref === "head";
        const content = path.endsWith("package.json")
          ? JSON.stringify({ scripts: { test: changed ? "true" : "vitest" } })
          : `[tool.coverage.report]\nfail_under = ${changed ? 0 : 80}\n`;
        return { data: { type: "file", encoding: "base64",
          content: Buffer.from(content).toString("base64") } };
      },
    };
    assert.equal((await checkReview(input)).state, "accepted");
    changeValidation = true;
    await assert.rejects(checkReview(input), /protected validation settings/);
  }
});

test("review signals are hints only; invalid or ambiguous PR associations fail closed", async () => {
  const context = { repo: { owner: "jplane", repo: "aw-test" }, eventName: "workflow_run",
    payload: { workflow_run: { event: "pull_request_review", pull_requests: [{ number: 67 }],
      conclusion: "failure" } } };
  assert.equal(await reviewTarget({ context }), 67);
  await assert.rejects(reviewTarget({ context: { ...context, eventName: "pull_request" } }),
    /Expected a PR event/);
  context.payload.workflow_run.pull_requests.push({ number: 68 });
  await assert.rejects(reviewTarget({ context }), /exactly one PR/);
  context.payload.workflow_run.pull_requests = [];
  await assert.rejects(reviewTarget({ context }), /association/);
  context.payload.workflow_run.head_repository = { full_name: "jplane/aw-test" };
  context.payload.workflow_run.head_branch = "factory/issue-67";
  const github = { rest: { pulls: { list: "list" } }, async paginate(method, args) {
    assert.equal(args.head, "jplane:factory/issue-67");
    return [{ number: 67 }];
  } };
  assert.equal(await reviewTarget({ context, github }), 67);
});

test("non-worker PRs receive a success check on their exact head without evaluating PR code", async () => {
  const input = fixture([]);
  input.pr.head.ref = "feat/example";
  input.context.eventName = "pull_request_target";
  const writes = [];
  input.github.rest.checks = {
    async create(args) { writes.push(args); return { data: { id: 1 } }; },
    async update(args) { writes.push(args); },
  };
  input.github.paginate = async () => { throw new Error("No factory file reads expected"); };
  await publishReview(input);
  assert.equal(writes[0].head_sha, "head");
  assert.equal(writes[1].conclusion, "success");
});

test("trusted publisher anchors decisions to the live PR head, not notifier output", async () => {
  const input = fixture([{ filename: "src/factory/dashboard/server.py" }], [approval]);
  input.context.eventName = "workflow_run";
  input.context.payload = { workflow_run: { event: "pull_request_review",
    pull_requests: [{ number: 67 }], head_sha: "untrusted-old-head", conclusion: "failure" } };
  input.context.runId = 123;
  const writes = [];
  input.github.rest.checks = {
    async create(args) { writes.push(args); return { data: { id: 7 } }; },
    async update(args) { writes.push(args); },
  };
  await publishReview(input);
  assert.equal(writes[0].head_sha, "head");
  assert.equal(writes[0].status, "in_progress");
  assert.equal(writes[1].check_run_id, 7);
  assert.equal(writes[1].conclusion, "success");
  assert.deepEqual(input.failures, []);
});

test("publisher preserves getter-backed repository context for routine and sensitive PRs", async () => {
  class RuntimeContext {
    get repo() { return { owner: "jplane", repo: "aw-test" }; }
  }
  for (const eventName of ["pull_request_target", "workflow_run", "workflow_dispatch"]) {
    for (const filename of ["src/factory/dashboard/app.js", "src/factory/dashboard/server.py"]) {
      const input = fixture([{ filename }], [approval]);
      input.context = Object.assign(new RuntimeContext(), {
        eventName,
        ref: "refs/heads/main",
        payload: eventName === "pull_request_target"
          ? { pull_request: { number: 67 } }
          : eventName === "workflow_dispatch"
          ? { inputs: { pull_request_number: "67" } }
          : { workflow_run: { event: "pull_request_review", pull_requests: [{ number: 67 }] } },
      });
      const assertRepo = (args) => {
        assert.equal(args.owner, "jplane");
        assert.equal(args.repo, "aw-test");
      };
      const get = input.github.rest.pulls.get;
      input.github.rest.pulls.get = async (args) => {
        assertRepo(args);
        return get(args);
      };
      const paginate = input.github.paginate;
      input.github.paginate = async (method, args) => {
        assertRepo(args);
        return paginate(method, args);
      };
      const updates = [];
      input.github.rest.checks = {
        async create(args) { assertRepo(args); return { data: { id: 1 } }; },
        async update(args) { assertRepo(args); updates.push(args); },
      };
      await publishReview(input);
      assert.equal(updates[0].conclusion, "success");
      assert.deepEqual(input.failures, []);
    }
  }
});

test("approval refresh updates the required decision without leaving a failed publisher job", async () => {
  const reviews = [];
  const input = fixture([{ filename: "src/factory/dashboard/server.py" }], reviews);
  input.context.eventName = "pull_request_target";
  const creates = [], updates = [];
  input.github.rest.checks = {
    async create(args) { creates.push(args); return { data: { id: creates.length } }; },
    async update(args) { updates.push(args); },
  };
  await publishReview(input);
  assert.deepEqual(input.failures, []);
  assert.equal(updates[0].conclusion, "failure");
  assert.match(updates[0].output.title, /Awaiting.*approval/);
  assert.match(input.warnings[0], /approval/);

  reviews.push(approval);
  input.context.eventName = "workflow_dispatch";
  input.context.ref = "refs/heads/main";
  input.context.payload = { inputs: { pull_request_number: "67" } };
  await publishReview(input);
  assert.deepEqual(creates.map((check) => check.head_sha), ["head", "head"]);
  assert.deepEqual(updates.map((check) => check.conclusion), ["failure", "success"]);
  assert.deepEqual(input.failures, []);
});

test("publisher blocks missing approval and surfaces API errors and head races", async () => {
  for (const mode of ["missing", "error", "race", "before-race"]) {
    const input = fixture([{ filename: "src/factory/dashboard/server.py" }],
      mode === "missing" ? [] : [approval], mode === "before-race" ? "new-head" : "head");
    input.context.eventName = "pull_request_target";
    const updates = [];
    input.github.rest.checks = {
      async create() { return { data: { id: 1 } }; },
      async update(args) { updates.push(args); },
    };
    if (mode === "error") input.github.paginate = async () => { throw new Error("API unavailable"); };
    if (mode === "race") {
      let reads = 0;
      input.github.rest.pulls.get = async () => ({ data: ++reads < 3 ? input.pr
        : { ...input.pr, head: { ...input.pr.head, sha: "new-head" } } });
    }
    await publishReview(input);
    assert.equal(updates[0].conclusion, "failure");
    if (mode === "missing") {
      assert.deepEqual(input.failures, []);
      assert.match(input.warnings[0], /approval/);
    } else {
      assert.ok(input.failures.length);
      assert.match(updates[0].output.title, mode === "race" ? /head changed/ : /evaluation failed/);
      if (mode.endsWith("race")) assert.match(updates[0].output.summary, /head changed/);
    }
  }
});

test("check publication errors propagate without reporting a completed successful check", async () => {
  for (const stage of ["create", "update"]) {
    const input = fixture([{ filename: "src/factory/dashboard/server.py" }], [approval]);
    input.context.eventName = "pull_request_target";
    let status;
    input.github.rest.checks = {
      async create(args) {
        if (stage === "create") throw new Error("Checks API unavailable");
        status = args.status;
        return { data: { id: 1 } };
      },
      async update() { throw new Error("Checks API unavailable"); },
    };
    await assert.rejects(publishReview(input), /Checks API unavailable/);
    assert.equal(status, stage === "create" ? undefined : "in_progress");
  }
});
