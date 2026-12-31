from datetime import UTC, datetime
from types import SimpleNamespace

import mongomock
import pytest
from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient

from web21 import administration, card_registry


@pytest.fixture
def registry(monkeypatch):
    db = mongomock.MongoClient(tz_aware=True).test
    access = {"allowed": True}

    def current(request):
        return None, None, {"_id": 123 if access["allowed"] else 456}

    monkeypatch.setattr(administration, "current", current)
    app = FastAPI()
    app.state.db = db
    app.state.settings = SimpleNamespace(global_admin_ids="123")
    app.include_router(card_registry.router)
    return TestClient(app), db, access


def test_separates_unpaid_paid_and_legacy_without_disclosing_secrets(registry):
    client, db, _ = registry
    at = datetime(2026, 1, 1, tzinfo=UTC)
    ids = [ObjectId() for _ in range(3)]
    db.user.insert_one({"_id": 9, "nickname": "synthetic", "telegram_id": 987})
    for key in ids:
        db.physical_cards.insert_one(
            {
                "_id": key,
                "subject": 9,
                "status": "submitted",
                "approved_details_at": at,
                "details": {
                    "name": "Synthetic",
                    "surname": "Student",
                    "campus": "TAS",
                    "photo": "secret-photo",
                },
            }
        )
    # A historical allocated document without provisioning is still an application.
    db.physical_cards.update_one({"_id": ids[0]}, {"$set": {"document": "DTAS 000001"}})
    db.physical_cards.update_one(
        {"_id": ids[2]}, {"$set": {"key_ref": "secret-vault-ref", "uid": "secret-uid"}}
    )
    db.web_card_orders.insert_many(
        [
            {
                "_id": "paid",
                "application_id": str(ids[1]),
                "payment_status": "paid",
                "status": "printed",
                "created_at": at,
                "receipt_url": "secret-receipt",
                "payment_id": "secret-payment",
                "price_tiyin": 100,
            },
            {
                "_id": "unpaid",
                "application_id": str(ids[0]),
                "payment_status": "draft",
                "status": "reserved",
                "created_at": at,
            },
        ]
    )
    applications = client.get("/api/admin/card-registry?kind=applications").json()
    assert applications["total"] == 1
    assert applications["rows"][0]["application_id"] == str(ids[0])
    assert applications["rows"][0]["payment_status"] == "draft"
    response = client.get("/api/admin/card-registry?kind=physical")
    assert response.status_code == 200
    physical = response.json()
    assert physical["total"] == 2
    rows = {row["application_id"]: row for row in physical["rows"]}
    assert rows[str(ids[1])]["status"] == "printed"
    assert rows[str(ids[1])]["price_tiyin"] == 100
    assert rows[str(ids[2])]["legacy"] is True
    assert rows[str(ids[2])]["payment_status"] == "legacy"
    assert all(row["nickname"] == "synthetic" for row in rows.values())
    assert "secret" not in response.text
    assert db.admin_audit.count_documents({"action": "card_registry.read"}) == 2


def test_pagination_and_digital_shape(registry):
    client, db, _ = registry
    for subject in (1, 2, 3):
        db.web_cards.insert_one(
            {"_id": subject, "document": f"DTAS 00000{subject}", "spic": "secret-spic"}
        )
    response = client.get("/api/admin/card-registry?kind=digital&offset=1&limit=1")
    assert response.status_code == 200
    page = response.json()
    assert (page["total"], page["offset"], page["limit"]) == (3, 1, 1)
    assert [row["id"] for row in page["rows"]] == ["2"]
    assert page["rows"][0]["application_id"] is None
    assert page["rows"][0]["payment_status"] == "not_applicable"
    assert "spic" not in response.text
    assert (
        client.get("/api/admin/card-registry?kind=digital&offset=10").json()["rows"]
        == []
    )


@pytest.mark.parametrize("query", ["kind=unknown", "offset=-1", "limit=0", "limit=101"])
def test_rejects_invalid_pagination(registry, query):
    client, db, _ = registry
    assert client.get("/api/admin/card-registry?" + query).status_code == 422
    assert db.admin_audit.count_documents({}) == 0


def test_denied_read_does_not_audit_or_return_data(registry):
    client, db, access = registry
    access["allowed"] = False
    assert client.get("/api/admin/card-registry").status_code == 403
    assert db.admin_audit.count_documents({}) == 0
