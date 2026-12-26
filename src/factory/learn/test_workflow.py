import re
import unittest
from pathlib import Path

LOCK = Path(__file__).resolve().parents[3] / ".github/workflows/factory-learn.lock.yml"


def job(text, name):
    match = re.search(rf"(?ms)^  {name}:\n(.*?)(?=^  [a-z_]+:\n|\Z)", text)
    if not match:
        raise AssertionError(f"Missing job: {name}")
    return match.group(1)


class WorkflowBoundaryTests(unittest.TestCase):
    def test_collection_and_publication_are_gated_in_compiled_graph(self):
        text = LOCK.read_text(encoding="utf-8")
        collection = job(text, "collect")
        self.assertIn("needs: pre_activation", collection)
        self.assertIn("needs.pre_activation.outputs.activated == 'true'", collection)
        self.assertIn("github.ref == 'refs/heads/main'", collection)
        self.assertIn("vars.FACTORY_LEARN_ENABLED == 'true'", collection)
        self.assertIn("vars.FACTORY_CODING_WORKER_ENABLED", collection)
        self.assertNotIn("FACTORY_TIERED_SCOPE_ENABLED", collection)
        agent = job(text, "agent")
        permissions = agent.split("permissions:", 1)[1].split("cache-mode:", 1)[0]
        self.assertIn("id-token: write", permissions)
        self.assertIn("environment: aw-test-dev-otel", agent)
        self.assertIn("--exclude-env ACTIONS_ID_TOKEN_REQUEST_TOKEN", agent)
        self.assertIn("--exclude-env ACTIONS_ID_TOKEN_REQUEST_URL", agent)
        self.assertIn("--exclude-env GH_AW_OTLP_ALL_HEADERS", agent)
        self.assertIn("needs.collect.outputs.has_candidates == 'true'", agent)
        recheck = job(text, "recheck")
        self.assertIn("needs.detection.outputs.detection_success == 'true'", recheck)
        self.assertIn("name: agent-output-fallback", recheck)
        self.assertIn("name: agent", recheck)
        safe = job(text, "safe_outputs")
        self.assertIn("needs.recheck.result == 'success'", safe)
        self.assertIn("needs.recheck.outputs.admitted == 'true'", safe)
        self.assertIn("issues: write", safe)
        self.assertIn("id-token: write", safe)
        self.assertIn("environment: aw-test-dev-otel", safe)
        self.assertRegex(
            text,
            r"(?ms)^concurrency:\n  cancel-in-progress: false\n  group: factory-learn\n  queue: max",
        )


if __name__ == "__main__":
    unittest.main()
