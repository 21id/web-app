"""Broadcasts, notices, student management and history. Synthetic data only."""

import asyncio
import csv
import io
import os
import re
from datetime import timedelta
from uuid import uuid4

import pytest
from bson import ObjectId
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError

from web21 import admin_activity, admin_broadcasts, broadcast_rules, security_events
from web21.main import app
from web21.sessions import now

from .test_api import client as client
from .test_login import signed

PREFIXES = (
    "/api/admin/broadcasts",
    "/api/admin/sign-ins",
    "/api/admin/overview",
    "/api/admin/export",
    "/api/admin/students/{key}/",
)


def routes():
    for path, operations in app.openapi()["paths"].items():
        if path.startswith(PREFIXES):
            for method in operations:
                yield method, path


@pytest.fixture
def world(client):
    db = app.state.db
    for module in (admin_broadcasts, admin_activity):
        asyncio.run(module.indexes(db))
    me = db.user.find_one()["_id"]
    db.user.update_one({"_id": me}, {"$set": {"verified_at": now()}})
    other = ObjectId()
    db.user.insert_one(
        {
            "_id": other,
            "is_verified": True,
            "nickname": "other",
            "telegram_id": 222,
            "campus": {"short_name": "SKD"},
            "wave_name": "Beta",
            "parallel": "Core program",
            "verified_at": now() - timedelta(days=100),
            "search_enabled_at": now() - timedelta(days=1),
        }
    )
    assert client.post("/api/login", json=signed(True)).status_code == 200
    app.state.settings.global_admin_ids = str(me)
    return client, db, me, other


