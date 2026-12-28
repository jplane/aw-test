import json
import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from check_worker_scope import blocked_paths

LOCK = (
    Path(__file__).resolve().parents[1] / "workflows/factory-coding-worker.lock.yml"
).read_text()


class WorkerScopeTest(unittest.TestCase):
    def test_feature_files_and_nested_tests(self):
        paths = [
            "src/app/frontend/src/projects/Projects.tsx",
            "src/app/frontend/src/projects/components/Empty.test.tsx",
            "src/app/frontend/src/projects/components/Empty.module.css",
            "src/app/frontend/src/projects/format.ts",
            "src/app/backend/app/projects/validation.py",
            "src/app/backend/tests/projects/test_projects.py",
            "src/app/backend/tests/projects/paging/test_order.py",
            "src/factory/dashboard/app.js",
            "src/factory/dashboard/style.css",
            "src/factory/dashboard/features/workflows.py",
            "src/factory/dashboard/features/nested/view.py",
            "src/factory/dashboard/test_feature_workflows.py",
            "src/factory/dashboard/test_feature_ui.cjs",
        ]
        self.assertEqual(list(blocked_paths(LOCK, paths)), [])

    def test_mixed_patch_reports_only_the_protected_app_test(self):
        paths = [
            "src/app/frontend/src/projects/Projects.tsx",
            "src/app/frontend/src/projects/Projects.test.tsx",
            "src/app/frontend/src/App.security.test.tsx",
        ]
        self.assertEqual(
            list(blocked_paths(LOCK, paths)), ["src/app/frontend/src/App.security.test.tsx"]
        )

    def test_ux_scenarios_fit_the_published_boundaries(self):
        scenarios = {
            "form feedback #128": [
                "src/app/frontend/src/projects/Projects.tsx",
                "src/app/frontend/src/projects/Projects.test.tsx",
                "src/app/frontend/src/projects/api.ts",
            ],
            "list discovery #129": [
                "src/app/frontend/src/projects/Projects.tsx",
                "src/app/backend/app/projects/__init__.py",
                "src/app/backend/app/project_routes.py",
            ],
            "app shell #130": [
                "src/app/frontend/src/shell/AppShell.tsx",
                "src/app/frontend/src/shell/AppShell.test.tsx",
                "src/app/frontend/src/App.tsx",
            ],
            "delete dialog #131": [
                "src/app/frontend/src/projects/Projects.tsx",
                "src/app/frontend/src/projects/Projects.test.tsx",
            ],
        }
        for scenario, paths in scenarios.items():
            with self.subTest(scenario=scenario):
                self.assertEqual(list(blocked_paths(LOCK, paths)), [])

    def test_tier_one_and_two_files_are_publishable(self):
        paths = [
            "src/app/frontend/src/components/Widget.tsx",
            "src/app/frontend/src/projects/global.css",
            "src/app/frontend/src/App.tsx",
            "src/app/frontend/src/api.ts",
            "src/app/frontend/index.html",
            "src/app/frontend/package.json",
            "src/app/frontend/package-lock.json",
            "src/app/backend/app/main.py",
            "src/app/backend/app/project_model.py",
            "src/app/backend/app/project_routes.py",
            "src/app/backend/app/reports/routes.py",
            "src/app/backend/tests/test_feature_reports.py",
            "src/app/backend/migrations/versions/0002_reports.py",
            "src/app/backend/pyproject.toml",
            "src/app/backend/uv.lock",
            "src/factory/dashboard/server.py",
            "src/factory/dashboard/index.html",
            "src/factory/dashboard/test_ui.cjs",
            "src/factory/dashboard/ui_test_helpers.cjs",
            "src/factory/dashboard/README.md",
            "README.md",
            "docs/DEVELOPMENT.md",
        ]
        self.assertEqual(list(blocked_paths(LOCK, paths)), [])

    def test_auth_security_and_automation_stay_out(self):
        paths = [
            "src/app/frontend/src/main.tsx",
            "src/app/frontend/src/App.test.tsx",
            "src/app/frontend/src/App.security.test.tsx",
            "src/app/frontend/src/api.security.test.ts",
            "src/app/frontend/src/AppRoot.test.tsx",
            "src/app/frontend/public/auth-popup.html",
            "src/app/frontend/src/projects/package.json",
            "src/app/frontend/vite.config.ts",
            "src/app/frontend/eslint.config.js",
            "src/app/backend/app/auth.py",
            "src/app/backend/app/config.py",
            "src/app/backend/app/db.py",
            "src/app/backend/tests/test_auth.py",
            "src/app/backend/tests/test_project_access.py",
            "src/app/backend/tests/conftest.py",
            "src/app/backend/tests/projects/conftest.py",
            ".github/workflows/backend-ci.yml",
            ".github/aw/factory_review.cjs",
            ".github/CODEOWNERS",
            "src/factory/relay/relay.py",
            "src/factory/relay/test_relay.py",
            "src/factory/relay/Dockerfile",
            ".dockerignore",
            "src/factory/dashboard/relay_status.py",
            "src/factory/dashboard/test_relay_status.py",
            "AGENTS.md",
            "docs/factory/worker-scope.md",
            "src/factory/dashboard/start.local.sh.example",
            "src/factory/dashboard/start.local.sh",
            "src/factory/dashboard/test_dashboard.py",
            "src/factory/dashboard/test_security.cjs",
            "src/factory/dashboard/features/package.json",
            "src/factory/dashboard/test_feature_security.js",
            "src/app/frontend/.env.example",
        ]
        self.assertEqual(list(blocked_paths(LOCK, paths)), paths)

    def test_manifest_and_documentation_exceptions_are_exact(self):
        paths = [
            "src/factory/dashboard/features/README.md",
            "src/app/frontend/src/projects/README.md",
            "src/app/frontend/src/projects/package.json",
            "src/app/backend/app/projects/pyproject.toml",
            "docs/factory/README.md",
        ]
        self.assertEqual(list(blocked_paths(LOCK, paths)), paths)

    def test_worker_switch_is_checked_at_admission_and_before_publication(self):
        self.assertNotIn("FACTORY_TIERED_SCOPE_ENABLED", LOCK)
        self.assertIn("vars.FACTORY_CODING_WORKER_ENABLED == 'true'", LOCK)
        self.assertEqual(LOCK.count('process.env.FACTORY_WORKER_ENABLED !== "true"'), 2)

    def test_automation_credentials_are_confined_to_trusted_jobs(self):
        agent = LOCK.split("\n  agent:\n", 1)[1].split("\n  conclusion:\n", 1)[0]
        conclusion = LOCK.split("\n  conclusion:\n", 1)[1].split("\n  detection:\n", 1)[0]
        recheck = LOCK.split("\n  recheck_issue:\n", 1)[1].split(
            "\n  record_publication:\n", 1
        )[0]
        safe_outputs = LOCK.split("\n  safe_outputs:\n", 1)[1]
        secret = "FACTORY_AUTOMATION_APP_PRIVATE_KEY"
        self.assertNotIn(secret, agent)
        self.assertNotIn(secret, conclusion)
        jobs_text = LOCK.split("\njobs:\n", 1)[1]
        boundaries = list(re.finditer(r"(?m)^  ([a-z_]+):\n", jobs_text))
        secret_jobs = {
            match.group(1)
            for index, match in enumerate(boundaries)
            if secret in jobs_text[
                match.end() : boundaries[index + 1].start()
                if index + 1 < len(boundaries)
                else len(jobs_text)
            ]
        }
        self.assertEqual(secret_jobs, {"recheck_issue", "safe_outputs"})
        self.assertIn("environment: aw-test-dev-otel", recheck)
        self.assertIn("vars.FACTORY_STANDARD_AUTOMATION_ENABLED == 'true'", recheck)
        self.assertIn(secret, recheck)
        self.assertIn("Generate GitHub App token (create-pull-request)", safe_outputs)
        self.assertIn(
            "(vars.FACTORY_STANDARD_AUTOMATION_ENABLED == 'true' && "
            "vars.FACTORY_AUTOMATION_APP_CLIENT_ID || '') != ''",
            safe_outputs,
        )
        self.assertIn("steps.create-pull-request-app-token.outputs.token", safe_outputs)
        self.assertIn(secret, safe_outputs)

        script = textwrap.dedent(
            recheck.split("      - name: Require automation publication credentials\n", 1)[1]
            .split("        run: |\n", 1)[1]
        )
        for client, key, valid in (("", "", False), ("app", "", False),
                                   ("", "key", False), ("app", "key", True)):
            with self.subTest(client=bool(client), key=bool(key)):
                result = subprocess.run(
                    ["bash", "-c", script],
                    env={**os.environ, "AUTOMATION_CLIENT_ID": client, "AUTOMATION_PRIVATE_KEY": key},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode == 0, valid)
                self.assertNotIn("key", result.stdout)

    def test_admission_receipt_binds_issue_content_and_workflow_revision(self):
        step = LOCK.split("      - name: Record admitted issue\n", 1)[1].split(
            "\n      - name: Publish admission receipt", 1
        )[0]
        script = textwrap.dedent(step.split("          script: |\n", 1)[1])
        harness = """
          const fs = require("node:fs");
          const context = {
            runId: 12, sha: "a".repeat(40),
            payload: {issue: {number: 7, title: "title", body: process.argv[3]}}
          };
          process.env.RUNNER_TEMP = process.argv[2];
          process.env.GITHUB_RUN_ATTEMPT = "2";
          new Function("context", "require", process.argv[1])(context, require);
          process.stdout.write(fs.readFileSync(`${process.argv[2]}/admission.json`));
        """
        with tempfile.TemporaryDirectory() as directory:
            receipts = []
            for body in ("first", "changed"):
                result = subprocess.run(
                    ["node", "-e", harness, script, directory, body],
                    check=True, capture_output=True, text=True,
                )
                receipts.append(json.loads(result.stdout))
        for receipt in receipts:
            self.assertEqual(
                {key: receipt[key] for key in ("version", "issue", "run", "attempt", "workflow_sha")},
                {"version": 2, "issue": 7, "run": 12, "attempt": 2, "workflow_sha": "a" * 40},
            )
            self.assertRegex(receipt["snapshot"], r"^[a-f0-9]{64}$")
        self.assertNotEqual(receipts[0]["snapshot"], receipts[1]["snapshot"])

    def test_publication_receipt_uses_safe_output_pr_and_rechecks_identity(self):
        job = LOCK.split("\n  record_publication:\n", 1)[1].split(
            "\n  safe_outputs:\n", 1
        )[0]
        self.assertIn("needs.safe_outputs.outputs.created_pr_number", job)
        self.assertIn("needs.detection.outputs.detection_success == 'true'", job)
        script = textwrap.dedent(
            job.split("          script: |\n", 1)[1].split(
                "\n      - name: Publish worker PR receipt", 1
            )[0]
        )
        harness = """
          const fs = require("node:fs");
          const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
          const context = {repo: {owner: "jplane", repo: "aw-test"}, runId: 12,
                           payload: {issue: {number: 7}}};
          const pr = {state: "open", base: {ref: "main", repo: {full_name: "jplane/aw-test"}},
            head: {ref: "factory/issue-7", repo: {full_name: "jplane/aw-test"}, sha: "a".repeat(40)},
            user: {id: 42}};
          if (process.argv[3] === "branch") pr.head.ref = "factory/issue-8";
          if (process.argv[3] === "fork") pr.head.repo.full_name = "someone/aw-test";
          if (process.argv[3] === "closed") pr.state = "closed";
          if (process.argv[3] === "author") pr.user.id = null;
          const github = {rest: {pulls: {get: async ({pull_number}) => {
            if (pull_number !== 19) throw Error("wrong PR");
            return {data: pr};
          }}}};
          process.env.RUNNER_TEMP = process.argv[2];
          process.env.CREATED_PR = "19";
          process.env.GITHUB_RUN_ATTEMPT = "2";
          new AsyncFunction("context", "github", "require", process.argv[1])(
            context, github, require
          ).then(() => process.stdout.write(fs.readFileSync(`${process.argv[2]}/publication.json`)))
           .catch(error => { console.error(error); process.exitCode = 1; });
        """
        for scenario in ("valid", "branch", "fork", "closed", "author"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                result = subprocess.run(
                    ["node", "-e", harness, script, directory, scenario],
                    capture_output=True, text=True,
                    check=False,
                )
                if scenario == "valid":
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout), {
                        "version": 1, "issue": 7, "pull_request": 19, "run": 12,
                        "attempt": 2, "head": "a" * 40, "author_id": 42,
                    })
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse((Path(directory) / "publication.json").exists())

    def test_scope_handoff_uses_guarded_triggering_issue_comment(self):
        key = "GH_AW_SAFE_OUTPUTS_HANDLER_CONFIG:"
        config = next(
            line.strip().removeprefix(key).strip()
            for line in LOCK.splitlines()
            if line.strip().startswith(key)
        )
        handlers = json.loads(json.loads(config))
        comment = handlers["add_comment"]
        self.assertEqual(comment["target"], "triggering")
        self.assertEqual(comment["max"], 1)
        self.assertTrue(comment["hide_older_comments"])
        self.assertIn("report_incomplete", handlers)
        recheck = LOCK.split("\n  recheck_issue:\n", 1)[1].split(
            "\n  safe_outputs:\n", 1
        )[0]
        self.assertIn("needs.detection.outputs.detection_success == 'true'", recheck)
        safe_outputs = LOCK.split("\n  safe_outputs:\n", 1)[1]
        self.assertIn("needs.recheck_issue.outputs.issue_ready == 'true'", safe_outputs)
        self.assertIn("needs.recheck_issue.outputs.run_attempt == github.run_attempt", safe_outputs)

    def test_eligibility_requires_open_issue_and_current_ready_label(self):
        steps = LOCK.split("      - name: Check issue eligibility\n")[1:]
        self.assertEqual(len(steps), 2)
        harness = """
          const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
          const issue = {number: 1, state: process.argv[4] || "open",
                         title: "title", body: "body",
                         labels: [{name: "factory:ready"}]};
          const priorPRState = process.argv[6];
          const priorPRs = priorPRState === "none" ? [] : [{
            number: 2,
            state: priorPRState === "open" ? "open" : "closed",
            merged_at: priorPRState === "merged" ? "merged-at" : null,
          }];
          const context = {eventName: "issues", repo: {owner: "o", repo: "r"},
                           payload: {action: "labeled", issue,
                                     label: {name: "factory:ready"}}};
          const github = {rest: {
            issues: {get: async () => ({data: {...issue,
              state: process.argv[5] || issue.state,
              labels: process.argv[3] === "revoked" ? [] : issue.labels}})},
            pulls: {list: async ({head, state}) => ({
              data: head === "o:factory/issue-1" && state === "all" ? priorPRs : [],
            })},
          }};
          const core = {info: () => {}, setOutput: (key, value) => {
            if (key === "ready") console.log(JSON.stringify(value));
          }};
          delete process.env.FACTORY_TIERED_SCOPE_ENABLED;
          process.env.FACTORY_WORKER_ENABLED = process.argv[2];
          new AsyncFunction("context", "github", "core", process.argv[1])(
            context, github, core).catch(error => { console.error(error); process.exitCode = 1; });
        """
        for step in steps:
            script = textwrap.dedent(
                step.split("          script: |\n", 1)[1].split("\n\n", 1)[0].split("\n      - name:", 1)[0]
            )
            for worker, label_state, event_state, live_state, prior_pr_state, expected in (
                ("true", "ready", "open", "open", "none", True),
                ("false", "ready", "open", "open", "none", False),
                ("true", "revoked", "open", "open", "none", False),
                ("true", "ready", "closed", "closed", "none", False),
                ("true", "ready", "closed", "open", "none", False),
                ("true", "ready", "open", "closed", "none", False),
                ("true", "ready", "open", "open", "open", False),
                ("true", "ready", "open", "open", "closed", False),
                ("true", "ready", "open", "open", "merged", False),
            ):
                with self.subTest(
                    worker=worker,
                    label=label_state,
                    event_state=event_state,
                    live_state=live_state,
                    prior_pr_state=prior_pr_state,
                ):
                    result = subprocess.run(
                        [
                            "node",
                            "-e",
                            harness,
                            script,
                            worker,
                            label_state,
                            event_state,
                            live_state,
                            prior_pr_state,
                        ],
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                    self.assertIs(json.loads(result.stdout), expected)
