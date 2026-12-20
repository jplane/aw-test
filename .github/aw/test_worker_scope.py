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
            "factory-dashboard/app.js",
            "factory-dashboard/style.css",
            "factory-dashboard/features/workflows.py",
            "factory-dashboard/features/nested/view.py",
            "factory-dashboard/test_feature_workflows.py",
            "factory-dashboard/test_feature_ui.cjs",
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

    def test_tier_one_and_two_files_are_publishable(self):
        paths = [
            "frontend/src/components/Widget.tsx",
            "frontend/src/projects/global.css",
            "frontend/index.html",
            "frontend/package.json",
            "frontend/package-lock.json",
            "backend/app/main.py",
            "backend/app/project_model.py",
            "backend/app/reports/routes.py",
            "backend/tests/test_feature_reports.py",
            "backend/migrations/versions/0002_reports.py",
            "backend/pyproject.toml",
            "backend/uv.lock",
            "factory-dashboard/server.py",
            "factory-dashboard/index.html",
            "factory-dashboard/test_ui.cjs",
            "factory-dashboard/ui_test_helpers.cjs",
            "factory-dashboard/README.md",
            "README.md",
            "docs/DEVELOPMENT.md",
        ]
        self.assertEqual(list(blocked_paths(LOCK, paths)), [])

    def test_auth_security_and_automation_stay_out(self):
        paths = [
            "frontend/src/api.ts",
            "frontend/src/main.tsx",
            "frontend/src/App.tsx",
            "frontend/src/App.test.tsx",
            "frontend/public/auth-popup.html",
            "frontend/src/projects/package.json",
            "frontend/vite.config.ts",
            "frontend/eslint.config.js",
            "backend/app/auth.py",
            "backend/app/config.py",
            "backend/app/db.py",
            "backend/app/project_routes.py",
            "backend/tests/test_auth.py",
            "backend/tests/test_project_access.py",
            "backend/tests/conftest.py",
            "backend/tests/projects/conftest.py",
            ".github/workflows/backend-ci.yml",
            ".github/aw/factory_review.cjs",
            ".github/CODEOWNERS",
            "factory-relay/relay.py",
            "factory-relay/test_relay.py",
            "factory-relay/Dockerfile",
            ".dockerignore",
            "factory-dashboard/relay_status.py",
            "factory-dashboard/test_relay_status.py",
            "AGENTS.md",
            "docs/factory/worker-scope.md",
            "factory-dashboard/start.local.sh.example",
            "factory-dashboard/start.local.sh",
            "factory-dashboard/test_dashboard.py",
            "factory-dashboard/test_security.cjs",
            "factory-dashboard/features/package.json",
            "factory-dashboard/test_feature_security.js",
            "frontend/.env.example",
        ]
        self.assertEqual(list(blocked_paths(LOCK, paths)), paths)

    def test_manifest_and_documentation_exceptions_are_exact(self):
        paths = [
            "factory-dashboard/features/README.md",
            "frontend/src/projects/README.md",
            "frontend/src/projects/package.json",
            "backend/app/projects/pyproject.toml",
            "docs/factory/README.md",
        ]
        self.assertEqual(list(blocked_paths(LOCK, paths)), paths)

    def test_broad_scope_is_opt_in_and_rechecked_before_publication(self):
        self.assertIn("vars.FACTORY_TIERED_SCOPE_ENABLED == 'true'", LOCK)
        self.assertEqual(
            LOCK.count('process.env.FACTORY_TIERED_SCOPE_ENABLED !== "true"'), 2
        )
