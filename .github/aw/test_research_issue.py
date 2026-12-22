import json
import re
import subprocess
import unittest
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / ".github/workflows/research-issue.md").read_text()
LOCK = (ROOT / ".github/workflows/research-issue.lock.yml").read_text()
CATALOG = (ROOT / "docs/factory/research-sources.md").read_text()


def resolve_issue(value, issue=None, error=None):
    match = re.search(r"          script: \|\n((?:            .*\n)+)", SOURCE)
    if not match:
        raise AssertionError("Issue validation script not found")
    script = "\n".join(line[12:] for line in match.group(1).splitlines())
    harness = """
const AsyncFunction = Object.getPrototypeOf(async function(){}).constructor;
const input = JSON.parse(process.argv[1]);
const calls = [];
const core = {
  setFailed: (message) => calls.push({ failed: message }),
  setOutput: (name, value) => calls.push({ output: [name, value] }),
};
const github = { rest: { issues: { get: async (args) => {
  calls.push({ get: args });
  if (input.error) throw new Error(input.error);
  return { data: input.issue };
} } } };
const context = { repo: { owner: "owner", repo: "repo" } };
const env = { env: { ISSUE_NUMBER: input.value } };
const run = new AsyncFunction("github", "context", "core", "process", input.script);
run(github, context, core, env)
  .then(() => console.log(JSON.stringify({ calls })))
  .catch((error) => console.log(JSON.stringify({ calls, error: error.message })));
"""
    result = subprocess.run(
        [
            "node",
            "-e",
            harness,
            json.dumps(
                {"value": value, "issue": issue or {}, "error": error, "script": script}
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


class IssueResearchTest(unittest.TestCase):
    def test_selected_issue_is_checked_before_target_is_exposed(self):
        result = resolve_issue("62")
        self.assertEqual(
            result["calls"],
            [
                {"get": {"owner": "owner", "repo": "repo", "issue_number": 62}},
                {"output": ["issue_number", "62"]},
            ],
        )
        self.assertIn(
            "ISSUE_NUMBER: ${{ inputs.issue_number }}", LOCK
        )
        self.assertIn("target: ${{ needs.resolve_issue.outputs.issue_number }}", SOURCE)
        self.assertIn(
            '\\"target\\":\\"${{ needs.resolve_issue.outputs.issue_number }}\\"', LOCK
        )
        self.assertRegex(
            LOCK,
            r"  agent:\n.*?\n    needs:\n      - activation\n      - resolve_issue",
        )
        self.assertRegex(
            LOCK,
            r"  safe_outputs:\n.*?\n    needs:\n"
            r"      - activation\n      - agent\n      - detection\n      - resolve_issue",
        )

    def test_invalid_manual_numbers_never_reach_api(self):
        for value in ("", "0", "-1", "01", "1.5", "1;echo", "9007199254740992"):
            with self.subTest(value=value):
                result = resolve_issue(value)
                self.assertEqual(
                    result["calls"], [{"failed": "Provide a positive issue number."}]
                )

    def test_pr_and_unavailable_issue_are_not_exposed_as_targets(self):
        result = resolve_issue("8", {"pull_request": {"url": "https://example.test/"}})
        self.assertEqual(
            result["calls"][-1],
            {"failed": "The selected item is a pull request, not an issue."},
        )
        result = resolve_issue("8", error="not found")
        self.assertEqual(result["error"], "not found")
        self.assertFalse(any("output" in call for call in result["calls"]))

    def test_triggers_and_append_only_comment_policy(self):
        self.assertIn(
            "on:\n  workflow_dispatch:\n    inputs:\n      issue_number:", SOURCE
        )
        self.assertIn("roles: [admin, maintainer, write]", SOURCE)
        self.assertNotIn("  issues:\n    types:", SOURCE)
        on_block = re.search(r"(?m)^on:\n((?:[ \t].*\n|\s*\n)*)", LOCK)
        self.assertIsNotNone(on_block)
        self.assertIn("workflow_dispatch:", on_block.group(1))
        self.assertNotRegex(on_block.group(1), r"(?m)^\s+issues:")
        self.assertNotIn("  issues:\n    types:", LOCK)
        self.assertNotIn("github.event.label.name == 'research'", LOCK)
        self.assertIn("Manual dispatch authorizes research", SOURCE)
        self.assertIn("cancel-in-progress: false\n  queue: max", SOURCE)
        self.assertIn(
            "    max: 1\n    pull-requests: false\n    hide-older-comments: false",
            SOURCE,
        )
        self.assertIn('\\"hide_older_comments\\":false,\\"max\\":1', LOCK)
        self.assertNotIn("update-comment:", SOURCE)

    def test_catalog_hosts_match_explicit_network_allowlist(self):
        match = re.search(r"network:\n  allowed:\n((?:    - .+\n)+)", SOURCE)
        self.assertIsNotNone(match)
        allowed = {line.strip()[2:] for line in match.group(1).splitlines()}
        urls = re.findall(r"https://[^\s|]+", CATALOG)
        self.assertTrue(urls)
        self.assertEqual(allowed, {urlparse(url).hostname for url in urls})


if __name__ == "__main__":
    unittest.main()
