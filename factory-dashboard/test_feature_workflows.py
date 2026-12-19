import unittest

from features.workflows import enrich_snapshot


class WorkflowFeatureTests(unittest.TestCase):
    def test_triggers_are_attached_to_each_workflow(self):
        workflows = [{"path": "known"}, {"path": "unknown"}, {}]
        trigger = {"events": ["schedule"], "crons": []}
        enrich_snapshot(
            {"workflows": {"data": {"workflows": workflows}}},
            lambda path: trigger if path == "known" else None,
        )
        self.assertEqual(
            [workflow["trigger"] for workflow in workflows], [trigger, None, None]
        )

    def test_unavailable_workflows_remain_unavailable(self):
        snapshot = {"workflows": {"data": None, "error": "unavailable"}}
        enrich_snapshot(snapshot, lambda path: self.fail("unexpected lookup"))
        self.assertEqual(snapshot["workflows"]["error"], "unavailable")


if __name__ == "__main__":
    unittest.main()
