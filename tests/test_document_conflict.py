"""Two cards with one legacy number: payments go on, the clash is reported."""

import os
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from bson import ObjectId
from pymongo import MongoClient

from web21 import cards, duplicate_documents, issuance
from web21.sessions import now

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_MONGO_URI"), reason="Requires a Mongo replica set"
)


@pytest.fixture
def db():
    with MongoClient(os.environ["TEST_MONGO_URI"], tz_aware=True) as mongo:
        database = mongo["conflict_test_" + uuid4().hex]
        try:
            cards.indexes(database)
            issuance.indexes(database)
            for name in ("admin_audit", "web_counters", "web_delivery_outbox"):
                if name not in database.list_collection_names():
                    database.create_collection(name)
            yield database
        finally:
            mongo.drop_database(database.name)


def order(db, key, details):
    card, owner = ObjectId(), ObjectId()
    db.physical_cards.insert_one(
        {
            "_id": card,
            "status": "approved",
            "issuance_order_id": key,
            "details": details,
        }
    )
    db.web_card_orders.insert_one(
        {
            "_id": key,
            "owner": owner,
            "series_id": "series",
            "application_id": str(card),
            "active_key": str(card),
            "owner_series": f"series:{owner}",
            "status": "reserved",
            "payment_status": "pending",
            "payment_id": "payment-" + key,
            "payment_method": "uzum",
            "price_tiyin": 100,
            "pickup_campus": "TAS",
            "pickup_campus_code": "TAS",
            "created_at": now(),
        }
    )
    return card


def test_one_clashing_order_does_not_stop_the_payment_pass(db, monkeypatch):
    monkeypatch.setattr(issuance, "prepare_paid_keys", lambda state, row: None)
    db.physical_cards.insert_one({"status": "active", "document": "ATAS000123"})
    clash = order(db, "a", {"document": "ATAS000123"})
    order(db, "b", {})
    db.web_issuance_series.insert_one({"_id": "series", "reserved": 2, "paid": 0})
    provider = Mock()
    provider.status.return_value = {"status": "success", "receipt_url": None}
    state = SimpleNamespace(db=db, multicard=provider)

    for _ in range(2):
        issuance.reconcile_pending(state)

    held = db.web_card_orders.find_one({"_id": "a"})
    assert db.web_card_orders.find_one({"_id": "b"})["status"] == "paid"
    # Kept with its place and card, not paid for in the books, so nothing prints it.
    assert (held["status"], held["payment_id"]) == ("reserved", "payment-a")
    assert held["document_conflict_at"]
    assert "document" not in db.physical_cards.find_one({"_id": clash})
    assert db.web_issuance_series.find_one()["reserved"] == 1
    notes = list(db.admin_audit.find({"action": "issuance.document_conflict"}))
    assert [n["target"] for n in notes] == ["a"]

    # Once the number is free the next pass settles it.
    db.physical_cards.delete_one({"status": "active"})
    db.web_card_orders.update_one({"_id": "a"}, {"$unset": {"payment_checked_at": ""}})
    issuance.reconcile_pending(state)
    assert db.web_card_orders.find_one({"_id": "a"})["status"] == "paid"


def test_the_operator_check_lists_duplicates_and_writes_nothing(
    db, monkeypatch, capsys
):
    ids = [
        db.physical_cards.insert_one(row).inserted_id
        for row in (
            {"document": "ATAS000123", "details": {"document": "ATAS000123"}},
            {"details": {"document": "ATAS000123"}},
            {"details": {"document": "ATAS000999"}},
            {},
        )
    ]
    settings = SimpleNamespace(mongo_uri=os.environ["TEST_MONGO_URI"], mongo_db=db.name)
    monkeypatch.setattr(duplicate_documents, "Settings", lambda: settings)
    before = list(db.physical_cards.find())

    with pytest.raises(SystemExit) as found:
        duplicate_documents.main()

    assert found.value.code == 1
    out = capsys.readouterr().out
    assert f"ATAS000123: {ids[0]} {ids[1]}" in out and "ATAS000999" not in out
    assert list(db.physical_cards.find()) == before
    db.physical_cards.delete_one({"_id": ids[1]})
    duplicate_documents.main()
    assert "no duplicate numbers" in capsys.readouterr().out
