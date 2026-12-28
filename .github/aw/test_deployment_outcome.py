import json
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / "workflows/deploy-azure.yml"


class DeploymentOutcomeTest(unittest.TestCase):
    def test_outcome_is_bound_to_validated_publication_and_component(self):
        workflow = WORKFLOW.read_text()
        step = workflow.split("      - name: Record deployment outcome\n", 1)[1].split(
            "\n      - name: Preserve deployment outcome", 1
        )[0]
        self.assertIn("needs.publication.result == 'success'", step)
        script = textwrap.dedent(step.split("          script: |\n", 1)[1])
        harness = """
          const fs = require("node:fs");
          const env = {
            RUNNER_TEMP: process.argv[2], COMPONENT: "app", SOURCE_SHA: "a".repeat(40),
            PUBLICATION_RUN: "7", PUBLICATION_ATTEMPT: "2",
            MANIFEST_DIGEST: `sha256:${"b".repeat(64)}`, GITHUB_RUN_ATTEMPT: "3",
            JOB_STATUS: "success", DEPLOY_OUTCOME: "success", ROLLBACK: "false",
          };
          if (process.argv[3] === "failure") {
            env.JOB_STATUS = "failure"; env.DEPLOY_OUTCOME = "failure";
          }
          if (process.argv[3] === "skipped") env.DEPLOY_OUTCOME = "skipped";
          if (process.argv[3] === "invalid") env.PUBLICATION_RUN = "0";
          Object.assign(process.env, env);
          const context = {runId: 19, eventName: "workflow_run"};
          new Function("context", "require", process.argv[1])(context, require);
          process.stdout.write(fs.readFileSync(`${env.RUNNER_TEMP}/deployment-outcome.json`));
        """
        for scenario in ("success", "failure", "skipped", "invalid"):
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
                if scenario == "invalid":
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(
                        (Path(directory) / "deployment-outcome.json").exists()
                    )
                    continue
                self.assertEqual(result.returncode, 0, result.stderr)
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt["component"], "app")
                self.assertEqual(receipt["source_sha"], "a" * 40)
                self.assertEqual(receipt["publication_run_id"], 7)
                self.assertEqual(receipt["publication_run_attempt"], 2)
                self.assertEqual(receipt["workflow_run_id"], 19)
                self.assertEqual(receipt["workflow_attempt"], 3)
                self.assertEqual(receipt["deploy_outcome"], scenario)
                self.assertFalse(receipt["rollback"])


if __name__ == "__main__":
    unittest.main()
