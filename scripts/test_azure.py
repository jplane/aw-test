import copy
import io
import json
import os
import unittest
import zipfile
from unittest.mock import Mock, patch

import azure_validate
import build_release
import release_evidence
from build_release import unaffected_images


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.run = {
            "id": 123,
            "repository": {"full_name": "jplane/aw-test"},
            "head_repository": {"full_name": "jplane/aw-test"},
            "path": ".github/workflows/publish-images.yml",
            "event": "push",
            "head_branch": "main",
            "status": "completed",
            "conclusion": "success",
            "head_sha": "a" * 40,
            "run_attempt": 1,
        }
        self.evidence = {
            "schema": 1,
            "source_sha": "a" * 40,
            "manifest_digest": "sha256:" + "1" * 64,
            "publication_run_id": 123,
            "publication_run_attempt": 1,
        }

    def test_only_successful_fixed_repository_main_publications_are_authority(self):
        self.assertEqual(release_evidence.validate_producer(self.run, 123), "a" * 40)
        changes = (
            {"id": 124},
            {"id": True},
            {"event": "pull_request"},
            {"event": "pull_request_target"},
            {"head_branch": "candidate"},
            {"conclusion": "failure"},
            {"status": "in_progress"},
            {"path": ".github/workflows/other.yml"},
            {"head_sha": "main"},
            {"repository": {"full_name": "other/repo"}},
            {"head_repository": {"full_name": "fork/aw-test"}},
            {"head_repository": None},
        )
        for change in changes:
            with self.subTest(change=change):
                run = copy.deepcopy(self.run)
                run.update(change)
                with self.assertRaises(ValueError):
                    release_evidence.validate_producer(run, 123)

    def test_rejected_producer_cannot_resolve_or_deploy_a_registry_release(self):
        with (
            patch.object(
                release_evidence,
                "github",
                return_value=self.run
                | {
                    "head_branch": "candidate",
                },
            ),
            patch.object(release_evidence, "fetch_release") as fetch,
        ):
            with self.assertRaises(ValueError):
                release_evidence.publication(123)
            fetch.assert_not_called()

    def test_original_attempt_resolves_its_receipt_not_a_moving_source_tag(self):
        with (
            patch.object(release_evidence, "github", return_value=self.run),
            patch.object(
                release_evidence, "receipt", return_value=self.evidence
            ) as receipt,
            patch.object(
                release_evidence,
                "fetch_release",
                return_value={
                    "source_sha": "a" * 40,
                },
            ) as fetch,
        ):
            self.assertEqual(
                release_evidence.publication(123, 1)["publication_run_id"], 123
            )
            release_evidence.github.assert_called_once_with(
                "actions/runs/123/attempts/1"
            )
            receipt.assert_called_once_with(123, 1)
            fetch.assert_called_once_with(self.evidence["manifest_digest"])

    def test_receipt_must_match_producer_and_prelogin_digest(self):
        changes = (
            {"schema": True},
            {"source_sha": "b" * 40},
            {"publication_run_id": 124},
            {"publication_run_attempt": 2},
            {"manifest_digest": "main"},
        )
        for change in changes:
            with (
                self.subTest(change=change),
                patch.object(release_evidence, "github", return_value=self.run),
                patch.object(
                    release_evidence, "receipt", return_value=self.evidence | change
                ),
                patch.object(release_evidence, "fetch_release") as fetch,
                self.assertRaises(ValueError),
            ):
                release_evidence.publication(123)
            fetch.assert_not_called()
        with (
            patch.object(release_evidence, "github", return_value=self.run),
            patch.object(release_evidence, "receipt", return_value=self.evidence),
            patch.object(release_evidence, "fetch_release") as fetch,
            self.assertRaises(ValueError),
        ):
            release_evidence.publication(123, 1, "sha256:" + "2" * 64)
        fetch.assert_not_called()

    def test_pinned_release_must_still_match_the_producer_source(self):
        with (
            patch.object(release_evidence, "github", return_value=self.run),
            patch.object(release_evidence, "receipt", return_value=self.evidence),
            patch.object(
                release_evidence, "fetch_release", return_value={"source_sha": "b" * 40}
            ),
            self.assertRaises(ValueError),
        ):
            release_evidence.publication(123)

    def test_receipt_archive_is_bounded_and_read_without_extracting_paths(self):
        listing = {
            "total_count": 1,
            "artifacts": [
                {
                    "name": "release-receipt-1",
                    "id": 789,
                    "expired": False,
                    "size_in_bytes": 1024,
                }
            ],
        }
        for name, body, valid in (
            ("release-receipt.json", json.dumps(self.evidence), True),
            ("../release-receipt.json", "{}", False),
            ("release-receipt.json", " " * 4097, False),
        ):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as archive:
                archive.writestr(name, body)
            with (
                self.subTest(name=name, valid=valid),
                patch.object(release_evidence, "github", return_value=listing),
                patch.object(
                    release_evidence.subprocess,
                    "run",
                    return_value=Mock(returncode=0, stdout=data.getvalue()),
                ),
            ):
                if valid:
                    self.assertEqual(release_evidence.receipt(123, 1), self.evidence)
                else:
                    with self.assertRaises(ValueError):
                        release_evidence.receipt(123, 1)

    def test_missing_ambiguous_or_expired_receipts_never_resolve_a_release(self):
        artifact = {
            "name": "release-receipt-1",
            "id": 789,
            "expired": False,
            "size_in_bytes": 1024,
        }
        for listing in (
            {"total_count": 0, "artifacts": []},
            {"total_count": 2, "artifacts": [artifact, artifact]},
            {"total_count": 1, "artifacts": [artifact | {"expired": True}]},
        ):
            with (
                self.subTest(listing=listing),
                patch.object(
                    release_evidence, "github", side_effect=[self.run, listing]
                ),
                patch.object(release_evidence.subprocess, "run") as download,
                patch.object(release_evidence, "fetch_release") as fetch,
                self.assertRaises(ValueError),
            ):
                release_evidence.publication(123)
            download.assert_not_called()
            fetch.assert_not_called()


