import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / "workflows/factory-delivery-report.yml"


class DeliveryReportTest(unittest.TestCase):
    def test_summary_distinguishes_pending_failure_and_verified_delivery(self):
        workflow = WORKFLOW.read_text()
        self.assertIn("ref: ${{ github.workflow_sha }}", workflow)
        self.assertIn("environment: aw-test-dev-lineage", workflow)
        script = textwrap.dedent(workflow.split("          script: |\n", 1)[1])
        harness = """
          const fs = require("node:fs");
          const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
          const scenario = process.argv[3];
          process.env.PULL_REQUEST = scenario === "invalid" ? "19x" : "19";
          process.env.GITHUB_STEP_SUMMARY = `${process.argv[2]}/summary`;
          const result = scenario === "pending" ? {publication: "waiting"} : {
            publication: "published", run: 7, attempt: 2,
            outcomes: {app: {status: "finished"}},
            delivery: scenario === "failed" ? {status: "failed"} :
              {status: "unchanged", components: {app: "unchanged"}},
          };
          const fakeRequire = (name) => name === "node:fs" ? fs :
            {deliveryEvidence: async () => result};
          const core = {setFailed: (message) => { process.exitCode = 4; }};
          new AsyncFunction("github", "core", "require", process.argv[1])({}, core, fakeRequire)
            .then(() => process.stdout.write(fs.readFileSync(process.env.GITHUB_STEP_SUMMARY)))
            .catch(error => { console.error(error); process.exitCode = 1; });
        """
        for scenario in ("pending", "failed", "unchanged", "invalid"):
            with (
                self.subTest(scenario=scenario),
                tempfile.TemporaryDirectory() as directory,
            ):
                result = subprocess.run(
                    ["node", "-e", harness, script, directory, scenario],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(
                    result.returncode,
                    4 if scenario == "failed" else 1 if scenario == "invalid" else 0,
                )
                if scenario != "invalid":
                    self.assertIn("PR #19", result.stdout)
                if scenario == "pending":
                    self.assertIn("Publication: waiting", result.stdout)
                    self.assertNotIn("Delivery:", result.stdout)
                if scenario == "unchanged":
                    self.assertIn("Delivery: unchanged", result.stdout)
                    self.assertIn("verified unchanged", result.stdout)


if __name__ == "__main__":
    unittest.main()
