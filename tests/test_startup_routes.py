"""Synthetic HTTP checks for route registration and browser/bearer boundaries."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from web21.main import app


def test_notification_send_requires_bearer_without_browser_header():
    client = TestClient(app, base_url="https://test")
    response = client.post(
        "/api/app-notifications/send",
        json={
            "template_id": str(uuid4()),
            "recipient": "student",
            "values": {},
            "idempotency_key": str(uuid4()),
        },
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Active application bearer required"


@pytest.mark.parametrize(
    "path",
    [
        "/api/app-notifications/preference",
        "/api/app-notifications/send/",
        "/api/issuance/checkout",
        "/api/admin/issuance/keys/backup",
        "/api/directory/visibility",
    ],
)
def test_other_mutations_keep_browser_guard(path):
    response = TestClient(app, base_url="https://test").post(path, json={})
    assert response.status_code == 403
    assert response.json()["detail"] == "Missing request header"


def test_generated_contract_includes_typed_feature_responses():
    response = TestClient(app, base_url="https://test").get("/api/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    for path, method in (
        ("/api/issuance/series", "get"),
        ("/api/admin/issuance/keys/backup", "post"),
        ("/api/admin/card-registry", "get"),
        ("/api/app-notifications/send", "post"),
        ("/api/directory", "get"),
    ):
        body = schema["paths"][path][method]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        assert "$ref" in body or "$ref" in body.get("items", {})
    assert "no-store" in response.headers["cache-control"]
