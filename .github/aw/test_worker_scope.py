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
            "src/app/frontend/src/App.test.tsx",
        ]
        self.assertEqual(
            list(blocked_paths(LOCK, paths)), ["src/app/frontend/src/App.test.tsx"]
        )

    def test_tier_one_and_two_files_are_publishable(self):
        paths = [
            "src/app/frontend/src/components/Widget.tsx",
            "src/app/frontend/src/projects/global.css",
            "src/app/frontend/index.html",
            "src/app/frontend/package.json",
            "src/app/frontend/package-lock.json",
            "src/app/backend/app/main.py",
            "src/app/backend/app/project_model.py",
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
            "src/app/frontend/src/api.ts",
            "src/app/frontend/src/main.tsx",
            "src/app/frontend/src/App.tsx",
            "src/app/frontend/src/App.test.tsx",
            "src/app/frontend/public/auth-popup.html",
            "src/app/frontend/src/projects/package.json",
            "src/app/frontend/vite.config.ts",
            "src/app/frontend/eslint.config.js",
            "src/app/backend/app/auth.py",
            "src/app/backend/app/config.py",
            "src/app/backend/app/db.py",
            "src/app/backend/app/project_routes.py",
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

    def test_broad_scope_is_opt_in_and_rechecked_before_publication(self):
        self.assertIn("vars.FACTORY_TIERED_SCOPE_ENABLED == 'true'", LOCK)
        self.assertEqual(
            LOCK.count('process.env.FACTORY_TIERED_SCOPE_ENABLED !== "true"'), 2
        )
