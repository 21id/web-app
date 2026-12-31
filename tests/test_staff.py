"""Accounts without a School 21 login. Synthetic data only."""

from datetime import timedelta
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from bson import ObjectId
from fastapi import HTTPException

from web21 import onboarding
from web21.cards import configure
from web21.sessions import now

from .test_api import client as client
from .test_management import portal as portal

BASE = "/api/admin/staff"
WHY = {"reason": "new colleague"}
NEW = {"account_type": "sup", "handle": "sup_desk", "name": "Sam", **WHY}


@pytest.fixture
def mailbox(monkeypatch):
    """Every attempt to open an SMTP connection."""
    opened = []

    def smtp(*args, **_):
        opened.append(args)
        raise OSError

    monkeypatch.setattr("web21.onboarding.smtplib.SMTP", smtp)
    return opened


@pytest.fixture
def admin(portal):
    c, state, me, other = portal
    state.settings.global_admin_ids = str(me)
    state.settings.smtp_host = "mail.test"
    state.synthetic_demo = False
    state.db.user.create_index("nickname", unique=True)
    recent(state.db, me)
    return c, state, me


def recent(db, uid, minutes=0):
    proof = {"subject": uid, "at": now() - timedelta(minutes=minutes)}
    db.web_devices.update_one({}, {"$set": {"face_reauth": proof}})


def token(answer):
    return parse_qs(urlsplit(answer["invite_url"]).query)["start"][0]


