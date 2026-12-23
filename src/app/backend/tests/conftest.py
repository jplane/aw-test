import os
from time import time
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture(scope="session")
def settings():
    return Settings(
        _env_file=None,
        database_url=os.environ.get(
            "TEST_DATABASE_URL", "postgresql+psycopg://localhost/unused"
        ),
        auth_mode="entra",
        entra_tenant_id=UUID("11111111-1111-4111-8111-111111111111"),
        entra_api_client_id=UUID("22222222-2222-4222-8222-222222222222"),
        otel_enabled=False,
        otel_service_name="enterprise-api",
        otel_service_version="0.1.0",
        otel_deployment_environment="development",
        otel_exporter_otlp_endpoint="http://127.0.0.1:4318",
        otel_exporter_otlp_protocol="http/protobuf",
        otel_exporter_otlp_timeout=2,
        otel_traces_sampler="parentbased_traceidratio",
        otel_traces_sampler_arg=1,
    )


@pytest.fixture(scope="session")
def keys():
    return [
        rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2)
    ]


@pytest.fixture
def issue_token(settings, keys):
    def issue(*, key=0, kid="first", **claims):
        payload = {
            "iss": f"https://login.microsoftonline.com/{settings.entra_tenant_id}/v2.0",
            "aud": str(settings.entra_api_client_id),
            "tid": str(settings.entra_tenant_id),
            "oid": str(uuid4()),
            "exp": int(time()) + 300,
            "ver": "2.0",
            "scp": "access_as_user",
        } | claims
        return jwt.encode(payload, keys[key], algorithm="RS256", headers={"kid": kid})

    return issue


@pytest.fixture
def client(settings, keys, monkeypatch):
    app = create_app(settings)
    public = jwt.algorithms.RSAAlgorithm.to_jwk(keys[0].public_key(), as_dict=True)
    monkeypatch.setattr(
        app.state.verifier.jwks,
        "fetch_data",
        lambda: {"keys": [public | {"kid": "first"}]},
    )
    with TestClient(app) as test_client:
        yield test_client
