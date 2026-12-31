"""Operator commands and one-off migrations, on a synthetic in-memory database."""

import json
import sys
from types import SimpleNamespace
from uuid import uuid4

import mongomock
import pytest
from bson import ObjectId

from web21 import drop_intensive_waves, manage, migrate_communities, migrate_preferences
from web21.cards import CORE, indexes


class Database:
    """One in-memory database handed out by every patched MongoClient."""

    def __init__(self):
        self.client = mongomock.MongoClient(tz_aware=True)
        self.db = self.client.local

    def __getitem__(self, name):
        return self.db

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


@pytest.fixture
def world(monkeypatch):
    mongo = Database()
    cfg = SimpleNamespace(
        mongo_uri="mongodb://127.0.0.1:1", mongo_db="local", hydra_admin="http://hydra"
    )
    for module in (
        manage,
        drop_intensive_waves,
        migrate_preferences,
        migrate_communities,
    ):
        monkeypatch.setattr(module, "Settings", lambda: cfg)
        monkeypatch.setattr(module, "MongoClient", lambda *a, **k: mongo)
    indexes(mongo.db)

    def run(*argv, module=manage):
        monkeypatch.setattr(sys, "argv", ["prog", *argv])
        module.main()

    return mongo.db, run


def student(db, nickname, **fields):
    return db.user.insert_one(
        {
            "nickname": nickname,
            "is_verified": True,
            "campus": {"short_name": "TAS"},
            **fields,
        }
    ).inserted_id


def refused(run, *argv):
    with pytest.raises(SystemExit) as error:
        run(*argv)
    assert error.value.code == 2


def test_wave_is_configured_and_bounded(world):
    db, run = world
    refused(run, "wave", "TAS", "tas", "Alpha", "1")
    refused(run, "wave", "TAS", "TSH", "Alpha", "1000")
    refused(run, "wave", "TAS", "TSH", "Alpha", "0")
    assert not db.web_waves.count_documents({})
    run("wave", "TAS", "TSH", "Alpha", "7")
    assert db.web_waves.find_one({"campus": "TAS", "wave": "Alpha"})["number"] == 7


def test_adm_flags_only_a_verified_student_without_a_card(world):
    db, run = world
    key = student(db, "ann")
    carded = student(db, "bob")
    db.web_cards.insert_one({"_id": carded})
    student(db, "eve", is_verified=False)
    for nickname in ("bob", "eve", "nobody"):
        refused(run, "adm", nickname)
    assert not db.web_adm.count_documents({})
    run("adm", "ann")
    assert db.web_adm.find_one({"_id": key})["adm"] is True


def test_tribe_moves_members_between_tribes(world):
    db, run = world
    ann, bob = student(db, "ann"), student(db, "bob")
    refused(run, "tribe", "TAS", "Red", "http://logo", "ann")
    refused(run, "tribe", "TAS", "Red", "https://logo", "ann", "ghost")
    assert not db.web_tribes.count_documents({})
    run("tribe", "TAS", "Red", "https://logo", "ann", "bob")
    run("tribe", "TAS", "Blue", "https://logo2", "bob")
    red = db.web_tribes.find_one({"name": "Red"})
    blue = db.web_tribes.find_one({"name": "Blue"})
    assert red["members"] == [ann] and blue["members"] == [bob]


def app_row(db, status="approved", source="hosted", **fields):
    key = str(uuid4())
    db.web_apps.insert_one(
        {"_id": key, "status": status, "mini": {"source": source}, **fields}
    )
    return key


def test_directory_name_goes_to_one_hosted_app(world):
    db, run = world
    external = app_row(db, source="external")
    pending = app_row(db, status="pending")
    refused(run, "directory", external)
    refused(run, "directory", pending)
    first, second = app_row(db), app_row(db)
    run("directory", first)
    assert db.web_apps.find_one({"_id": first})["mini"]["slug"] == "directory"
    refused(run, "directory", second)
    assert "slug" not in db.web_apps.find_one({"_id": second})["mini"]


def test_requests_lists_only_open_ones(world, capsys):
    db, run = world
    waiting = app_row(db, status="pending")
    done = app_row(db)
    run("requests")
    out = capsys.readouterr().out
    assert waiting in out and done not in out


def test_reject_only_touches_pending_requests(world):
    db, run = world
    waiting, live = app_row(db, status="pending"), app_row(db)
    run("reject", waiting)
    run("reject", live)
    assert db.web_apps.find_one({"_id": waiting})["status"] == "rejected"
    assert db.web_apps.find_one({"_id": live})["status"] == "approved"


def test_approve_and_security_review_use_the_oauth_server(world, monkeypatch):
    db, run = world
    seen = []
    key = str(uuid4())
    monkeypatch.setattr(
        manage,
        "approve",
        lambda db, hydra, app_id, settings: seen.append((app_id, str(hydra.base_url))),
    )
    monkeypatch.setattr(
        manage,
        "set_security_review",
        lambda hydra, app_id, passed: seen.append((app_id, passed)),
    )
    run("approve", key)
    run("security-review", key, "passed")
    run("security-review", key, "revoke")
    assert seen == [(key, "http://hydra"), (key, True), (key, False)]
    refused(run, "approve", "not-a-uuid")


