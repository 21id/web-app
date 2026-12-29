"""Startup and shutdown of the whole app against a real MongoDB; nothing else is reached."""

import asyncio
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient

from scripts.run_local import local_settings
from web21 import main


@pytest.fixture
def start(monkeypatch):
    uri = os.environ["TEST_MONGO_URI"]
    name = "21id_test_" + uuid4().hex
    state = main.app.state
    before = dict(state._state)

    def run(**values):
        settings = local_settings(
            {"MONGO_URI": uri, "MONGO_DB": name, "OTP_KEY": "k" * 32}
        ).model_copy(update=values)
        monkeypatch.setattr(main, "Settings", lambda: settings)
        return TestClient(main.app, base_url="https://test")

    yield run, name
    state._state.clear()
    state._state.update(before)
    with MongoClient(uri) as client:
        client.drop_database(name)


@pytest.mark.skipif(not os.getenv("TEST_MONGO_URI"), reason="Requires a real MongoDB")
@pytest.mark.parametrize("live", [False, True])
def test_startup_creates_indexes_and_payments_only_when_live(start, live):
    run, name = start
    extra = (
        {
            "multicard_live_enabled": True,
            "multicard_store_uuid": str(uuid4()),
            "multicard_store_id": 1,
            "issuance_fiscal_name": "Card",
            "issuance_fiscal_mxik": "1",
            "issuance_fiscal_package_code": "1",
        }
        if live
        else {}
    )
    with run(**extra):
        state = main.app.state
        assert (state.multicard is not None) is live
        assert (state.issuance_ofd is not None) is live
        assert len(state.db.security_events.index_information()) > 1
        assert len(state.db.web_widgets.index_information()) > 1
    # A second start over the same data must not fail on the existing indexes.
    with run(**extra):
        pass


def test_reconciliation_survives_a_failed_round(monkeypatch, caplog):
    rounds = []

    async def scenario():
        stopped = asyncio.Event()
        loop = asyncio.get_running_loop()

        def pending(state):
            rounds.append(state)
            if len(rounds) == 1:
                raise RuntimeError("provider away")
            loop.call_soon_threadsafe(stopped.set)

        real = asyncio.wait_for

        monkeypatch.setattr(main.issuance, "reconcile_pending", pending)
        monkeypatch.setattr(
            main.asyncio, "wait_for", lambda waiting, timeout: real(waiting, 0.01)
        )
        await real(main.reconcile_issuance("state", stopped), 5)

    asyncio.run(scenario())

    assert rounds == ["state", "state"]
    assert "reconciliation failed" in caplog.text
