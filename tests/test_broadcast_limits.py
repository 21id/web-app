"""Refused and conflicting changes to broadcast messages. Synthetic data only."""

from datetime import timedelta
from uuid import uuid4

from web21.main import app
from web21.sessions import now

from .test_admin_tools import draft
from .test_admin_tools import world as world
from .test_api import client as client
from .test_directory import MemoryRedis

URL = "/api/admin/broadcasts"


def recent(db, me):
    db.web_devices.update_one(
        {}, {"$set": {"face_reauth": {"subject": me, "at": now()}}}
    )


def stale(db):
    db.web_devices.update_one(
        {}, {"$set": {"face_reauth.at": now() - timedelta(hours=1)}}
    )


def test_bad_content_is_refused_and_nothing_stored(world):
    client, db, me, other = world
    for body in (
        {"texts": {"en": "   "}},
        {"texts": {"en": "x" * 3501}},
        {"button": {"labels": {"en": " "}, "url": "https://example.org"}},
        {"button": {"labels": {"en": "Go"}, "url": "http://example.org"}},
    ):
        payload = {"title": "t", "texts": {"en": "x"}} | body
        assert client.post(URL, json=payload).status_code == 422, body
    assert not db.broadcasts.count_documents({})


def test_edit_keeps_the_revision_honest(world):
    client, db, me, other = world
    row = draft(client, button={"labels": {"en": "Go"}, "url": "https://example.org"})
    path = f"{URL}/{row['id']}"
    change = {
        "revision": 1,
        "title": "New",
        "button": None,
        "audience": {"campuses": ["SKD"]},
    }
    updated = client.patch(path, json=change).json()
    assert (updated["title"], updated["button"], updated["revision"]) == (
        "New",
        None,
        2,
    )
    assert updated["audience"]["campuses"] == ["SKD"]
    lost = client.patch(path, json={"revision": 1, "title": "Other"})
    assert lost.json()["code"] == "revision_changed"
    assert client.get(path).json()["title"] == "New"


def test_listing_pages_and_filters(world):
    client, db, me, other = world
    for _ in range(3):
        draft(client)
    first = client.get(URL, params={"limit": 2, "status": "draft"}).json()
    rest = client.get(URL, params={"limit": 2, "after": first["next"]}).json()
    assert len(first["items"]) == 2 and len(rest["items"]) == 1
    assert rest["next"] is None
    assert not client.get(URL, params={"status": "sent"}).json()["items"]


def test_only_unused_drafts_are_deleted(world):
    client, db, me, other = world
    assert client.delete(f"{URL}/{uuid4()}").json()["code"] == "broadcast_not_found"
    row = draft(client)
    assert client.delete(f"{URL}/{row['id']}").status_code == 204
    assert not db.broadcasts.count_documents({})


def test_test_message_goes_to_the_sender_only(world, monkeypatch):
    client, db, me, other = world
    monkeypatch.setattr(app.state, "redis", MemoryRedis(), raising=False)
    row = draft(client)
    assert client.post(f"{URL}/{row['id']}/test").status_code == 202
    queued = db.broadcast_tests.find_one()
    assert queued["user_id"] == me and queued["status"] == "pending"


def test_send_and_default_need_a_recent_sign_in(world):
    client, db, me, other = world
    row = draft(client)
    stale(db)
    path = f"{URL}/{row['id']}"
    assert client.post(path + "/send", json={"revision": 1}).status_code == 428
    assert client.patch(path + "/default", json={"is_default": True}).status_code == 428
    assert db.broadcasts.find_one()["status"] == "draft"
    assert not db.broadcasts.find_one()["is_default"]


def test_states_that_refuse_a_change(world):
    client, db, me, other = world
    recent(db, me)
    row = draft(client)
    path = f"{URL}/{row['id']}"
    assert client.post(path + "/cancel").json()["code"] == "not_sending"
    assert client.post(path + "/send", json={"revision": 1}).is_success
    assert client.post(path + "/archive").json()["code"] == "sending"
    assert client.post(path + "/cancel").is_success
    assert client.post(path + "/archive").json()["status"] == "archived"
    again = client.patch(path + "/default", json={"is_default": True})
    assert again.json()["code"] == "archived"


def test_defaults_are_limited_and_ordered(world):
    client, db, me, other = world
    rows = [draft(client) for _ in range(21)]
    results = [
        client.patch(f"{URL}/{r['id']}/default", json={"is_default": True})
        for r in rows
    ]
    accepted = [r.json() for r in results if r.is_success]
    refused = [r.json()["code"] for r in results if not r.is_success]
    assert len(accepted) == 20 and refused == ["too_many_defaults"]
    assert [r["position"] for r in accepted] == list(range(len(accepted)))
    first = f"{URL}/{rows[0]['id']}/default"
    moved = client.patch(first, json={"is_default": True, "position": 50}).json()
    assert moved["position"] == 50
    off = client.patch(first, json={"is_default": False}).json()
    assert off["is_default"] is False and off["default_since"] is None
