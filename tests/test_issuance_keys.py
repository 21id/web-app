"""Synthetic tests for the privileged portal vault boundary."""

from datetime import timedelta
from math import isfinite
from types import SimpleNamespace

import httpx
import mongomock
import pytest
from bson import ObjectId
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from web21 import issuance_keys
from web21.sessions import now


@pytest.fixture
def privilege(monkeypatch):
    actor, device_id = ObjectId(), ObjectId()
    state = SimpleNamespace(
        db=mongomock.MongoClient(tz_aware=True).test, settings=SimpleNamespace()
    )
    request = SimpleNamespace()
    monkeypatch.setattr(issuance_keys, "operator", lambda request: (state, actor))
    monkeypatch.setattr(
        issuance_keys,
        "current",
        lambda request: (
            state.db.web_devices.find_one({"_id": device_id}),
            {},
            {"_id": actor},
        ),
    )
    state.db.web_devices.insert_one(
        {"_id": device_id, "confirmed_at": {str(actor): now()}}
    )
    return request, state, actor, device_id


def test_recent_proof_is_same_subject(privilege):
    request, state, actor, device = privilege
    assert issuance_keys.recent_operator(request) == (state, actor)
    state.db.web_devices.update_one(
        {"_id": device}, {"$set": {"confirmed_at": {str(ObjectId()): now()}}}
    )
    with pytest.raises(HTTPException) as error:
        issuance_keys.recent_operator(request)
    assert error.value.status_code == 428
    assert error.value.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("age", [timedelta(minutes=6), timedelta(minutes=-1)])
def test_expired_or_future_proof_denied(privilege, age):
    request, state, actor, device = privilege
    state.db.web_devices.update_one(
        {"_id": device}, {"$set": {f"confirmed_at.{actor}": now() - age}}
    )
    with pytest.raises(HTTPException) as error:
        issuance_keys.recent_operator(request)
    assert error.value.status_code == 428


def test_operator_denial_precedes_vault_access(privilege, monkeypatch):
    request, _, _, _ = privilege

    def denied(request):
        raise HTTPException(403, "Denied")

    monkeypatch.setattr(issuance_keys, "operator", denied)
    with pytest.raises(HTTPException) as error:
        issuance_keys.recent_operator(request)
    assert error.value.status_code == 403
    assert error.value.headers["Cache-Control"] == "no-store"


def test_reveal_response_is_private_and_audit_excludes_key(privilege, monkeypatch):
    _, state, actor, _ = privilege
    card_id = state.db.physical_cards.insert_one({"subject": ObjectId()}).inserted_id
    monkeypatch.setattr(
        issuance_keys, "recent_operator", lambda request: (state, actor)
    )
    calls = []

    def vault(state, operation, payload):
        calls.append((operation, payload))
        return {"key": "c3ludGhldGljLWtleS0xNg=="}

    monkeypatch.setattr(issuance_keys, "call", vault)
    app = FastAPI()
    app.include_router(issuance_keys.router)
    response = TestClient(app).post(f"/api/admin/issuance/keys/{card_id}/reveal")
    assert response.status_code == 200
    assert response.json() == {"key": "c3ludGhldGljLWtleS0xNg=="}
    assert response.headers["cache-control"] == "no-store"
    assert calls == [("reveal", {"card_id": str(card_id), "actor": str(actor)})]
    event = state.db.admin_audit.find_one()
    assert event["action"] == "issuance.key.reveal"
    assert "c3ludGhldGljLWtleS0xNg==" not in repr(event)


