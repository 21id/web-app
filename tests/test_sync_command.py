"""The client sync command and its retry loop. Synthetic only."""

import asyncio
import sys
from types import SimpleNamespace

import httpx
import mongomock
import pytest

from web21 import config, sync_clients


class Mongo:
    def __init__(self):
        self.db = mongomock.MongoClient(tz_aware=True).local

    def __getitem__(self, name):
        return self.db

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


def command(monkeypatch, *argv):
    mongo = Mongo()
    settings = SimpleNamespace(
        mongo_uri="mongodb://127.0.0.1:1",
        mongo_db="local",
        hydra_admin="http://127.0.0.1:1",
    )
    monkeypatch.setattr(config, "Settings", lambda: settings)
    monkeypatch.setattr(sync_clients, "MongoClient", lambda *a, **k: mongo)
    monkeypatch.setattr(sys, "argv", ["prog", *argv])
    with pytest.raises(SystemExit) as error:
        sync_clients.main()
    return error.value.code


def test_command_is_a_dry_run_without_apps(monkeypatch, capsys):
    assert command(monkeypatch) == 0
    assert "dry run" in capsys.readouterr().out


def test_command_fails_for_an_unknown_app(monkeypatch, capsys):
    assert command(monkeypatch, "--app", "missing", "--apply") == 1
    assert "no app missing" in capsys.readouterr().out


def test_run_reports_a_failing_oauth_server_and_writes_nothing(monkeypatch, capsys):
    mongo = Mongo()
    mongo.db.web_apps.insert_one(
        {"_id": "a", "name": "Stats", "status": "approved", "client_id": "c"}
    )
    state = SimpleNamespace(
        db=mongo.db,
        hydra=httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(503)),
            base_url="https://hydra",
        ),
    )
    monkeypatch.setattr(sync_clients, "targets", lambda state, row: [("live", "c", {})])

    assert sync_clients.run(state, None, True) == 1

    assert "Stats (live c): failed, HTTPStatusError" in capsys.readouterr().out
    assert "client_addresses" not in mongo.db.web_apps.find_one()


def test_loop_keeps_running_after_a_failed_round(monkeypatch, caplog):
    rounds = []

    async def scenario():
        stopped = asyncio.Event()
        loop = asyncio.get_running_loop()

        def pending(state):
            rounds.append(state)
            if len(rounds) == 1:
                raise RuntimeError("database away")
            loop.call_soon_threadsafe(stopped.set)

        monkeypatch.setattr(sync_clients, "sync_pending", pending)
        monkeypatch.setattr(sync_clients, "RETRY_SECONDS", 0.01)
        await asyncio.wait_for(sync_clients.sync_loop("state", stopped), 5)

    asyncio.run(scenario())

    assert len(rounds) == 2
    assert "OAuth client sync failed" in caplog.text