def test_legacy_numbers_are_dry_run_until_confirmed(world, monkeypatch, capsys):
    db, run = world
    key = str(ObjectId())
    writes = []
    monkeypatch.setattr(
        manage.physical,
        "legacy_unpaid_numbers",
        lambda db, keys=None: [{"id": key}],
    )
    monkeypatch.setattr(
        manage.physical,
        "unset_legacy_numbers",
        lambda db, keys, dry_run: writes.append((keys, dry_run)) or len(keys),
    )
    run("legacy-physical-numbers")
    assert json.loads(capsys.readouterr().out) == {
        "eligible": 1,
        "candidate_ids": [key],
    }
    command = "legacy-physical-numbers"
    confirm = ("--confirm", "UNSET_LEGACY_NUMBERS")
    refused(run, command, "--apply", "--ids", key)
    refused(run, command, "--ids", key, *confirm)
    refused(run, command, "--apply", *confirm)
    refused(run, command, "--ids", "nope")
    assert not writes
    run(command, "--apply", "--ids", key, key, *confirm)
    assert writes == [([key], False)]


def waves(db):
    """One intensive-only wave unused, one already counted, one core wave."""
    for wave, number in (("Sand", 3), ("Used", 4), ("Core", 5), ("Zero", 0)):
        db.web_waves.insert_one(
            {"_id": f"TAS:{wave}", "campus": "TAS", "wave": wave, "number": number}
        )
    sand = student(db, "s", wave_name="Sand", parallel="I_TAS_1")
    student(db, "u", wave_name="Used", parallel="I_TAS_2")
    student(db, "c", wave_name="Core", parallel=CORE)
    db.web_counters.insert_one({"_id": "wave:TAS:Used", "value": 1})
    db.web_cards.insert_one({"_id": sand, "student_id": "01 003 001"})


def test_intensive_waves_are_removed_only_with_apply(world, capsys):
    db, run = world
    waves(db)
    run(module=drop_intensive_waves)
    out = capsys.readouterr().out
    assert "intensive wave: TAS Sand number 3" in out
    assert "carry a wave number: 1" in out
    assert "1 waves use number 0" in out
    assert db.web_waves.count_documents({}) == 4
    run("--apply", module=drop_intensive_waves)
    assert {w["wave"] for w in db.web_waves.find()} == {"Used", "Core", "Zero"}
    assert db.web_cards.find_one()["student_id"] == "01 003 001"


def test_preferences_migration_keeps_explicit_choices(world, capsys):
    db, run = world
    off = student(db, "off", app_invites_opt_in=False)
    kept = student(db, "kept", app_invites_opt_in=False, app_messages=True)
    db.web_profiles.insert_many(
        [
            {"_id": off, "face_room_at": 1},
            {"_id": kept, "face_room_at": 1, "face_room_choice": "off"},
            {"_id": ObjectId(), "face_reference": "x"},
        ]
    )
    run(module=migrate_preferences)
    assert "messages_off: 1" in capsys.readouterr().out
    assert db.web_profiles.find_one({"_id": off}).get("face_room_choice") is None
    run("--apply", module=migrate_preferences)
    assert db.user.find_one({"_id": off})["app_messages"] is False
    assert db.user.find_one({"_id": kept})["app_messages"] is True
    profile = db.web_profiles.find_one({"_id": off})
    assert (profile["face_room_choice"], profile["face_room_choice_at"]) == ("on", 1)
    assert db.web_profiles.find_one({"_id": kept})["face_room_choice"] == "off"
    run("--apply", module=migrate_preferences)
    assert "written messages_off: 0" in capsys.readouterr().out


def test_community_migration_command(world, capsys):
    db, run = world
    db.chat.insert_one(
        {"_id": 1, "community_id": "c1", "title": "Club", "is_public": True}
    )
    command = {"module": migrate_communities}
    run(**command)
    assert "dry run" in capsys.readouterr().out
    assert "visibility" not in db.chat.find_one()
    run("--apply", **command)
    out = capsys.readouterr().out
    run_id = out.split("run_id: ")[1].split()[0]
    assert db.chat.find_one()["visibility"] == "public"
    # The previous release hides it afterwards: that must still be applied.
    db.chat.update_one({}, {"$set": {"is_public": False}})
    with pytest.raises(SystemExit) as pending:
        run("--later-changes", **command)
    assert "--apply" in str(pending.value.code)
    assert db.chat.find_one()["visibility"] == "public"
    run("--later-changes", "--apply", **command)
    assert db.chat.find_one()["visibility"] == "private"
    run("--rollback", run_id, **command)
    assert db.chat.find_one()["visibility"] == "private"
    run("--rollback", run_id, "--apply", **command)
    assert db.chat.find_one()["is_public"] is False
