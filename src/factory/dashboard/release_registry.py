"""Read and validate the public, fixed-repository release artifact."""

import hashlib
import json
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPOSITORY = "jplane/aw-test-release"
ARTIFACT_TYPE = "application/vnd.aw-test.release.v1+json"
REQUIRED_IMAGE_NAMES = ("app-frontend", "app-backend", "factory-dashboard")
IMAGE_NAMES = (*REQUIRED_IMAGE_NAMES, "factory-relay")
SHA = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")


class RegistryRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (
            target.scheme != "https"
            or target.hostname
            not in ("ghcr.io", "pkg-containers.githubusercontent.com")
            or target.port not in (None, 443)
            or target.username is not None
            or target.password is not None
        ):
            raise ValueError("Unexpected registry redirect.")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected and target.hostname != "ghcr.io":
            redirected.remove_header("Authorization")
        return redirected


def _read(opener, request, limit):
    with opener.open(request, timeout=15) as response:
        content = response.read(limit + 1)
    if len(content) > limit:
        raise ValueError("Release response is too large.")
    return content


def _digest(content):
    return "sha256:" + hashlib.sha256(content).hexdigest()


def validate_release(data, expected_sha=None):
    if (
        not isinstance(data, dict)
        or type(data.get("schema")) is not int
        or data["schema"] != 1
    ):
        raise ValueError("Invalid release schema.")
    source = data.get("source_sha")
    if not isinstance(source, str) or not SHA.fullmatch(source):
        raise ValueError("Invalid source commit.")
    if expected_sha and source != expected_sha:
        raise ValueError("Release source does not match the requested commit.")
    images = data.get("images")
    if not isinstance(images, dict) or set(images) not in (
        set(REQUIRED_IMAGE_NAMES),
        set(IMAGE_NAMES),
    ):
        raise ValueError("Release must contain the app and dashboard images.")
    for name in images:
        value = images[name]
        prefix = f"ghcr.io/jplane/aw-test-{name}@"
        if not isinstance(value, str) or not value.startswith(prefix):
            raise ValueError("Unexpected image repository.")
        if not DIGEST.fullmatch(value[len(prefix) :]):
            raise ValueError("Invalid image digest.")
    return {"schema": 1, "source_sha": source, "images": dict(images)}


def fetch_release(reference, opener=None):
    if not isinstance(reference, str) or not (
        SHA.fullmatch(reference) or DIGEST.fullmatch(reference)
    ):
        raise ValueError(
            "Release reference must be a full commit SHA or manifest digest."
        )
    opener = opener or build_opener(RegistryRedirect())
    query = urlencode({"service": "ghcr.io", "scope": f"repository:{REPOSITORY}:pull"})
    token_data = json.loads(
        _read(opener, Request(f"https://ghcr.io/token?{query}"), 16384)
    )
    token = token_data.get("token") if isinstance(token_data, dict) else None
    if not isinstance(token, str) or not token or len(token) > 8192:
        raise ValueError("Registry did not return a valid token.")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.oci.image.manifest.v1+json",
        "User-Agent": "aw-test-release-reader",
    }
    base = f"https://ghcr.io/v2/{REPOSITORY}"
    manifest_raw = _read(
        opener, Request(f"{base}/manifests/{reference}", headers=headers), 65536
    )
    manifest_digest = _digest(manifest_raw)
    if DIGEST.fullmatch(reference) and reference != manifest_digest:
        raise ValueError("Release manifest digest mismatch.")
    manifest = json.loads(manifest_raw)
    if not isinstance(manifest, dict):
        raise ValueError("Invalid release artifact.")
    layers = manifest.get("layers")
    if (
        manifest.get("artifactType") != ARTIFACT_TYPE
        or not isinstance(layers, list)
        or len(layers) != 1
        or not isinstance(layers[0], dict)
        or layers[0].get("mediaType") != ARTIFACT_TYPE
    ):
        raise ValueError("Unexpected release artifact.")
    blob_digest = layers[0].get("digest")
    size = layers[0].get("size")
    if not isinstance(blob_digest, str) or not DIGEST.fullmatch(blob_digest):
        raise ValueError("Invalid release blob digest.")
    if type(size) is not int or not 0 <= size <= 65536:
        raise ValueError("Invalid release blob size.")
    blob = _read(opener, Request(f"{base}/blobs/{blob_digest}", headers=headers), 65536)
    if len(blob) != size or _digest(blob) != blob_digest:
        raise ValueError("Release blob digest mismatch.")
    release = validate_release(
        json.loads(blob), reference if SHA.fullmatch(reference) else None
    )
    return {"manifest_digest": manifest_digest, **release}
