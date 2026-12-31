"""After "This was not me" nothing from that sign-in is left, and nothing older goes."""

import asyncio
from datetime import timedelta

import httpx
import pytest

from web21 import account_deletion, disown
from web21.main import app
from web21.sessions import now

from .test_api import client  # noqa: F401  (fixture)


@pytest.fixture
def world(client, monkeypatch):  # noqa: F811
    state = app.state
    db = state.db
    uid = db.user.find_one()["_id"]
    since = now() - timedelta(minutes=5)
    old, new = since - timedelta(days=1), since + timedelta(seconds=30)
    calls = []
    monkeypatch.setattr(
        account_deletion,
        "undo_since",
        lambda s, u, at, session=None: calls.append((u, session)) or ["deletion"],
    )
    for key, at in (("old", old), ("new", new)):
        db.auth_passkeys.insert_one(
            {"_id": key, "subject": str(uid), "created_at": at, "revoked_at": None}
        )
        db.app_api_keys.insert_one({"_id": key, "app_id": "a", "revoked_at": None})
        db.security_events.insert_one(
            {
                "action": "app.key.create",
                "actor_id": uid,
                "at": at,
                "meta": {"key_id": key},
            }
        )
    db.web_devices.insert_one(
        {"_id": "d", "secret": "s", "members": {str(uid): "email"}}
    )
    db.web_signin_revocations.insert_one(
        {
            "_id": "r",
            "subject": uid,
            "since": since,
            "had_telegram": None,
            "telegram_id": 777,
            "session": "d",
            "full": True,
            "status": "pending",
            "attempts": 0,
            "next_attempt_at": since,
            "changes": [],
        }
    )
    return state, db, uid, calls


def job(db):
    return db.web_signin_revocations.find_one()


def test_only_what_the_sign_in_added_is_removed(world):
    state, db, uid, calls = world
    db.web_profiles.insert_one(
        {"_id": uid, "face_consent_at": now(), "face_reference": "x"}
    )
    disown.run_due(state)
    assert job(db)["status"] == "done"
    assert set(job(db)["changes"]) == {
        "sessions",
        "telegram",
        "passkey",
        "face",
        "keys",
        "deletion",
    }
    assert "telegram_id" not in db.user.find_one({"_id": uid})
    for rows in (db.auth_passkeys, db.app_api_keys):
        assert rows.find_one({"_id": "new"})["revoked_at"]
        assert not rows.find_one({"_id": "old"})["revoked_at"]
    assert "face_reference" not in db.web_profiles.find_one({"_id": uid})
    assert not db.web_devices.count_documents({})
    assert calls and calls[0][0] == uid


def test_what_existed_before_stays(world):
    state, db, uid, _ = world
    db.web_signin_revocations.update_one({}, {"$set": {"had_telegram": 123}})
    db.web_profiles.insert_one(
        {
            "_id": uid,
            "face_consent_at": now() - timedelta(days=2),
            "face_reference": "x",
        }
    )
    disown.run_due(state)
    assert db.user.find_one({"_id": uid})["telegram_id"] == 123
    assert db.web_profiles.find_one({"_id": uid})["face_reference"] == "x"
    assert not {"telegram", "face"} & set(job(db)["changes"])


def test_a_failed_step_is_retried_and_not_reported_done(world):
    state, db, uid, _ = world
    working = state.hydra
    state.hydra = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        base_url="https://hydra",
    )
    disown.run_due(state)
    assert job(db)["status"] == "pending" and job(db)["next_attempt_at"] > now()
    disown.run_due(state)
    assert job(db)["attempts"] == 1
    state.hydra = working
    db.web_signin_revocations.update_one({}, {"$set": {"next_attempt_at": now()}})
    disown.run_due(state)
    done = job(db)
    assert done["status"] == "done"
    # What the first try removed is still listed.
    assert {"passkey", "keys", "telegram", "sessions"} <= set(done["changes"])


