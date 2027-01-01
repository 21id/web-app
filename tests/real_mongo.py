"""The usual test client, on a real MongoDB when TEST_MONGO_URI names one."""

import os
from uuid import uuid4

import pytest
from pymongo import MongoClient

from web21.cards import indexes
from web21.main import app

from .test_api import client as memory_client

__all__ = ["client", "memory_client", "real"]

real = pytest.mark.skipif(
    not os.getenv("TEST_MONGO_URI"), reason="Requires a real MongoDB"
)


@pytest.fixture
def client(memory_client):
    if not (uri := os.getenv("TEST_MONGO_URI")):
        yield memory_client
        return
    user = app.state.db.user.find_one()
    with MongoClient(uri, tz_aware=True) as mongo:
        db = mongo["21id_test_" + uuid4().hex]
        try:
            indexes(db)
            db.user.insert_one(user)
            app.state.db = db
            yield memory_client
        finally:
            mongo.drop_database(db.name)
