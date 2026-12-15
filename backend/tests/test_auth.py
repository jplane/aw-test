from uuid import uuid4

import jwt
import pytest

PROFILE = "/api/v1/me"


@pytest.mark.parametrize(
    ("claims", "status"),
    [
        ({}, 200),
        ({"iss": "https://example.invalid"}, 401),
        ({"aud": "wrong-api"}, 401),
        ({"tid": "wrong-tenant"}, 401),
        ({"oid": None}, 401),
        ({"exp": 1}, 401),
        ({"ver": "1.0"}, 401),
        ({"scp": "something_else"}, 403),
        ({"scp": None, "roles": ["access_as_user"]}, 403),
    ],
)
def test_profile_claim_validation(client, issue_token, settings, claims, status):
    owner = str(uuid4())
    token = issue_token(**({"oid": owner} | claims))
    response = client.get(PROFILE, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == status
    if status == 200:
        assert response.json() == {
            "tenant_id": str(settings.entra_tenant_id),
            "object_id": owner,
        }


def test_profile_requires_valid_signature(client, issue_token):
    assert client.get(PROFILE).status_code == 401
    token = issue_token(key=1)
    response = client.get(PROFILE, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_key_rotation_and_refresh_bound(client, issue_token, keys, monkeypatch):
    verifier = client.app.state.verifier
    jwks = verifier.jwks
    fetches = []

    def fetch():
        fetches.append(1)
        index, kid = (0, "first") if len(fetches) == 1 else (1, "second")
        key = jwt.algorithms.RSAAlgorithm.to_jwk(keys[index].public_key(), as_dict=True)
        data = {"keys": [key | {"kid": kid}]}
        jwks.jwk_set_cache.put(data)
        return data

    monkeypatch.setattr(jwks, "fetch_data", fetch)
    for token, status in (
        (issue_token(), 200),
        (issue_token(key=1, kid="second"), 200),
        (issue_token(key=1, kid="unknown"), 401),
        (issue_token(key=1, kid="another"), 401),
    ):
        assert (
            client.get(
                PROFILE, headers={"Authorization": f"Bearer {token}"}
            ).status_code
            == status
        )
    assert len(fetches) == 2


def test_allowed_cors_preflight(client):
    headers = {
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type",
    }
    assert client.options("/api/v1/projects", headers=headers).status_code == 200
    headers["Origin"] = "https://example.invalid"
    response = client.options("/api/v1/projects", headers=headers)
    assert response.status_code == 400
    assert "Access-Control-Allow-Origin" not in response.headers


def test_unavailable_signing_keys_fail_closed(client, issue_token, monkeypatch):
    def unavailable():
        raise jwt.exceptions.PyJWKClientConnectionError("Provider unavailable")

    monkeypatch.setattr(client.app.state.verifier.jwks, "fetch_data", unavailable)
    token = issue_token()
    assert (
        client.get(PROFILE, headers={"Authorization": f"Bearer {token}"}).status_code
        == 503
    )
