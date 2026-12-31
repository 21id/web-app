import os
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4

import pytest
from bson import ObjectId
from pymongo import MongoClient

from web21.cards import configure, indexes, issue
from web21.main import app

from .test_api import client as client
from .test_login import signed


@pytest.mark.skipif(
    not os.getenv("TEST_MONGO_URI"), reason="Requires a Mongo replica set"
)
def test_parallel_issuance():
    with MongoClient(os.environ["TEST_MONGO_URI"], tz_aware=True) as client:
        db = client["issuance_test_" + uuid4().hex]
        try:
            indexes(db)
            configure(db, "TAS", "TAS", "Alpha", 5)
            students = [
                {
                    "_id": ObjectId(),
                    "campus": {"short_name": "TAS"},
                    "wave_name": "Alpha",
                }
                for _ in range(12)
            ]

            def allocate(user):
                with client.start_session() as session:
                    return session.with_transaction(lambda s: issue(db, user, s))

            with ThreadPoolExecutor(max_workers=6) as pool:
                cards = list(pool.map(allocate, students * 2))
            assert cards[:12] == cards[12:]
            assert sorted(c["document"] for c in cards[:12]) == [
                f"DTAS {n:06}" for n in range(1, 13)
            ]
            assert sorted(c["student_id"] for c in cards[:12]) == [
                f"01 005 {n:03}" for n in range(1, 13)
            ]
        finally:
            client.drop_database(db.name)


@pytest.mark.skipif(
    not os.getenv("TEST_MONGO_URI"), reason="Requires a Mongo replica set"
)
def test_student_http_card_and_physical_application(client, monkeypatch):
    state = app.state
    with MongoClient(os.environ["TEST_MONGO_URI"], tz_aware=True) as mongo:
        db = mongo["issuance_http_test_" + uuid4().hex]
        try:
            user = state.db.user.find_one()
            db.user.insert_one(user)
            indexes(db)
            configure(db, "TAS", "TAS", "Alpha", 5)
            db.web_profiles.insert_one(
                dict(_id=user["_id"], photo="synthetic", name="Test", surname="Student")
            )
            monkeypatch.setattr(state, "db", db)
            store = Mock()
            store.get_object.side_effect = lambda **kw: {"Body": BytesIO(b"photo")}
            store.generate_presigned_url.return_value = "https://example.org/image"
            monkeypatch.setattr(state, "s3", store, raising=False)
            monkeypatch.setattr(state.settings, "s3_bucket", "test", raising=False)

            assert client.post("/api/login", json=signed(True)).is_success
            assert client.post("/api/card").is_success
            first = db.web_cards.find_one({"_id": user["_id"]})
            assert client.post("/api/card").is_success
            assert db.web_cards.count_documents({}) == 1
            assert db.web_cards.find_one({"_id": user["_id"]}) == first

            path = "/api/physical"
            payload = dict(
                version=client.get(path).json()["version"],
                approve=True,
                card_type="21ID Original",
            )
            assert client.post(path, json=payload).is_success
            row = db.physical_cards.find_one()
            assert db.physical_cards.count_documents({}) == 1
            assert row is not None
            assert row["status"] == "submitted"
            assert row["details"]["photo"].startswith("profiles/print/")
            assert "document" not in row and "document" not in row["details"]
            assert row["details"]["name"] == "Test"
            assert row["details"]["surname"] == "Student"
            counters = list(db.web_counters.find())
            for _ in range(2):
                assert client.get(path).json()["rows"][0]["document"] is None
            assert db.physical_cards.find_one() == row
            assert list(db.web_counters.find()) == counters
            assert client.post(path, json=payload).status_code == 409
            assert db.physical_cards.count_documents({}) == 1
        finally:
            mongo.drop_database(db.name)
