import hashlib
import io
import json
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import release_registry
import server


def fixture():
    sha = "a" * 40
    images = {
        name: f"ghcr.io/jplane/aw-test-{name}@sha256:{'b' * 64}"
        for name in release_registry.IMAGE_NAMES
    }
    release = {"schema": 1, "source_sha": sha, "images": images}
    blob = json.dumps(release).encode()
    digest = "sha256:" + hashlib.sha256(blob).hexdigest()
    manifest = json.dumps(
        {
            "artifactType": release_registry.ARTIFACT_TYPE,
            "layers": [
                {
                    "mediaType": release_registry.ARTIFACT_TYPE,
                    "digest": digest,
                    "size": len(blob),
                }
            ],
        }
    ).encode()
    return sha, release, manifest, blob


class Opener:
    def __init__(self, manifest, blob):
        self.manifest = manifest
        self.blob = blob
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        path = urlsplit(request.full_url).path
        if path == "/token":
            return io.BytesIO(b'{"token":"temporary-registry-token"}')
        if "/manifests/" in path:
            return io.BytesIO(self.manifest)
        if "/blobs/" in path:
            return io.BytesIO(self.blob)
        raise AssertionError(path)


class RegistryTests(unittest.TestCase):
    def test_reads_fixed_public_artifact_and_returns_validated_digests(self):
        sha, release, manifest, blob = fixture()
        opener = Opener(manifest, blob)
        actual = release_registry.fetch_release(sha, opener)
        self.assertEqual(actual["images"], release["images"])
        self.assertEqual(
            actual["manifest_digest"], "sha256:" + hashlib.sha256(manifest).hexdigest()
        )
        self.assertTrue(
            all(
                urlsplit(request.full_url).hostname == "ghcr.io"
                for request in opener.requests
            )
        )
        self.assertNotIn("temporary-registry-token", json.dumps(actual))

    def test_rejects_mismatched_blob_commit_and_image_repository(self):
        sha, release, manifest, blob = fixture()
        with self.assertRaisesRegex(ValueError, "blob digest mismatch"):
            release_registry.fetch_release(sha, Opener(manifest, blob + b"x"))
        with self.assertRaisesRegex(ValueError, "source does not match"):
            release_registry.validate_release(release, "c" * 40)
        release["images"]["app-backend"] = "evil.example/image@sha256:" + "b" * 64
        with self.assertRaisesRegex(ValueError, "Unexpected image repository"):
            release_registry.validate_release(release)

    def test_manifest_digest_reference_is_checked(self):
        _sha, _release, manifest, blob = fixture()
        digest = "sha256:" + hashlib.sha256(manifest).hexdigest()
        self.assertEqual(
            release_registry.fetch_release(digest, Opener(manifest, blob))[
                "manifest_digest"
            ],
            digest,
        )
        with self.assertRaisesRegex(ValueError, "manifest digest mismatch"):
            release_registry.fetch_release("sha256:" + "0" * 64, Opener(manifest, blob))

    def test_redirect_cannot_send_registry_token_to_unrelated_hosts(self):
        redirect = release_registry.RegistryRedirect()
        request = release_registry.Request(
            "https://ghcr.io/test", headers={"Authorization": "Bearer token"}
        )
        with self.assertRaisesRegex(ValueError, "Unexpected registry redirect"):
            redirect.redirect_request(
                request, None, 307, "redirect", {}, "https://evil.example/data"
            )
        result = redirect.redirect_request(
            request,
            None,
            307,
            "redirect",
            {},
            "https://pkg-containers.githubusercontent.com/blob",
        )
        self.assertIsNone(result.get_header("Authorization"))


class PublicationSnapshotTests(unittest.TestCase):
    def test_reads_specific_workflow_and_sanitized_release(self):
        sha, release, _manifest, _blob = fixture()

        class FakeGithub:
            token = None

            def __init__(self):
                self.paths = []

            def get(self, path):
                self.paths.append(path)
                if path == "/actions/workflows?per_page=100":
                    data = {
                        "workflows": [
                            {"id": 8, "path": ".github/workflows/publish-images.yml"}
                        ]
                    }
                elif path.startswith("/actions/workflows/publish-images.yml/runs?"):
                    data = {
                        "workflow_runs": [
                            {
                                "id": 1,
                                "head_sha": sha,
                                "head_branch": "main",
                                "status": "completed",
                                "conclusion": "success",
                                "run_started_at": "2026-01-01T00:00:00Z",
                                "private": "do-not-expose",
                            }
                        ]
                    }
                elif path == "/actions/runs?per_page=100":
                    data = {"workflow_runs": []}
                else:
                    data = []
                return {"data": data, "checked_at": "now", "truncated": False}

        github = FakeGithub()
        manifest = {"manifest_digest": "sha256:" + "c" * 64, **release}
        with patch.object(server, "fetch_release", return_value=manifest) as fetch:
            snapshot = server.snapshot(github)
        fetch.assert_called_once_with(sha)
        self.assertEqual(snapshot["release"]["data"], manifest)
        self.assertTrue(
            any("publish-images.yml/runs?" in path for path in github.paths)
        )
        self.assertNotIn("do-not-expose", json.dumps(snapshot))
        page = server.run_page(github, 2, publication=True)
        self.assertEqual(page["page"], 2)
        self.assertIn(
            "/actions/workflows/publish-images.yml/runs?branch=main&per_page=100&page=2",
            github.paths,
        )
