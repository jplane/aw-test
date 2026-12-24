import unittest

from provenance import backend_source


class ProvenanceTests(unittest.TestCase):
    def test_only_one_ready_backend_can_supply_the_source(self):
        revision = {
            "application": "aw-test-dev-backend",
            "ready": True,
            "source_sha": "a" * 40,
        }
        data = {
            "enabled": True,
            "components": {"app": {"state": "ready", "revisions": [revision]}},
        }
        self.assertEqual(backend_source(data), "a" * 40)
        data["components"]["app"]["revisions"].append(revision)
        with self.assertRaises(ValueError):
            backend_source(data)
        data["components"]["app"]["state"] = "unknown"
        with self.assertRaises(ValueError):
            backend_source(data)


if __name__ == "__main__":
    unittest.main()