def test_the_loop_finishes_queued_jobs_and_stops(world):
    state, db, _, _ = world

    async def run():
        stopped = asyncio.Event()
        task = asyncio.create_task(disown.loop(state, stopped))
        while job(db)["status"] != "done":
            await asyncio.sleep(0.01)
        stopped.set()
        await task

    asyncio.run(asyncio.wait_for(run(), timeout=5))


def limited(db):
    db.web_signin_revocations.update_one({}, {"$set": {"full": False}})


def event(db, action, uid, device):
    db.security_events.insert_one(
        {
            "action": action,
            "actor_id": uid,
            "subject_id": uid,
            "device_id": device,
            "at": now(),
            "meta": {"key_id": device},
        }
    )


def test_a_stranger_takes_back_only_what_that_session_added(world):
    state, db, uid, calls = world
    limited(db)
    since = job(db)["since"]
    for key, device in (("mine", "d"), ("other", "elsewhere")):
        db.auth_passkeys.insert_one(
            {
                "_id": key,
                "subject": str(uid),
                "created_at": now(),
                "revoked_at": None,
                "portal_session": device,
            }
        )
        db.app_api_keys.insert_one({"_id": device, "app_id": "a", "revoked_at": None})
        event(db, "app.key.create", uid, device)
    db.web_devices.insert_many(
        [
            {"_id": "older", "secret": "1", "members": {str(uid): "email"}},
            {"_id": "by-key", "secret": "2", "members": {str(uid): "passkey:mine"}},
        ]
    )
    db.web_devices.update_one({"_id": "d"}, {"$set": {"secret": "3"}})
    db.web_profiles.insert_one(
        {"_id": uid, "face_consent_at": since, "face_reference": "x"}
    )
    # Apps this session signed in to must ask again; what the student allowed them,
    # and command-line access, stays.
    asked = []
    state.hydra = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: asked.append(str(r.url)) or httpx.Response(204)
        ),
        base_url="https://hydra",
    )

    disown.run_due(state)

    assert job(db)["status"] == "done"
    assert db.auth_passkeys.find_one({"_id": "mine"})["revoked_at"]
    assert not db.auth_passkeys.find_one({"_id": "other"})["revoked_at"]
    assert not db.auth_passkeys.find_one({"_id": "new"})["revoked_at"]
    assert db.app_api_keys.find_one({"_id": "d"})["revoked_at"]
    assert not db.app_api_keys.find_one({"_id": "elsewhere"})["revoked_at"]
    assert [d["_id"] for d in db.web_devices.find()] == ["older"]
    # Nothing in this session enrolled a face, asked to delete or linked Telegram.
    assert db.web_profiles.find_one({"_id": uid})["face_reference"] == "x"
    assert db.user.find_one({"_id": uid})["telegram_id"] == 123
    assert calls == []
    assert asked == [f"https://hydra/admin/oauth2/auth/sessions/login?subject={uid}"]


def test_a_stranger_takes_back_the_face_link_and_requests_of_that_session(world):
    state, db, uid, calls = world
    limited(db)
    db.web_profiles.insert_one(
        {"_id": uid, "face_consent_at": now(), "face_reference": "x"}
    )
    for action in (
        "face.enroll",
        "auth.recovery.telegram_link",
        "account.deletion.request",
    ):
        event(db, action, uid, "d")
    disown.run_due(state)
    assert "face_reference" not in db.web_profiles.find_one({"_id": uid})
    assert "telegram_id" not in db.user.find_one({"_id": uid})
    assert calls == [(uid, "d")]


@pytest.mark.parametrize("state_of", ["gone", "running"])
def test_a_deleted_account_is_never_reported_as_done(world, state_of):
    state, db, uid, _ = world
    if state_of == "gone":
        db.user.delete_one({"_id": uid})
    else:
        db.account_deletions.insert_one({"subject": uid, "status": "running"})
    disown.run_due(state)
    assert job(db)["status"] == "done"
    assert job(db)["changes"] == ["deletion_started"]
