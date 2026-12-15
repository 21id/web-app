import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from bson import ObjectId
from pymongo import MongoClient

from web21.cards import configure, indexes, issue


@pytest.mark.skipif(
    not os.getenv("TEST_MONGO_URI"), reason="Requires a Mongo replica set"
)
def test_parallel_issuance():
    with MongoClient(os.environ["TEST_MONGO_URI"]) as client:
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