def test_private_bridge_uses_dedicated_token_and_static_endpoint(monkeypatch):
    state = SimpleNamespace(
        settings=SimpleNamespace(
            issuance_portal_token="synthetic-token-" * 3,
            auth_internal="http://auth-api:8000",
        )
    )
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(
            200, json={"key_ref": "synthetic-ref"}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(issuance_keys.httpx, "post", post)
    assert issuance_keys.call(state, "prepare", {"card_id": "synthetic-card"}) == {
        "key_ref": "synthetic-ref"
    }
    url, kwargs = calls[0]
    assert url == "http://auth-api:8000/auth/issuance-keys/prepare"
    assert kwargs["headers"] == {
        "Authorization": "Bearer " + state.settings.issuance_portal_token
    }
    assert kwargs["follow_redirects"] is False
    assert isfinite(kwargs["timeout"]) and kwargs["timeout"] > 0


def test_provider_error_never_exposes_secret(monkeypatch):
    state = SimpleNamespace(
        settings=SimpleNamespace(
            issuance_portal_token="synthetic-token-" * 3,
            auth_internal="http://auth-api:8000",
        )
    )

    def post(url, **kwargs):
        return httpx.Response(
            500, text="synthetic-secret", request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(issuance_keys.httpx, "post", post)
    with pytest.raises(HTTPException) as error:
        issuance_keys.call(
            state, "reveal", {"card_id": "synthetic-card", "actor": "operator"}
        )
    assert error.value.status_code == 503
    assert "synthetic-secret" not in error.value.detail


def test_backup_forwards_bounded_cursor_and_returns_only_encrypted_envelope(
    privilege, monkeypatch
):
    _, state, actor, _ = privilege
    monkeypatch.setattr(
        issuance_keys, "recent_operator", lambda request: (state, actor)
    )
    calls = []
    envelope = {
        "algorithm": "RSA-OAEP-256+A256GCM",
        "encrypted_key": "c3ludGhldGlj",
        "nonce": "c3ludGhldGlj",
        "ciphertext": "c3ludGhldGlj",
        "cursor": str(ObjectId()),
    }

    def vault(state, operation, payload):
        calls.append((operation, payload))
        return envelope

    monkeypatch.setattr(issuance_keys, "call", vault)
    app = FastAPI()
    app.include_router(issuance_keys.router)
    client = TestClient(app)
    payload = {
        "public_key_pem": "synthetic-public-key" * 5,
        "cursor": str(ObjectId()),
        "limit": 100,
    }
    response = client.post("/api/admin/issuance/keys/backup", json=payload)
    assert response.status_code == 200
    assert response.json() == envelope
    assert response.headers["cache-control"] == "no-store"
    assert calls == [("backup", {"actor": str(actor), **payload})]
    for invalid_fields in ({"limit": 101}, {"cursor": "previous"}):
        invalid = client.post(
            "/api/admin/issuance/keys/backup", json={**payload, **invalid_fields}
        )
        assert invalid.status_code == 422
        assert invalid.headers["cache-control"] == "no-store"
    assert len(calls) == 1


def test_prepare_and_bind_do_not_publish_uid(privilege, monkeypatch):
    _, state, actor, _ = privilege
    card = state.db.physical_cards.insert_one({"subject": actor}).inserted_id
    calls = []

    def vault(state, operation, payload):
        calls.append((operation, payload))
        return {"key_ref": "synthetic-ref"}

    monkeypatch.setattr(issuance_keys, "call", vault)
    assert issuance_keys.prepare(state, str(card)).key_ref == "synthetic-ref"
    assert (
        issuance_keys.bind(state, str(card), "04112233445566").key_ref
        == "synthetic-ref"
    )
    assert calls == [
        ("prepare", {"card_id": str(card)}),
        ("bind", {"card_id": str(card), "uid": "04112233445566"}),
    ]
    assert "uid" not in state.db.physical_cards.find_one({"_id": card})


@pytest.mark.parametrize(
    "key",
    [
        "synthetic-secret",
        "c3ludGhldGlj",
        "c3ludGhldGljLWtleS0xNg",
        "c3ludGhldGljLWtleS0xNh==",
        123,
    ],
)
def test_invalid_revealed_key_is_private(privilege, monkeypatch, key):
    _, state, actor, _ = privilege
    card_id = state.db.physical_cards.insert_one({"subject": actor}).inserted_id
    monkeypatch.setattr(
        issuance_keys, "recent_operator", lambda request: (state, actor)
    )
    monkeypatch.setattr(issuance_keys, "call", lambda *args: {"key": key})
    app = FastAPI()
    app.include_router(issuance_keys.router)
    response = TestClient(app).post(f"/api/admin/issuance/keys/{card_id}/reveal")
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": "Issuance vault returned an invalid response"}
    assert state.db.admin_audit.find_one() is None


@pytest.mark.parametrize("status", [403, 404, 409, 422, 429, 500])
def test_vault_http_errors_are_private(privilege, monkeypatch, status):
    _, state, actor, _ = privilege
    state.settings = SimpleNamespace(
        issuance_portal_token="synthetic-token-" * 3,
        auth_internal="http://auth-api:8000",
    )
    card_id = state.db.physical_cards.insert_one({"subject": actor}).inserted_id
    monkeypatch.setattr(
        issuance_keys, "recent_operator", lambda request: (state, actor)
    )
    monkeypatch.setattr(
        issuance_keys.httpx,
        "post",
        lambda url, **kwargs: httpx.Response(
            status,
            text="synthetic-secret",
            request=httpx.Request("POST", url),
        ),
    )
    app = FastAPI()
    app.include_router(issuance_keys.router)
    response = TestClient(app).post(f"/api/admin/issuance/keys/{card_id}/reveal")
    assert response.status_code == (503 if status == 500 else status)
    assert response.headers["cache-control"] == "no-store"
    assert "synthetic-secret" not in response.text


def test_invalid_vault_envelope_cannot_leak_raw_material():
    with pytest.raises(HTTPException) as error:
        issuance_keys.validated(
            issuance_keys.EncryptedBackup, {"key": "synthetic-secret"}
        )
    assert error.value.status_code == 503
    assert "synthetic-secret" not in error.value.detail
