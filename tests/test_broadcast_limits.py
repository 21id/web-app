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


def link(**changes):
    return {
        "type": "url",
        "labels": {"en": "Go"},
        "url": "https://example.org",
    } | changes


def test_buttons_keep_their_rows_and_options(world):
    client, db, me, other = world
    rows = [
        [
            link(type="web_app", url="https://app.21id.uz/mini/shop", style="success"),
            link(type="web_app", url="https://shop.21app.uz/"),
        ],
        [link(style="danger", icon_custom_emoji_id="5368324170671202286")],
    ]
    row = draft(client, buttons=rows)
    assert row["buttons"] == rows
    assert db.broadcasts.find_one()["buttons"] == rows


def test_a_single_button_draft_opens_and_moves_to_rows_when_saved(world):
    client, db, me, other = world
    row = draft(client)
    path = f"{URL}/{row['id']}"
    old = {"labels": {"en": "Go"}, "url": "https://example.org"}
    db.broadcasts.update_one({}, {"$set": {"button": old}, "$unset": {"buttons": ""}})
    assert client.get(path).json()["buttons"] == [[{"type": "url", **old}]]
    saved = client.patch(path, json={"revision": 1, "title": "New"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["buttons"] == [[{"type": "url", **old}]]
    kept = db.broadcasts.find_one()
    assert "button" not in kept and kept["buttons"] == [[{"type": "url", **old}]]
    removed = client.patch(path, json={"revision": 2, "buttons": []})
    assert removed.json()["buttons"] == []


def test_bad_content_is_refused_and_nothing_stored(world):
    client, db, me, other = world
    for body in (
        {"texts": {"en": "   "}},
        {"texts": {"en": "x" * 3501}},
        {"buttons": [[link(labels={"en": " "})]]},
        {"buttons": [[link(url="http://example.org")]]},
        {"buttons": [[link(type="web_app")]]},
        {"buttons": [[link(type="web_app", url="https://app.21id.uz.example.org/")]]},
        {"buttons": [[link(type="web_app", url="https://evil21app.uz/")]]},
        {"buttons": [[link(type="web_app", url="https://a.org\\@app.21id.uz/")]]},
        {"buttons": [[link(type="callback")]]},
        {"buttons": [[link(style="blue")]]},
        {"buttons": [[link(icon_custom_emoji_id="abc")]]},
        {"buttons": [[link()]] * 5},
        {"buttons": [[link()] * 3]},
        {"buttons": [[]]},
    ):
        payload = {"title": "t", "texts": {"en": "x"}} | body
        assert client.post(URL, json=payload).status_code == 422, body
    assert not db.broadcasts.count_documents({})


def test_edit_keeps_the_revision_honest(world):
    client, db, me, other = world
    row = draft(client, buttons=[[link()]])
    path = f"{URL}/{row['id']}"
    change = {
        "revision": 1,
        "title": "New",
        "buttons": [],
        "audience": {"campuses": ["SKD"]},
    }
    updated = client.patch(path, json=change).json()
    assert (updated["title"], updated["buttons"], updated["revision"]) == (
        "New",
        [],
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


def test_changing_a_default_draft_needs_a_recent_sign_in(world):
    client, db, me, other = world
    row = draft(client)
    path = f"{URL}/{row['id']}"
    recent(db, me)
    assert client.patch(path + "/default", json={"is_default": True}).status_code == 200
    stale(db)
    change = {"revision": 1, "texts": {"en": "Changed"}}
    refused = client.patch(path, json=change)
    assert refused.status_code == 428
    assert refused.json()["code"] == "recent_sign_in_required"
    assert db.broadcasts.find_one()["texts"] == row["texts"]
    recent(db, me)
    changed = client.patch(path, json=change)
    assert changed.status_code == 200, changed.text
    assert changed.json()["texts"] == {"en": "Changed"}


def test_notices_keep_button_rows_and_styles(world):
    client, db, me, other = world
    rows = [[link(style="success"), link()], [link(style="danger")]]
    row = draft(client, buttons=rows)
    db.broadcasts.update_one(
        {"_id": row["id"]}, {"$set": {"status": "sent", "started_at": now()}}
    )
    notice = client.get("/api/me/notices").json()["items"][0]
    assert [[b["style"] for b in buttons] for buttons in notice["buttons"]] == [
        ["success", None],
        ["danger"],
    ]
