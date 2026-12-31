"""Invitation letters, resends and sign-in codes on the student profile. Synthetic data only."""

import json
from datetime import timedelta
from fnmatch import fnmatchcase

import pytest
from bson import ObjectId

from web21.main import app
from web21.sessions import now

from .test_admin_tools import world as world
from .test_api import client as client
from .test_broadcast_limits import recent, stale

SECRET = "PLACEHOLDER-CODE"
ROUTES = (
    ("get", "invitation"),
    ("get", "invitation/letters/mail-1"),
    ("post", "invitation/resend"),
    ("post", "otp-codes/view"),
)


class Codes:
    """The calls the endpoints make, with glob matching like Redis for these keys."""

    def __init__(self):
        self.values = {}

    def set(self, key, value, *, nx=False, ex):
        if nx and key in self.values:
            return False
        self.values[key] = (value, ex * 1000)
        return True

    def scan_iter(self, match, count):
        return [key for key in self.values if fnmatchcase(key, match)]

    def get(self, key):
        return self.values[key][0]

    def pttl(self, key):
        return self.values[key][1]


@pytest.fixture
def invited(world, monkeypatch):
    client, db, me, other = world
    redis = Codes()
    monkeypatch.setattr(app.state, "redis", redis, raising=False)
    monkeypatch.setattr(app.state, "synthetic_demo", False, raising=False)
    uid = ObjectId()
    db.user.insert_one(
        {
            "_id": uid,
            "nickname": "newbie",
            "is_verified": False,
            "invite_otp": "placeholder-token",
            "invite_expires_at": now() + timedelta(days=1),
        }
    )
    db.mail_messages.insert_one(
        {
            "_id": "mail-1",
            "nickname": "newbie",
            "kind": "invitation",
            "subject": "Invitation",
            "html": "<p>Join</p>",
            "inviter": "other",
            "status": "sent",
            "created_at": now() - timedelta(days=1),
            "sent_at": now() - timedelta(days=1),
        }
    )
    recent(db, me)
    return client, db, me, other, uid, redis


def url(uid, rest):
    return f"/api/admin/students/{uid}/{rest}"


@pytest.mark.parametrize("method,path", ROUTES)
def test_only_a_freshly_signed_in_administrator(invited, method, path):
    client, db, me, other, uid, redis = invited
    stale(db)
    refused = client.request(method, url(uid, path))
    assert refused.status_code == 428
    assert refused.json()["code"] == "recent_sign_in_required"
    recent(db, me)
    app.state.settings.global_admin_ids = ""
    assert client.request(method, url(uid, path)).status_code == 403
    assert not db.invitation_requests.count_documents({})


def test_invitation_history_and_letter(invited):
    client, db, me, other, uid, redis = invited
    response = client.get(url(uid, "invitation"))
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert (body["status"], body["inviter"]) == ("active", "other")
    assert [(m["id"], m["status"], m["has_letter"]) for m in body["messages"]] == [
        ("mail-1", "sent", True)
    ]
    assert "html" not in body["messages"][0]
    letter = client.get(url(uid, "invitation/letters/mail-1"))
    assert letter.json() == {"subject": "Invitation", "html": "<p>Join</p>"}
    # A letter is only shown on its own student's page.
    assert client.get(url(other, "invitation/letters/mail-1")).status_code == 404
    db.user.update_one(
        {"_id": uid}, {"$set": {"invite_expires_at": now() - timedelta(minutes=1)}}
    )
    assert client.get(url(uid, "invitation")).json()["status"] == "expired"
    db.user.update_one({"_id": uid}, {"$set": {"is_verified": True}})
    assert client.get(url(uid, "invitation")).json()["status"] == "accepted"
    actions = {r["action"] for r in db.admin_audit.find({"subject": uid})}
    assert {"student.invitation.view", "student.invitation.letter"} <= actions


def test_requests_without_a_letter_are_listed_once(invited):
    client, db, me, other, uid, redis = invited

    def request(key, status, minutes, **extra):
        stamp = now() - timedelta(minutes=minutes)
        db.invitation_requests.insert_one(
            {"_id": key, "user_id": uid, "status": status, "created_at": stamp} | extra
        )

    request("broken", "failed", 1, error_code="not_found")
    request("waiting", "sending", 2)
    request("done", "sent", 3)
    request("written", "failed", 4, error_code="smtp_failed")
    db.mail_messages.update_one({}, {"$set": {"request_id": "written"}})
    listed = client.get(url(uid, "invitation")).json()["messages"]
    assert [(m["id"], m["status"], m["has_letter"]) for m in listed] == [
        ("broken", "failed", False),
        ("waiting", "queued", False),
        ("mail-1", "sent", True),
    ]
    assert listed[0]["error_code"] == "not_found"


def test_resend_queues_once_a_minute_and_never_for_the_registered(invited):
    client, db, me, other, uid, redis = invited
    sent = client.post(url(uid, "invitation/resend"))
    assert sent.status_code == 202, sent.text
    row = db.invitation_requests.find_one()
    assert sent.json() == {"id": row["_id"], "status": "queued"}
    assert (row["user_id"], row["nickname"], row["requested_by"], row["status"]) == (
        uid,
        "newbie",
        me,
        "queued",
    )
    again = client.post(url(uid, "invitation/resend"))
    assert again.status_code == 429
    assert db.invitation_requests.count_documents({}) == 1
    registered = client.post(url(other, "invitation/resend"))
    assert registered.status_code == 409
    assert registered.json()["code"] == "already_registered"
    assert db.admin_audit.count_documents({"action": "student.invitation.resend"}) == 1


def test_codes_are_shown_on_request_and_never_recorded(invited):
    client, db, me, other, uid, redis = invited
    state = json.dumps({"challenge": {"code": SECRET}, "remaining": 3})
    redis.set("verif:email_otp:registration:5:newbie", state, ex=600)
    redis.set(f"verif:migration_otp:{uid}:5", state, ex=600)
    redis.set("verif:email_otp:registration:5:somebody-newbie", state, ex=600)
    redis.set(f"verif:migration_otp:{other}:5", state, ex=600)
    db.auth_attempt.insert_one(
        {
            "_id": "attempt",
            "user_id": str(uid),
            "method": "otp_email",
            "status": "pending",
            "code_hash": "digest",
            "expires_at": now() + timedelta(minutes=5),
        }
    )
    response = client.post(url(uid, "otp-codes/view"))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    items = response.json()["items"]
    assert [(i["purpose"], i.get("code"), i.get("hashed")) for i in items] == [
        ("migration", SECRET, None),
        ("registration", SECRET, None),
        ("sso_sign_in", None, True),
    ]
    assert "digest" not in response.text
    trail = [*db.admin_audit.find(), *db.security_events.find()]
    assert any(r.get("action") == "student.otp.view" for r in trail)
    assert SECRET not in str(trail)


def test_another_administrators_codes_and_letters_stay_closed(invited):
    client, db, me, other, uid, redis = invited
    app.state.settings.global_admin_ids = f"{me},{uid}"
    for method, path in (ROUTES[1], ROUTES[3]):
        response = client.request(method, url(uid, path))
        assert response.json()["code"] == "administrator_account"
