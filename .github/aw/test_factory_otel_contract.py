import json
import os
import re
import subprocess
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = (
    "factory-coding-worker",
    "factory-learn",
    "research-issue",
    "ux-pr-artifacts",
)


class FactoryOtelContractTests(unittest.TestCase):
    def test_detection_issue_reporting_and_telemetry_remain_enabled(self):
        for name in WORKFLOWS:
            with self.subTest(workflow=name):
                source = (ROOT / ".github/workflows" / f"{name}.md").read_text()
                lock = (ROOT / ".github/workflows" / f"{name}.lock.yml").read_text()
                manifest = json.loads(
                    lock.splitlines()[1].removeprefix("# gh-aw-manifest: ")
                )
                self.assertEqual(manifest["threat_detection"]["mode"], "enabled")
                self.assertIn("report-as-issue: true", source)
                self.assertIn("validate_threat_detection_results.cjs", lock)
                self.assertIn("conclude_threat_detection.sh", lock)
                self.assertIn('GH_AW_OTLP_LOGS_ENABLED: "false"', lock)
                self.assertIn("environment: aw-test-dev-otel", lock)
                self.assertIn("OTEL_EXPORTER_OTLP_PROTOCOL: http/protobuf", lock)
                self.assertIn("FACTORY_OTLP_TRACES_ENDPOINT", lock)
                self.assertIn("FACTORY_OTLP_METRICS_ENDPOINT", lock)
                self.assertIn("--exclude-env ACTIONS_ID_TOKEN_REQUEST_TOKEN", lock)
                self.assertIn("--exclude-env ACTIONS_ID_TOKEN_REQUEST_URL", lock)
                self.assertIn("--exclude-env GH_AW_OTLP_ALL_HEADERS", lock)
                self.assertIn("name: Validate Copilot inference token", lock)
                agent = re.split(
                    r"\n  [\w-]+:\n", lock.split("\n  agent:\n", 1)[1], maxsplit=1
                )[0]
                conclusion = re.split(
                    r"\n  [\w-]+:\n",
                    lock.split("\n  conclusion:\n", 1)[1],
                    maxsplit=1,
                )[0]
                self.assertIn("issues: write", conclusion)
                self.assertNotIn("issues: write", agent)
                self.assertIn("handle_detection_runs.cjs", conclusion)
                self.assertIn("GH_AW_DETECTION_REASON", conclusion)
                self.assertTrue(
                    "    needs: activation\n" in agent
                    or "      - activation\n" in agent,
                    name,
                )
                self.assertTrue("needs.activation.result == 'failure'" in conclusion)

    def test_reusable_publisher_does_not_pass_removed_telemetry_secrets(self):
        caller = (ROOT / ".github/workflows/ux-screenshot-publish.yml").read_text()
        self.assertNotIn("GH_AW_DEFAULT_OTLP_ENDPOINT:", caller)
        self.assertNotIn("GH_AW_DEFAULT_OTLP_HEADERS:", caller)
        publisher = caller.split("\n  publish:\n", 1)[1]
        self.assertIn("issues: write", publisher)
        self.assertIn("uses: ./.github/workflows/ux-pr-artifacts.lock.yml", publisher)

    def test_activation_rejects_missing_or_wrong_token_without_printing_it(self):
        for name in WORKFLOWS:
            source = (ROOT / ".github/workflows" / f"{name}.md").read_text()
            match = re.search(
                r"- name: Validate Copilot inference token\n"
                r"        env:\n"
                r"          COPILOT_GITHUB_TOKEN: .*\n"
                r"        run: \|\n((?:          .*\n)+)",
                source,
            )
            self.assertIsNotNone(match, name)
            script = textwrap.dedent(match.group(1))
            for token, valid in (
                ("", False),
                ("null", False),
                ("ghp_test", False),
                ("gho_test", False),
                ("github_pat_test", True),
            ):
                with self.subTest(workflow=name, valid=valid, token=token):
                    result = subprocess.run(
                        ["bash", "-c", script],
                        env={**os.environ, "COPILOT_GITHUB_TOKEN": token},
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=5,
                    )
                    self.assertEqual(result.returncode == 0, valid)
                    if token:
                        self.assertNotIn(token, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
