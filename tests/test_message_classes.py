"""Optional and essential broadcasts: who is reached and who may ask. Synthetic data."""

from bson import ObjectId

from web21.sessions import now

from .test_admin_tools import draft
from .test_admin_tools import world as world
from .test_api import client as client
from .test_broadcast_limits import recent

URL = "/api/admin/broadcasts"
REASON = "The campus closes tonight"


def unlinked(db, nickname, **fields):
    db.user.insert_one(
        {
            "_id": ObjectId(),
            "nickname": nickname,
            "is_verified": True,
            "verified_at": now(),
            **fields,
        }
    )


def reach(client, row, **body):
    response = client.post(f"{URL}/{row['id']}/audience-count", json=body)
    assert response.status_code == 200, response.text
    answer = response.json()
    return tuple(answer[k] for k in ("total", "telegram", "email", "portal_only"))


def test_reach_is_split_by_class_and_staff_get_no_email(world):
    client, db, me, other = world
    row = draft(client)
    assert row["delivery_class"] == "optional"
    unlinked(db, "webonly", campus={"short_name": "SKD"})
    unlinked(db, "sup_helper", account_type="sup", campus=None)
    db.user.update_one({"_id": other}, {"$set": {"bot_blocked_at": now()}})
    assert reach(client, row) == (4, 1, 0, 3)
    assert reach(client, row, delivery_class="essential") == (4, 1, 2, 1)
    # A filtered audience leaves staff out.
    audience = {"campuses": ["SKD"]}
    assert reach(client, row, audience=audience, delivery_class="essential") == (
        2,
        0,
        2,
        0,
    )


def test_an_essential_message_needs_a_reason_to_send(world):
    client, db, me, other = world
    recent(db, me)
    row = draft(client, delivery_class="essential")
    path = f"{URL}/{row['id']}/send"
    for body in ({}, {"reason": "short"}, {"reason": " " * 12}):
        refused = client.post(path, json={"revision": 1, **body})
        assert refused.status_code == 422, refused.text
        assert refused.json()["code"] == "essential_reason_required"
    assert db.broadcasts.find_one()["status"] == "draft"
    sent = client.post(path, json={"revision": 1, "reason": REASON})
    assert sent.status_code == 200, sent.text
    assert db.admin_audit.find_one({"action": "broadcast.send"})["reason"] == REASON


def test_a_welcome_message_is_never_essential(world):
    client, db, me, other = world
    recent(db, me)
    essential = draft(client, delivery_class="essential")
    refused = client.patch(
        f"{URL}/{essential['id']}/default", json={"is_default": True}
    )
    assert refused.status_code == 422 and refused.json()["code"] == "essential_default"
    welcome = draft(client)
    path = f"{URL}/{welcome['id']}"
    assert client.patch(f"{path}/default", json={"is_default": True}).status_code == 200
    refused = client.patch(path, json={"revision": 1, "delivery_class": "essential"})
    assert refused.status_code == 422 and refused.json()["code"] == "essential_default"