def create(c, **fields):
    response = c.post(BASE, json={**NEW, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def redeem(db, uid, telegram=777):
    """What the bot does once the link is opened."""
    db.user.update_one(
        {"_id": uid},
        {
            "$set": {"is_verified": True, "telegram_id": telegram},
            "$unset": {"invite_otp": "", "invite_expires_at": ""},
        },
    )


def become_staff(state, me):
    """The signed-in account turns into a linked support account."""
    state.settings.global_admin_ids = ""
    state.db.user.update_one(
        {"_id": me},
        {
            "$set": {"nickname": "sup_desk", "account_type": "sup", "campus": None},
            "$unset": {"wave_name": ""},
        },
    )


def writes(uid):
    return [
        ("post", BASE, NEW),
        ("patch", f"{BASE}/{uid}", {**WHY, "name": "Kim"}),
        ("post", f"{BASE}/{uid}/invite", {**WHY, "unlink": True}),
    ]


def test_only_a_global_administrator_may_use_it(admin):
    c, state, me = admin
    uid = create(c, handle="sup_one")["id"]
    before = state.db.user.find_one({"_id": ObjectId(uid)})
    state.settings.global_admin_ids = ""
    # The label alone must not open anything.
    state.db.user.update_one({"_id": me}, {"$set": {"account_type": "adm"}})
    assert c.get(BASE).status_code == 403
    assert c.get("/api/admin/students").status_code == 403
    for method, path, body in writes(uid):
        assert c.request(method, path, json=body).status_code == 403, path
    assert state.db.user.find_one({"_id": ObjectId(uid)}) == before
    assert not state.db.user.find_one({"nickname": "sup_desk"})
    assert c.get("/api/me").json()["global_admin"] is False


def test_changes_need_a_recent_sign_in(admin):
    c, state, me = admin
    uid = create(c, handle="sup_one")["id"]
    recent(state.db, me, minutes=10)
    for method, path, body in writes(uid):
        assert c.request(method, path, json=body).status_code == 428, path
    assert c.get(BASE).is_success
    assert not state.db.user.find_one({"nickname": "sup_desk"})


def test_create_list_and_rename(admin, mailbox):
    c, state, me = admin
    answer = create(c)
    uid = ObjectId(answer["id"])
    assert answer["nickname"] == "sup_desk"
    assert answer["invite_url"].startswith("https://t.me/example?start=")
    stored = state.db.user.find_one({"_id": uid})
    assert stored["invite_otp"] == token(answer)
    assert stored["campus"] is None and stored["created_by"] == me
    assert not stored["is_verified"] and "telegram_id" not in stored
    left = stored["invite_expires_at"] - now()
    assert timedelta(days=6, hours=23) < left <= timedelta(days=7)

    create(c, account_type="adm", handle="adm_office", name="Ada")
    [item] = c.get(BASE, params={"type": "sup"}).json()["items"]
    assert (item["id"], item["verified"], item["telegram_linked"]) == (
        str(uid),
        False,
        False,
    )
    assert [r["nickname"] for r in c.get(BASE + "?q=ada").json()["items"]] == [
        "adm_office"
    ]
    # The two students are not staff.
    assert len(c.get(BASE).json()["items"]) == 2

    renamed = c.patch(f"{BASE}/{uid}", json={**WHY, "name": "Kim", "surname": ""})
    assert renamed.json()["name"] == "Kim"
    assert state.db.user.find_one({"_id": uid})["name"] == "Kim"
    assert not mailbox
    assert not state.db.invitation_requests.count_documents({})


@pytest.mark.parametrize(
    ("fields", "status", "code"),
    [
        ({"handle": "adm_desk"}, 422, "handle_type_mismatch"),
        ({"handle": "desk"}, 422, "handle_invalid"),
        ({"handle": "sup_Desk"}, 422, "handle_invalid"),
        ({"handle": "sup_d"}, 422, "handle_invalid"),
        ({"handle": "sup_taken"}, 409, "handle_taken"),
    ],
)
def test_bad_handles_create_nothing(admin, fields, status, code):
    c, state, me = admin
    create(c, handle="sup_taken")
    count = state.db.user.count_documents({})
    response = c.post(BASE, json={**NEW, **fields})
    assert (response.status_code, response.json()["code"]) == (status, code)
    assert state.db.user.count_documents({}) == count


def test_a_new_link_replaces_the_old_one(admin):
    c, state, me = admin
    first = create(c)
    second = c.post(f"{BASE}/{first['id']}/invite", json=WHY)
    assert second.headers["cache-control"] == "no-store"
    assert token(second.json()) != token(first)
    assert not state.db.user.find_one({"invite_otp": token(first)})
    owner = state.db.user.find_one({"invite_otp": token(second.json())})
    assert owner["nickname"] == "sup_desk"


def test_a_linked_account_gets_a_link_only_by_unlinking(admin):
    c, state, me = admin
    uid = create(c)["id"]
    redeem(state.db, ObjectId(uid))
    response = c.post(f"{BASE}/{uid}/invite", json=WHY)
    assert (response.status_code, response.json()["code"]) == (409, "telegram_linked")
    assert "invite_otp" not in state.db.user.find_one({"_id": ObjectId(uid)})


def test_a_used_account_without_telegram_also_needs_unlinking(admin):
    c, state, me = admin
    uid = ObjectId(create(c)["id"])
    redeem(state.db, uid)
    state.db.user.update_one({"_id": uid}, {"$unset": {"telegram_id": ""}})
    path = f"{BASE}/{uid}/invite"
    assert c.post(path, json=WHY).status_code == 409
    assert c.post(path, json={**WHY, "unlink": True}).status_code == 200


def test_unlinking_ends_every_session(admin):
    c, state, me = admin
    db = state.db
    uid = ObjectId(create(c)["id"])
    redeem(db, uid)
    device = {"_id": "d1", "secret": "d1", "members": {str(uid): 777}}
    db.web_devices.insert_one({**device, "expires": now() + timedelta(days=1)})
    path = f"{BASE}/{uid}/invite"

    def hydra(status, seen):
        def answer(request):
            seen.append((request.method, request.url.path))
            return httpx.Response(status)

        return httpx.Client(
            transport=httpx.MockTransport(answer), base_url="https://hydra"
        )

    state.hydra = hydra(500, [])
    assert c.post(path, json={**WHY, "unlink": True}).status_code == 502
    assert db.user.find_one({"_id": uid})["telegram_id"] == 777
    assert db.web_devices.find_one({"_id": "d1"})

    seen: list = []
    state.hydra = hydra(204, seen)
    answer = c.post(path, json={**WHY, "unlink": True})
    assert answer.status_code == 200, answer.text
    user = db.user.find_one({"_id": uid})
    assert "telegram_id" not in user and user["is_verified"] is False
    assert user["invite_otp"] == token(answer.json())
    assert not db.web_devices.find_one({"_id": "d1"})
    assert ("DELETE", "/admin/oauth2/auth/sessions/login") in seen
    assert ("DELETE", "/admin/oauth2/auth/sessions/consent") in seen


def test_students_and_erased_accounts_are_not_staff(admin):
    c, state, me = admin
    response = c.post(f"{BASE}/{me}/invite", json=WHY)
    assert (response.status_code, response.json()["code"]) == (409, "not_staff")
    # What account deletion leaves behind.
    erased = state.db.user.insert_one(
        {"nickname": "sup_gone", "account_type": "sup", "is_verified": False}
    ).inserted_id
    assert c.get(BASE).json()["items"] == []
    assert c.post(f"{BASE}/{erased}/invite", json=WHY).status_code == 404
    assert c.post(BASE, json={**NEW, "handle": "sup_gone"}).status_code == 409


def test_the_link_is_in_no_history_or_log(admin, caplog):
    c, state, me = admin
    caplog.set_level("DEBUG")
    first = create(c)
    second = c.post(f"{BASE}/{first['id']}/invite", json=WHY).json()
    redeem(state.db, ObjectId(first["id"]))
    third = c.post(f"{BASE}/{first['id']}/invite", json={**WHY, "unlink": True}).json()
    assert state.db.admin_audit.count_documents({"action": "staff.invite"}) == 2
    trail = caplog.text
    for collection in ("admin_audit", "security_events", "student_events"):
        trail += str(list(state.db[collection].find()))
    for answer in (first, second, third):
        assert token(answer) not in trail
    assert "t.me/" not in trail


def test_portal_of_staff_has_no_school_data(admin, monkeypatch):
    c, state, me = admin
    become_staff(state, me)
    state.redis = Mock()
    state.redis.set.return_value = True
    fetch = Mock()
    monkeypatch.setattr("web21.school._fetch", fetch)
    configure(state.db, "TAS", "TSH", "Alpha", 1)

    mine = c.get("/api/me")
    assert mine.status_code == 200, mine.text
    data = mine.json()
    assert data["account_type"] == "sup" and data["nickname"] == "sup_desk"
    for field in ("campus", "wave", "tribe_name", "tribe_logo", "card"):
        assert data[field] is None, field
    assert data["school_name"] is None and data["school_surname"] is None
    assert data["onboarding"] is False

    for path in ("campuses", "waves", "tribes", "me/profile", "me/courses/1"):
        response = c.get("/api/school/" + path)
        assert response.status_code == 403, path
        assert response.json()["code"] == "not_a_student", path
    fetch.assert_not_called()

    assert c.post("/api/card").json()["code"] == "not_a_student"
    assert c.get("/api/issuance/card").json()["code"] == "not_a_student"
    assert c.get("/api/issuance/series").json() == []
    assert not state.db.web_cards.count_documents({})


def test_students_keep_a_null_account_type(admin):
    c, state, me = admin
    data = c.get("/api/me").json()
    assert data["account_type"] is None and data["campus"] == "TAS"


def test_staff_are_in_no_directory_or_facet(admin):
    c, state, me = admin
    state.redis = Mock()
    state.redis.set.return_value = True
    uid = create(c)["id"]
    redeem(state.db, ObjectId(uid))
    found = [row["nickname"] for row in c.get("/api/directory").json()["items"]]
    assert found == ["other", "student"]
    campuses = c.get("/api/directory/facets").json()["campuses"]
    assert sorted((row["value"], row["count"]) for row in campuses) == [
        ("SAM", 1),
        ("TAS", 1),
    ]


def test_no_email_is_ever_sent_to_staff(admin, mailbox):
    c, state, me = admin
    uid = create(c, handle="sup_new")["id"]
    letter = c.post(f"/api/admin/students/{uid}/invitation/resend")
    assert letter.json()["code"] == "not_a_student"
    assert not state.db.invitation_requests.count_documents({})
    sync = c.post(f"/api/admin/students/{uid}/sync", json=WHY)
    assert (sync.status_code, sync.json()["code"]) == (409, "not_a_student")
    assert not state.db.student_sync_jobs.count_documents({})

    become_staff(state, me)
    assert c.get("/api/me/reauth").json()["methods"] == ["telegram"]
    for path in ("/api/me/reauth/email/start", "/api/me/deletion/code"):
        response = c.post(path)
        assert response.status_code == 409, path
        assert response.json()["code"] == "no_school_email", path
    with pytest.raises(HTTPException):
        onboarding.deliver(state.settings, "sup_desk", "Subject", "Text")
    assert not mailbox
    assert not state.db.web_logins.count_documents({})