def draft(client, **changes):
    body = {"title": "News", "texts": {"en": "Hello", "ru": "Privet"}} | changes
    response = client.post("/api/admin/broadcasts", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def test_every_route_denies_other_students(world):
    client, db, me, other = world
    app.state.settings.global_admin_ids = ""
    seen = list(routes())
    assert len(seen) >= 39
    body = {
        "reason": "because",
        "title": "t",
        "texts": {"en": "x"},
        "revision": 1,
        "is_default": True,
        "direction": "send",
        "until": None,
        "hidden": True,
        "action": "start",
        "text": "note",
    }
    for method, path in seen:
        url = path.replace("{key}", str(other) if "students" in path else str(uuid4()))
        url = re.sub(r"\{[a-z_]+\}", str(uuid4()), url) + "?reason=because&revision=1"
        fields = app.openapi()["paths"][path][method]
        sent = None
        if "multipart/form-data" in str(fields.get("requestBody")):
            response = client.request(
                method.upper(), url, files={"file": b"x"}, data={"revision": "1"}
            )
            assert response.status_code == 403, (method, path, response.text)
            continue
        if "requestBody" in fields:
            schema = str(fields["requestBody"])
            name = schema.split("#/components/schemas/")[-1].split("'")[0]
            allowed = app.openapi()["components"]["schemas"][name]["properties"]
            sent = {k: v for k, v in body.items() if k in allowed}
        response = client.request(method.upper(), url, json=sent)
        assert response.status_code == 403, (method, path, response.text)


def test_audience_rules_and_language_fallback(world):
    client, db, me, other = world
    row = draft(client)

    def count(**audience):
        return client.post(
            f"/api/admin/broadcasts/{row['id']}/audience-count",
            json={"audience": audience},
        ).json()["count"]

    assert count() == 2
    assert count(campuses=["SKD"]) == 1
    assert count(campuses=["samarkand"]) == 1
    assert count(waves=["Alpha"]) == 1
    assert count(parallels=["core"]) == 1
    assert count(parallels=["intensive"]) == 0
    bad = client.post(
        "/api/admin/broadcasts",
        json={"title": "t", "texts": {"en": "x"}, "audience": {"campuses": ["nope"]}},
    )
    assert bad.status_code == 422
    assert broadcast_rules.pick({"ru": "r", "en": "e"}, "tg") == "r"
    assert broadcast_rules.pick({"uz_new": "n", "en": "e"}, "uz") == "n"
    assert broadcast_rules.pick({"ru": "r"}, "en") == "r"


def test_double_send_and_one_at_a_time(world):
    client, db, *_ = world
    first, second = draft(client), draft(client)

    def send(row, revision=1):
        return client.post(
            f"/api/admin/broadcasts/{row['id']}/send", json={"revision": revision}
        )

    assert send(first, 2).json()["code"] == "revision_changed"
    assert send(first).json()["status"] == "sending"
    assert send(first).json()["code"] == "already_sent"
    # mongomock does not enforce partial indexes; a real MongoDB refuses the second.
    edit = client.patch(
        f"/api/admin/broadcasts/{first['id']}",
        json={"revision": 1, "texts": {"en": "changed"}},
    )
    assert edit.json()["code"] == "already_sent"
    db.broadcast_deliveries.insert_one(
        {"_id": "d", "broadcast_id": first["id"], "status": "pending"}
    )
    canceled = client.post(f"/api/admin/broadcasts/{first['id']}/cancel").json()
    assert canceled["status"] == "canceled"
    assert db.broadcast_deliveries.find_one({"_id": "d"})["error_code"] == "canceled"
    assert "sending" not in db.broadcasts.find_one({"_id": first["id"]})
    assert send(second).status_code == 200


def test_default_reaches_new_students_only_and_can_be_dismissed(world):
    client, db, me, other = world
    row = draft(client)
    url = f"/api/admin/broadcasts/{row['id']}/default"
    assert client.patch(url, json={"is_default": True}).json()["position"] == 0

    def mine():
        return [
            n["text"] for n in client.get("/api/me/notices?lang=ru").json()["items"]
        ]

    # Registered before the message became a default: not sent, so not shown.
    assert mine() == []
    db.user.update_one({"_id": me}, {"$set": {"verified_at": now()}})
    assert mine() == ["Privet"]
    edit = client.patch(
        f"/api/admin/broadcasts/{row['id']}",
        json={"revision": 1, "texts": {"ru": "Novoe"}},
    )
    assert edit.status_code == 200 and mine() == ["Novoe"]
    assert client.post(f"/api/me/notices/{row['id']}/dismiss").status_code == 204
    assert mine() == []
    assert client.delete(f"/api/admin/broadcasts/{row['id']}").status_code == 409


def test_sharing_never_widens(world):
    client, db, me, other = world
    base = f"/api/admin/students/{other}"
    wider = {"reason": "please", "phone": "students"}
    assert client.patch(base + "/sharing", json=wider).status_code == 422
    narrow = {"reason": "please", "telegram": "nobody"}
    assert client.patch(base + "/sharing", json=narrow).status_code == 204
    sharing = db.web_profiles.find_one({"_id": other})["contact_sharing"]
    assert sharing == {"telegram": "nobody"}


def test_administrator_accounts_are_protected(world):
    client, db, me, other = world
    app.state.settings.global_admin_ids = f"{me},{other}"
    base = f"/api/admin/students/{other}"
    reason = {"reason": "test reason"}
    assert (
        client.patch(base + "/profile", json=reason | {"name": "X"}).json()["code"]
        == "administrator_account"
    )
    for response in (
        client.post(base + "/sessions/end-all", json=reason),
        client.delete(base + "/passkeys/x?reason=because"),
        client.delete(base + "/factors?reason=because"),
        client.post(base + "/face/remove", json=reason),
    ):
        assert response.status_code == 403


def test_changes_notify_the_student_and_need_a_recent_sign_in(world):
    client, db, me, other = world
    base = f"/api/admin/students/{other}"
    change = {"reason": "typo in name", "name": "Ali", "language": "uz"}
    assert client.patch(base + "/profile", json=change).status_code == 204
    assert db.web_profiles.find_one({"_id": other})["name"] == "Ali"
    assert db.user.find_one({"_id": other})["language"] == "uz"
    notice = db.web_delivery_outbox.find_one({"kind": "admin_change"})
    assert notice["subject"] == other and notice["changes"] == ["language", "name"]
    wave = client.patch(base + "/profile", json=change | {"wave_name": "Gamma"})
    assert wave.status_code == 422
    db.web_devices.update_many({}, {"$unset": {"face_reauth": ""}})
    stale = client.post(base + "/sessions/end-all", json={"reason": "stolen phone"})
    assert stale.status_code == 428


def test_history_shows_failures_and_no_secrets(world):
    client, db, me, other = world
    security_events.write(
        db,
        action="auth.signin",
        outcome="failed",
        subject_id=other,
        method="passkey",
        meta={"reason_code": "bad", "code": "123456", "token": "secret-token"},
    )
    # A writer outside this service may have stored more than it should.
    db.security_events.update_one(
        {"subject_id": other}, {"$set": {"meta.password": "hunter2"}}
    )
    db.auth_attempt.insert_one(
        {
            "_id": "att",
            "user_id": str(other),
            "method": "push",
            "status": "expired",
            "created_at": now() - timedelta(minutes=5),
            "code_hash": "secret-hash",
            "context": {"ip": "203.0.113.9", "device": "Safari on iPhone"},
        }
    )
    db.delegated_messages.insert_one(
        {
            "_id": "m",
            "from_user_id": other,
            "to_user_id": me,
            "values": {"room": "secret-room"},
            "status": "pending",
            "created_at": now(),
        }
    )
    base = f"/api/admin/students/{other}"
    first = client.get(base + "/sign-ins?limit=1").json()
    second = client.get(base + f"/sign-ins?limit=1&after={first['next']}").json()
    assert [first["items"][0]["outcome"], second["items"][0]["outcome"]] == [
        "failed",
        "expired",
    ]
    assert second["next"] is None
    everything = " ".join(
        client.get(url).text
        for url in (
            base + "/sign-ins",
            base + "/activity",
            base + "/messages",
            "/api/admin/sign-ins?campus=SKD",
        )
    )
    for secret in ("123456", "secret-token", "hunter2", "secret-hash", "secret-room"):
        assert secret not in everything
    assert db.security_events.find_one({"action": "admin.student.view.sign_ins"})


def test_failed_telegram_sign_in_is_recorded(world):
    client, db, *_ = world
    data = signed(True)
    data["init_data"] = data["init_data"][:-64] + "0" * 64
    assert client.post("/api/login", json=data).status_code == 401
    assert db.security_events.find_one({"action": "auth.signin", "outcome": "failed"})


def test_export_has_no_contacts_and_overview_counts(world):
    client, db, me, other = world
    db.user.update_one({"_id": other}, {"$set": {"nickname": "=cmd", "phone": "+1"}})
    csv = client.get("/api/admin/export/students.csv?campus=SKD")
    assert csv.text.splitlines() == [
        "nickname,campus,wave,parallel,registered_at",
        f"'=cmd,SKD,Beta,core,{(now() - timedelta(days=100)).date()}",
    ]


@pytest.mark.skipif(not os.getenv("TEST_MONGO_URI"), reason="Requires a real MongoDB")
def test_real_mongo_allows_one_sending_broadcast():
    with MongoClient(os.environ["TEST_MONGO_URI"], tz_aware=True) as mongo:
        db = mongo["admin_test_" + uuid4().hex]
        try:
            asyncio.run(admin_broadcasts.indexes(db))
            asyncio.run(admin_activity.indexes(db))
            db.broadcasts.insert_many([{"sending": True}, {}, {}])
            with pytest.raises(DuplicateKeyError):
                db.broadcasts.insert_one({"sending": True})
        finally:
            mongo.drop_database(db.name)


def test_overview_and_student_pages_answer(world):
    client, db, me, other = world
    overview = client.get("/api/admin/overview").json()
    assert overview["students"]["total"] == 2
    assert overview["sign_ins"][0]["ok"] == 1
    base = f"/api/admin/students/{other}"
    for page in ("sessions", "factors", "grants", "communities", "cards", "apps"):
        assert client.get(f"{base}/{page}").status_code == 200, page
    note = {"text": "asked for help"}
    assert client.post(base + "/notes", json=note).status_code == 201
    assert client.get(base + "/notes").json()["items"][0]["text"] == note["text"]
    assert client.get(base + "/reports").json() == {"against": [], "made": []}
    pause = {"reason": "too many", "direction": "send", "until": "2099-01-01T00:00:00Z"}
    assert client.put(base + "/notification-pause", json=pause).status_code == 204


def test_exported_values_never_become_formulas_in_any_locale(world):
    client, db, me, other = world
    db.user.update_one({"_id": other}, {"$set": {"wave_name": 'a;=1+1;"x",@y'}})
    text = client.get("/api/admin/export/students.csv").text
    for delimiter in (",", ";"):
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            assert not any(v.lstrip().startswith(("=", "@")) for v in row), row
