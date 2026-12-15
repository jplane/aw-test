import unittest
from pathlib import Path

from check_worker_scope import blocked_paths

LOCK = (
    Path(__file__).resolve().parents[1] / "workflows/factory-coding-worker.lock.yml"
).read_text()


class WorkerScopeTest(unittest.TestCase):
    def test_feature_files_and_nested_tests(self):
        paths = [
            "frontend/src/projects/Projects.tsx",
            "frontend/src/projects/components/Empty.test.tsx",
            "frontend/src/projects/components/Empty.module.css",
            "frontend/src/projects/format.ts",
            "backend/app/projects/validation.py",
            "backend/tests/projects/test_projects.py",
            "backend/tests/projects/paging/test_order.py",
        ]
        self.assertEqual(list(blocked_paths(LOCK, paths)), [])

    def test_mixed_patch_reports_only_the_protected_app_test(self):
        paths = [
            "frontend/src/projects/Projects.tsx",
            "frontend/src/projects/Projects.test.tsx",
            "frontend/src/App.test.tsx",
        ]
        self.assertEqual(
            list(blocked_paths(LOCK, paths)), ["frontend/src/App.test.tsx"]
        )

    def test_sensitive_siblings_and_non_feature_files_stay_out(self):
        paths = [
            "frontend/src/api.ts",
            "frontend/src/projects-old/Widget.tsx",
            "frontend/src/projects/global.css",
            "frontend/src/projects/package.json",
            "backend/app/project_routes.py",
            "backend/app/project_model.py",
            "backend/tests/test_project_access.py",
            "backend/tests/projects/conftest.py",
            "backend/tests/projects/test_nested/conftest.py",
            ".github/workflows/backend-ci.yml",
        ]
        self.assertEqual(list(blocked_paths(LOCK, paths)), paths)
