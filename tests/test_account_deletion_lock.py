"""A waiting account is refused everywhere; cancelling restores it."""

# Fixtures are imported from the main deletion tests.
# ruff: noqa: F811

from datetime import timedelta

import httpx
from bson import ObjectId
from fastapi import Request

from web21 import account_deletion, app_keys, platform_auth
from web21.sessions import now

from .test_account_deletion import (  # noqa: F401
    FILES,
    ask,
    db,
    redis,
    state,
    student,
)


def test_every_way_in_is_refused_while_waiting_and_works_after_cancel(state, student):
    uid = student.id
    key = app_keys.PREFIX + "k" * 40
    state.db.web_apps.insert_one(
        {"_id": "mine", "owner": uid, "status": "pending", "client_id": "c"}
    )
    state.db.app_api_keys.insert_one(
        {"app_id": "mine", "hash": app_keys.digest(key), "revoked_at": None}
    )
    state.db.web_apps.insert_one(
        {
            "_id": "prod",
            "status": "approved",
            "client_id": "app",
            "scopes": ["directory:read"],
        }
    )

    def hydra(request):
        if request.url.path.endswith("introspect"):
            return httpx.Response(
                200,
                json={
                    "active": True,
                    "client_id": "app",
                    "sub": str(uid),
                    "scope": "directory:read apps:manage",
                },
            )
        return httpx.Response(204 if request.method == "DELETE" else 200, json=[])

    state.hydra = httpx.Client(
        transport=httpx.MockTransport(hydra), base_url="https://hydra"
    )
    state.settings.room_identity_token = "t" * 40
    state.settings.cli_client_id = "app"
    state.settings.docs_client_id = "docs"
    anyone = student.browser.__class__(student.browser.app, base_url="https://test")

    def checks():
        bearer = {"Authorization": "Bearer token"}
        terminal = {"Authorization": "Bearer " + "t" * 40}

        bearer_key = f"Bearer {key}".encode()

        def keys():
            try:
                app_keys.authenticate(
                    state.db,
                    Request(
                        {"type": "http", "headers": [(b"authorization", bearer_key)]}
                    ),
                )
            except Exception:
                return False
            return True

        return {
            "app token": anyone.get("/api/v1/directory", headers=bearer).status_code
            in (200, 429),
            "terminal": anyone.get(
                "/api/room-identity/resolve?nickname=quitter", headers=terminal
            ).status_code
            == 200,
            "api key": keys(),
            "student of a token": platform_auth.student(state.db, str(uid)) is not None,
            "portal change": student.browser.post("/api/onboarding/finish").status_code
            == 204,
        }

    before = checks()
    assert all(before.values()), before
    state.db.mini_sessions.insert_one({"user_id": uid, "app_id": "prod"})
    assert ask(student.browser).status_code == 201
    during = checks()
    assert not any(during.values()), during
    # Mini-app sessions end at once, and no new app sign-in can be handed off.
    assert not state.db.mini_sessions.count_documents({})
    handoff = student.browser.post("/api/handoff", json={"challenge": "c"})
    assert handoff.status_code == 423
    assert student.browser.delete("/api/me/deletion").status_code == 204
    after = checks()
    assert all(after.values()), after


def test_a_storage_failure_recovers_by_itself(state, student, monkeypatch):
    state.s3.objects[FILES[0]] = b"photo"
    state.db.web_profiles.insert_one({"_id": student.id, "photo": FILES[0]})
    state.db.user.update_one({"_id": student.id}, {"$unset": {"telegram_id": ""}})
    state.db.account_deletions.insert_one(
        {
            "_id": "j",
            "subject": student.id,
            "nickname": "quitter",
            "status": "running",
            "source": "student",
            "requested_at": now(),
            "scheduled_for": now(),
            "next_attempt_at": now(),
            "attempts": 0,
            "steps": [],
            "tombstone": ObjectId(),
        }
    )
    state.s3.fail = 1
    account_deletion.run_due(state)
    assert state.db.account_deletions.find_one()["error_code"] == "ConnectionError"
    later = now() + timedelta(minutes=10)
    monkeypatch.setattr(account_deletion, "now", lambda: later)
    account_deletion.run_due(state)
    assert state.db.account_deletions.find_one()["status"] == "done"
    assert FILES[0] not in state.s3.objects