class ImageSelectionTests(unittest.TestCase):
    def setUp(self):
        self.images = {
            name: name
            for name in (
                "app-frontend",
                "app-backend",
                "factory-dashboard",
            )
        }

    def selected(self, *paths):
        return unaffected_images(self.images, [{"filename": path} for path in paths])

    def test_missing_or_expired_reuse_receipts_rebuild_all_images(self):
        for reason in (
            "Publication needs exactly one immutable release receipt",
            "Invalid or expired publication receipt",
        ):
            with (
                self.subTest(reason=reason),
                patch.dict(
                    os.environ,
                    {"RELEASE_REUSE_UNCHANGED": "true", "GITHUB_SHA": "a" * 40},
                ),
                patch.object(
                    build_release,
                    "github",
                    return_value={"workflow_runs": [{"id": 123}]},
                ),
                patch.object(build_release, "validate_producer", return_value="b" * 40),
                patch.object(
                    build_release, "publication", side_effect=ValueError(reason)
                ),
                patch.object(build_release.subprocess, "run") as build,
                patch.object(build_release, "Path") as path,
            ):
                path.return_value.__truediv__.return_value.read_text.return_value = (
                    json.dumps({"containerimage.digest": "sha256:" + "1" * 64})
                )
                build_release.main()
                self.assertEqual(build.call_count, 3)
                self.assertEqual(
                    {call.args[0][7] for call in build.call_args_list},
                    set(build_release.DOCKERFILES.values()),
                )
                built = json.loads(path.return_value.write_text.call_args.args[0])
                self.assertEqual(set(built["images"]), set(self.images))

    def test_docs_do_not_rebuild_images_and_app_changes_do_not_rebuild_factory(self):
        self.assertEqual(self.selected("README.md"), self.images)
        self.assertEqual(
            set(self.selected("src/app/backend/app/db.py")),
            {"app-frontend", "factory-dashboard"},
        )

    def test_factory_shared_dependencies_invalidate_dashboard_image(self):
        self.assertEqual(
            set(self.selected("src/factory/factory_telemetry.py")),
            {"app-frontend", "app-backend"},
        )
        self.assertEqual(
            set(self.selected("src/factory/uv.lock")),
            {"app-frontend", "app-backend"},
        )
        self.assertEqual(
            set(self.selected(".github/workflows/backend-ci.yml")),
            {"app-frontend", "app-backend"},
        )

    def test_reuse_of_legacy_release_never_publishes_the_relay_image(self):
        sha = "a" * 40
        legacy = self.images | {"factory-relay": "legacy"}
        with (
            patch.dict(os.environ, {"RELEASE_REUSE_UNCHANGED": "true"}),
            patch.object(
                build_release, "github", return_value={"workflow_runs": [{"id": 123}]}
            ),
            patch.object(build_release, "validate_producer", return_value=sha),
            patch.object(build_release, "publication", return_value={"images": legacy}),
        ):
            self.assertEqual(build_release.reusable_images(sha), self.images)

    def test_renamed_inputs_and_incomplete_changes_cannot_reuse_stale_images(self):
        reused = unaffected_images(
            self.images,
            [
                {
                    "filename": "docs/moved.txt",
                    "previous_filename": "src/app/frontend/nginx.conf",
                }
            ],
        )
        self.assertNotIn("app-frontend", reused)
        self.assertEqual(
            unaffected_images(self.images, [{"filename": "README.md"}] * 300),
            {},
        )
        self.assertEqual(self.selected(".dockerignore"), {})


class IngestionGateTests(unittest.TestCase):
    def test_job_success_or_partial_signals_cannot_satisfy_the_ingestion_gate(self):
        config = {"workspaceId": "workspace", "metricsEndpoint": "https://metrics"}

        def result(method, *args, **kwargs):
            if method == "POST":
                return {
                    "tables": [
                        {"rows": [["traces", 0], ["logs", 30], ["correlated", 0]]}
                    ]
                }
            return {"data": {"result": [{"value": [1, "30"]}]}}

        with (
            patch.object(azure_validate, "rest", side_effect=result),
            patch.object(azure_validate.time, "monotonic", side_effect=[0, 1]),
            self.assertRaises(TimeoutError),
        ):
            azure_validate.verify_ingestion(
                config, "11111111-1111-4111-8111-111111111111", timeout=0
            )


if __name__ == "__main__":
    unittest.main()
