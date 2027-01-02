"""Students listed by CSV before they join, and the invitations sent to them."""

import csv
import email
import email.policy
import io
import re
import smtplib
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from bson import ObjectId
from fastapi import HTTPException
from fastapi.testclient import TestClient

from web21 import (
    account_deletion,
    app_mail,
    mail_budget,
    onboarding,
    roster,
    roster_mail,
    school,
)
from web21.main import app
from web21.sessions import now

from .real_mongo import client as client
from .real_mongo import memory_client as memory_client
from .real_mongo import real
from .test_login import signed
from .test_staff import recent

ROSTER = "/api/admin/roster"
MAIL = "/api/admin/invitations"
HEAD = "nickname,school_email,campus,name,surname,wave\n"
SCHOOL = "student.21-school.ru"


def row(nick, campus="TAS", mail=None, name="", surname="", wave=""):
    return f"{nick},{mail or f'{nick}@{SCHOOL}'},{campus},{name},{surname},{wave}\n"


class Redis:
    def __init__(self):
        self.values, self.clock = {}, 0.0

    def set(self, key, value, nx=False, ex=None, px=None):
        if nx and self.get(key) is not None:
            return None
        life = px / 1000 if px else ex
        self.values[key] = (value, self.clock + life if life else None)
        return True

    def get(self, key):
        value, until = self.values.get(key, (None, None))
        return None if until and until <= self.clock else value

    def eval(self, script, keys, key, window):
        used = int(self.get(key) or 0) + 1
        self.set(key, used, ex=window)
        return used

    def delete(self, key):
        self.values.pop(key, None)


class School:
    """The platform: everybody is an active student of TAS unless a test says otherwise."""

    students: dict = {}
    down = False

    @classmethod
    def fetch(cls, state, path, params=None, **_):
        if cls.down:
            raise HTTPException(502, "School 21 API unavailable")
        login = path.rsplit("/", 1)[1]
        changed = cls.students.get(login, {})
        if changed is None:
            raise HTTPException(404, "School 21 data not found")
        return {
            "login": login,
            "className": "24_03_TAS",
            "parallelName": "Core program",
            "status": "ACTIVE",
            "campus": {"id": "u-tas", "shortName": "TAS"},
            **changed,
        }


def checked():
    """Let the background checker see everybody who is due."""
    while roster.check_one(app.state):
        pass


class Mail:
    def __init__(self, monkeypatch):
        self.sent, self.failures = [], []
        outer = self

        class Wire(smtplib.SMTP):
            def __init__(self, host, port, timeout):
                super().__init__()

            def starttls(self, *, context=None):
                pass

            def login(self, user, password):
                pass

            def send_message(self, message):
                if outer.failures:
                    raise outer.failures.pop(0)
                outer.sent.append(
                    email.message_from_bytes(
                        message.as_bytes(), policy=email.policy.default
                    )
                )

            def __exit__(self, *_):
                self.close()

        monkeypatch.setattr(onboarding.smtplib, "SMTP", Wire)

    def to(self):
        return [str(m["To"]) for m in self.sent]


@pytest.fixture
def world(client, monkeypatch):
    db = app.state.db
    assert client.post("/api/login", json=signed(True)).status_code == 200
    me = db.user.find_one({"nickname": "student"})["_id"]
    settings = app.state.settings
    settings.global_admin_ids = str(me)
    settings.smtp_host, settings.smtp_port = "mail.test", 587
    settings.smtp_login = settings.smtp_password = "x"
    settings.smtp_sender = "no-reply@21id.uz"
    settings.otp_key = "o" * 32
    settings.app_mail_key = "k" * 32
    settings.portal_origin = "https://app.21id.uz"
    settings.invite_mail_per_minute = 30
    settings.invite_mail_per_hour = 1000
    settings.invite_mail_per_day = 5000
    settings.invite_smtp_host = ""
    settings.campus_networks = ""
    settings.geoip_database_path = ""
    settings.trusted_proxies = ""
    settings.campus_ip_multiplier = 10
    app.state.redis = Redis()
    School.students, School.down = {}, False
    monkeypatch.setattr(school, "fetch", School.fetch)
    monkeypatch.setattr(app.state, "otp_secret", b"x" * 32, raising=False)
    monkeypatch.setattr(app.state, "synthetic_demo", False, raising=False)
    recent(db, me)
    return client, db, me, Mail(monkeypatch)


def upload(text, encoding="utf-8"):
    return {"file": ("students.csv", text.encode(encoding), "text/csv")}


def check(c, text, no_code=False, encoding="utf-8"):
    response = c.post(
        ROSTER + "/check",
        files=upload(text, encoding),
        data={"no_code": str(no_code).lower()},
    )
    assert response.status_code == 200, response.text
    return response.json()


def load(c, text, no_code=False, request_id=None, check=True, **form):
    response = c.post(
        ROSTER + ("/import-no-code" if no_code else "/import"),
        files=upload(text),
        data={"request_id": request_id or str(uuid4()), **form},
    )
    assert response.status_code == 200, response.text
    if check:
        checked()
    return response.json()


def statuses(answer):
    return {r["nickname"]: (r["status"], r.get("reason")) for r in answer["rows"]}


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (b"", "empty_file"),
        (HEAD.encode(), "empty_file"),
        (b"nickname,campus\nneo,TAS\n", "missing_columns"),
        (b"\x89PNG\r\n\x1a\n\0\0", "not_text"),
        (b'nickname,school_email,campus\n"' + b"a" * 200_000, "not_text"),
        (HEAD.encode() + row("neo").encode() * 5001, "too_many_rows"),
        (b"a" * (2 * 1024 * 1024 + 1), "file_too_large"),
    ],
)
def test_bad_files(world, raw, code):
    c, db, *_ = world
    for path in ("/check", "/import"):
        response = c.post(
            ROSTER + path,
            files={"file": ("a.csv", raw, "text/csv")},
            data={"request_id": str(uuid4())},
        )
        assert response.status_code == 422, response.text
        assert response.json()["code"] == code
    assert db.web_roster.count_documents({}) == 0


@pytest.mark.parametrize(
    ("delimiter", "encoding"),
    [(";", "cp1251"), ("\t", "utf-8-sig"), (",", "utf-8")],
)
def test_delimiters_and_encodings(world, delimiter, encoding):
    text = delimiter.join(["Nickname", "Email", "Campus", "Name"]) + "\r\n"
    text += delimiter.join(["NEO", f"Neo@{SCHOOL}", "tas", "Нео"]) + "\r\n"
    [item] = check(world[0], text, encoding=encoding)["rows"]
    assert item["status"] == "new"
    assert (item["nickname"], item["campus"], item["name"]) == ("neo", "TAS", "Нео")


def test_check_names_what_is_wrong_and_writes_nothing(world):
    c, db, *_ = world
    text = HEAD + (
        row("neo")
        + row("neo")
        + row("student")
        + row("trinity", mail=f"student@{SCHOOL}")
        + row("cypher", mail=f"other@{SCHOOL}")
        + row("mouse", mail="mouse@gmail.com")
        + row("tank", campus="Mars")
        + row("dozer", campus="")
        + row("bad_nick")
    )
    answer = check(c, text)
    found = [(r["nickname"], r["status"], r.get("reason")) for r in answer["rows"]]
    assert found == [
        ("neo", "new", None),
        ("neo", "wrong", "duplicate_in_file"),
        ("student", "exists", None),
        ("trinity", "wrong", "conflict"),
        ("cypher", "wrong", "email_mismatch"),
        ("mouse", "wrong", "bad_email_domain"),
        ("tank", "wrong", "unknown_campus"),
        ("dozer", "wrong", "missing_campus"),
        ("bad_nick", "wrong", "bad_nickname"),
    ]
    assert answer["counts"] == {
        "new": 1,
        "exists": 1,
        "differs": 0,
        "enable": 0,
        "wrong": 7,
    }
    assert db.web_roster.count_documents({}) == 0
    assert db.web_roster_imports.count_documents({}) == 0


def test_import_retry_and_existing_students(world):
    c, db, me, _ = world
    before = db.user.find_one({"nickname": "student"})
    text = HEAD + row("student", name="Other") + row("neo", name="=HYPERLINK(1)")
    key = str(uuid4())
    first = load(c, text, request_id=key)
    assert statuses(first) == {"student": ("exists", None), "neo": ("new", None)}
    assert load(c, text, request_id=key) == first
    assert db.user.find_one({"nickname": "student"}) == before
    assert db.user.count_documents({}) == 1
    assert statuses(load(c, text))["neo"] == ("exists", None)
    assert db.web_roster.count_documents({}) == 1
    assert db.security_events.count_documents({"action": "admin.students.import"}) == 2
    result = c.post(f"{ROSTER}/imports/{key}/csv")
    lines = list(csv.DictReader(io.StringIO(result.text.lstrip("\ufeff"))))
    assert lines[1]["name"] == "'=HYPERLINK(1)"


def test_a_repeat_after_a_broken_import_reports_the_same(world, monkeypatch):
    c, db, *_ = world
    text, key = HEAD + row("neo"), str(uuid4())

    def broken(*_, **__):
        raise RuntimeError("stopped before the result was stored")

    with monkeypatch.context() as patch:
        patch.setattr(roster, "result", broken)
        patch.setattr(roster, "audit", broken)
        with pytest.raises(RuntimeError):
            c.post(ROSTER + "/import", files=upload(text), data={"request_id": key})
    db.web_roster_imports.update_one({"_id": key}, {"$set": {"state": "running"}})
    assert statuses(load(c, text, request_id=key))["neo"] == ("new", None)


@real
def test_two_administrators_at_once(world):
    c, db, *_ = world
    text = HEAD + "".join(
        row("".join("abcdefghij"[int(d)] for d in f"{i:04}")) for i in range(1200)
    )

    def run(_):
        other = TestClient(app, base_url="https://test", headers={"X-21ID": "1"})
        other.cookies.update(c.cookies)
        return load(other, text, verified=True)

    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(run, range(2)))
    assert sum(a["counts"]["new"] for a in answers) == 1200
    assert db.web_roster.count_documents({}) == 1200


def test_links_instead_of_codes_need_the_right_and_a_confirmation(world):
    c, db, me, _ = world

    def ask():
        return c.post(
            ROSTER + "/import-no-code",
            files=upload(HEAD + row("neo")),
            data={"request_id": str(uuid4())},
        )

    recent(db, me, minutes=6)
    assert ask().status_code == 428
    assert ask().json()["action"] == "special_access"
    recent(db, me)
    app.state.settings.global_admin_ids = ""
    assert ask().status_code == 403
    assert db.web_roster.count_documents({}) == 0


def listed(c):
    return {r["nickname"]: r for r in c.get(ROSTER).json()["items"]}


def test_the_platform_is_asked_about_everybody(world):
    c, db, _, mail = world
    School.students.update(
        {
            "ghost": None,
            "banned": {"status": "BLOCKED"},
            "gone": {"status": "EXPELLED"},
            "moved": {"campus": {"id": "u-skd", "shortName": "SKD"}},
        }
    )
    names = ["neo", "ghost", "banned", "gone", "moved"]
    load(c, HEAD + "".join(row(n) for n in names), check=False)
    assert {r["check"] for r in listed(c).values()} == {"waiting"}
    checked()
    assert {n: r["check"] for n, r in listed(c).items()} == {
        "neo": "confirmed",
        "ghost": "not_found",
        "banned": "blocked",
        "gone": "blocked",
        "moved": "campus_differs",
    }
    # Only the confirmed are invited.
    send(c, ALL)
    drain()
    assert mail.to() == [f"neo@{SCHOOL}"]


def test_an_outage_is_waiting_never_confirmed(world):
    c, db, *_ = world
    School.down = True
    load(c, HEAD + row("neo"), no_code=True)
    assert listed(c)["neo"]["check"] == "waiting"
    assert send(c, ALL).json()["code"] == "nobody_to_invite"
    School.down = False
    db.web_roster.update_many({}, {"$set": {"next_check_at": now()}})
    checked()
    assert listed(c)["neo"]["check"] == "confirmed"


def invited(c, mail, nick="neo", no_code=True):
    """List, confirm and mail one person; the secret of the link in the mail."""
    load(c, HEAD + row(nick, name="Csv", wave="99_99_TAS"), no_code=no_code)
    assert send(c, ALL).status_code == 200
    drain()
    body = mail.sent[-1].get_body(("plain",)).get_content()
    found = re.search(r"/join#k=([A-Za-z0-9_-]{43})", body)
    return found and found[1]


def visitor():
    app.state.redis.clock += 120
    return TestClient(app, base_url="https://test", headers={"X-21ID": "1"})


def join(token, browser=None, path="/api/join"):
    app.state.redis.clock += 120
    browser = browser or visitor()
    return browser, browser.post(path, json={"token": token})


def test_the_personal_link_creates_the_account_once(world):
    c, db, me, mail = world
    token = invited(c, mail)
    assert token and token not in str(list(db.web_roster.find()))
    assert token not in str(list(db.web_invites.find()))
    # A scanner opens links: looking changes nothing.
    scanner = visitor()
    assert scanner.get("/join").status_code in (200, 404)
    for _ in range(2):
        _, seen = join(token, path="/api/join/info")
        assert seen.json() == {"nickname": "neo"}
    assert db.user.find_one({"nickname": "neo"}) is None
    # Without the header of our own page nothing is done.
    assert (
        TestClient(app, base_url="https://test")
        .post("/api/join", json={"token": token})
        .status_code
        == 403
    )
    browser, answer = join(token)
    assert answer.status_code == 200, answer.text
    assert browser.get("/api/me").json()["nickname"] == "neo"
    user = db.user.find_one({"nickname": "neo"})
    # Name and wave are the platform's, never the file's.
    assert user["wave_name"] == "24_03_TAS" and "name" not in user
    assert user["is_verified"] and user["campus"]["uuid"] == "u-tas"
    assert "name" not in db.web_roster.find_one()
    # Not a fresh confirmation.
    assert browser.post("/api/me/export").status_code == 428
    assert join(token)[1].status_code == 410
    assert token not in str(list(db.security_events.find()))
    assert token not in c.get(ROSTER).text


@pytest.mark.parametrize(
    "end", ["removed", "corrected", "cancel", "code", "newer", "old"]
)
def test_a_link_dies(world, end):
    c, db, me, mail = world
    token = invited(c, mail)
    batch = db.web_invite_batches.find_one()["_id"]
    why = {"nicknames": ["neo"], "reason": "wrong person"}
    if end == "removed":
        assert c.post(ROSTER + "/remove", json=why).status_code == 200
    elif end == "corrected":
        load(c, HEAD + row("neo", name="Other"), replace="true", reason="typo in it")
    elif end == "cancel":
        db.web_invite_batches.update_one({}, {"$set": {"state": "active"}})
        db.web_invites.insert_one(
            {"_id": "x:1", "nickname": "x", "batch": batch, "status": "queued"}
        )
        assert c.post(f"{MAIL}/{batch}/cancel").status_code == 200
    elif end == "code":
        assert c.post(ROSTER + "/require-code", json=why).status_code == 200
    elif end == "newer":
        db.web_roster.update_one({}, {"$set": {"mailed_at": now() - timedelta(4)}})
        assert send(c, ALL).status_code == 200
        drain()
    else:
        db.web_roster.update_one({}, {"$set": {"link.expires_at": now()}})
    assert join(token)[1].status_code == 410
    assert db.user.find_one({"nickname": "neo"}) is None


def test_a_link_never_reaches_an_existing_account(world):
    c, db, _, mail = world
    token = invited(c, mail)
    db.user.insert_one({"nickname": "neo", "is_verified": False})
    before = db.user.find_one({"nickname": "neo"})
    browser, answer = join(token)
    assert answer.status_code == 410
    assert browser.get("/api/me").status_code == 401
    assert db.user.find_one({"nickname": "neo"}) == before


def test_joining_asks_the_platform_again_after_a_day(world):
    c, db, _, mail = world
    token = invited(c, mail)
    old = {"$set": {"checked_at": now() - timedelta(days=2)}}
    db.web_roster.update_one({}, old)
    School.down = True
    assert join(token)[1].status_code == 503
    School.down, School.students["neo"] = False, {"status": "BLOCKED"}
    assert join(token)[1].status_code == 410
    assert db.user.find_one({"nickname": "neo"}) is None


def test_without_the_switch_the_mail_has_no_secret_and_the_code_is_asked(world):
    c, db, _, mail = world
    assert invited(c, mail, no_code=False) is None
    assert "/join#nickname=neo" in mail.sent[-1].get_body(("plain",)).get_content()
    assert "link" not in db.web_roster.find_one()


def test_the_link_of_the_test_mail_and_preview_is_dead(world):
    c, db, _, mail = world
    invited(c, mail)
    assert c.post(MAIL + "/test", json={"no_code": True}).status_code == 204
    text = mail.sent[-1].get_body(("plain",)).get_content()
    assert "/join#k=sample" in text


def test_typed_nickname_and_telegram_still_need_the_code(world):
    c, db, _, mail = world
    invited(c, mail)
    # A Telegram account that no account is linked to.
    db.user.update_one({"nickname": "student"}, {"$set": {"telegram_id": 5}})
    assert visitor().post("/api/login", json=signed(True)).status_code != 200
    browser, answer = sign_in(mail, "neo", code="000000")
    assert answer.status_code == 400
    _, answer = sign_in(mail, "neo")
    # The usual way: the bot's check of the platform.
    assert answer.json() == {"status": "pending"}
    assert db.user.find_one({"nickname": "neo"}) is None


def test_a_corrected_file_shows_the_difference_and_may_replace_it(world):
    c, db, me, _ = world
    load(c, HEAD + row("neo", name="Wrong"), no_code=True)
    [item] = check(c, HEAD + row("neo", name="Right"), no_code=True)["rows"]
    assert (item["status"], item["stored"]["name"]) == ("differs", "Wrong")
    load(c, HEAD + row("neo", name="Right"))
    assert db.web_roster.find_one()["name"] == "Wrong"
    again = {"files": upload(HEAD + row("neo", name="Right"))}
    refused = c.post(
        ROSTER + "/import",
        data={"request_id": str(uuid4()), "replace": "true"},
        **again,
    )
    assert refused.json()["code"] == "reason_required"
    load(c, HEAD + row("neo", name="Right"), replace="true", reason="typo in it")
    entry = db.web_roster.find_one()
    # Vouched for other data: the code is asked again.
    assert (entry["name"], entry["no_code"]) == ("Right", False)
    load(c, HEAD + row("neo", name="Right"), no_code=True)
    assert db.web_roster.find_one()["no_code_by"] == me


def test_remove_and_correct_need_a_reason_and_are_audited(world):
    c, db, *_ = world
    load(c, HEAD + row("neo") + row("trinity"))
    body = {"nicknames": ["neo"], "reason": ""}
    assert c.post(ROSTER + "/remove", json=body).status_code == 422
    body["reason"] = "not a student of ours"
    assert c.post(ROSTER + "/remove", json=body).json() == {"changed": 1}
    change = {"campus": "TAS", "name": "T", "surname": "", "wave": "", "reason": "fix"}
    assert c.patch(ROSTER + "/trinity", json=change).status_code == 422
    change["reason"] = "the name was wrong"
    assert c.patch(ROSTER + "/trinity", json=change).status_code == 200
    assert list(listed(c)) == ["trinity"]
    actions = {e["action"] for e in db.security_events.find()}
    assert {"admin.students.remove", "admin.students.correct"} <= actions


def test_old_entries_and_batches_expire(world):
    c, db, _, mail = world
    invited(c, mail)
    load(c, HEAD + row("old"), no_code=False)
    db.web_roster.update_one(
        {"_id": "old"}, {"$set": {"added_at": now() - timedelta(days=181)}}
    )
    roster_mail.cleanup(db)
    assert [r["_id"] for r in db.web_roster.find()] == ["neo"]
    assert db.web_invites.count_documents({}) == 1
    db.web_invite_batches.update_one(
        {}, {"$set": {"ended_at": now() - timedelta(days=31)}}
    )
    roster_mail.cleanup(db)
    assert db.web_invites.count_documents({}) == 0
    assert db.web_invite_batches.count_documents({}) == 0
    assert db.web_roster.find_one()["mails"] == 1


def test_hour_and_day_caps_count_app_mails_too(world):
    c, _, _, mail = world
    app.state.settings.invite_mail_per_hour = 2
    load(c, HEAD + row("neo") + row("trinity") + row("morph"))
    send(c, ALL)
    mail_budget.spend(app.state)  # an app's invitation
    drain()
    assert len(mail.sent) == 1
    app.state.redis.clock += 3600
    app.state.settings.invite_mail_per_day = 3
    drain()
    assert len(mail.sent) == 2
    # Sign-in codes are never capped.
    assert sign_in(mail, "smith")[1].is_success


@pytest.mark.parametrize(
    "error",
    [
        smtplib.SMTPDataError(554, b"blocked"),
        smtplib.SMTPDataError(451, b"try later"),
        smtplib.SMTPSenderRefused(550, b"daily limit", "x"),
        smtplib.SMTPRecipientsRefused({"x": (451, b"ratelimit")}),
        smtplib.SMTPRecipientsRefused({"x": (550, b"5.7.1 sending limit")}),
    ],
)
def test_the_server_refusing_us_stops_the_whole_queue(world, error):
    c, db, _, mail = world
    load(c, HEAD + row("neo") + row("trinity"))
    send(c, ALL)
    mail.failures = [error]
    drain()
    assert mail.sent == []
    assert db.web_invites.count_documents({"status": "queued"}) == 2
    held = c.get(MAIL).json()["held"]
    assert held["reason"] == type(error).__name__
    first = held["seconds"]
    app.state.redis.clock += first + 1
    mail.failures = [error]
    drain()
    assert c.get(MAIL).json()["held"]["seconds"] > first
    app.state.redis.clock += 10**5
    drain()
    assert len(mail.sent) == 2


def test_a_lost_answer_after_data_is_probably_sent(world, monkeypatch):
    c, db, _, mail = world
    load(c, HEAD + row("neo"))
    key = send(c, ALL).json()["id"]
    tries = []

    def lost(smtp, message):
        tries.append(1)
        smtp.data(b"x")

    def gone(smtp, data):
        raise smtplib.SMTPServerDisconnected("timed out")

    wire = onboarding.smtplib.SMTP
    monkeypatch.setattr(wire, "send_message", lost)
    monkeypatch.setattr(wire, "data", gone)
    drain()
    assert len(tries) == 1
    assert c.get(f"{MAIL}/{key}").json()["items"][0]["status"] == "probably_sent"


def test_a_separate_sender_for_invitations(world):
    c, _, _, mail = world
    settings = app.state.settings
    settings.invite_smtp_host, settings.invite_smtp_port = "bulk.test", 587
    settings.invite_smtp_login = settings.invite_smtp_password = "y"
    settings.invite_smtp_sender = "invite@21id.uz"
    invited(c, mail, no_code=False)
    assert str(mail.sent[-1]["From"]) == "invite@21id.uz"


def test_a_skipped_person_can_be_previewed_and_invited_again(world):
    c, db, _, mail = world
    load(c, HEAD + row("neo"))
    send(c, ALL)
    db.user.insert_one({"nickname": "neo", "is_verified": True})
    drain()
    db.user.delete_one({"nickname": "neo"})
    preview = c.post(MAIL + "/preview", json={"selection": ALL})
    assert preview.json()["recipients"] == 1


def test_a_cancelled_batch_takes_nobody(world):
    c, db, _, mail = world
    load(c, HEAD + row("neo"))
    key = send(c, ALL).json()["id"]
    c.post(f"{MAIL}/{key}/cancel")
    assert send(c, ALL, request_id=key).json()["code"] == "batch_changed"
    assert db.web_invites.count_documents({"status": "queued"}) == 0


def test_a_repeated_broken_upgrade_reports_the_same(world):
    c, db, *_ = world
    text, key = HEAD + row("neo"), str(uuid4())
    load(c, text)
    assert statuses(load(c, text, no_code=True, request_id=key))["neo"][0] == "enable"
    db.web_roster_imports.update_one({"_id": key}, {"$set": {"state": "running"}})
    assert statuses(load(c, text, no_code=True, request_id=key))["neo"][0] == "enable"


def test_the_export_has_the_roster_and_invitations(world):
    from web21 import data_export

    c, db, _, mail = world
    invited(c, mail)
    user = {"_id": 1, "nickname": "neo"}
    found = data_export.listing(db, user)
    assert found["student_list"]["campus"] == "TAS"
    assert found["invitations"][0]["status"] == "sent"
    assert "link" not in str(found)


def sign_in(mail, nickname, code=None):
    """The portal's email sign-in with the code from the mail; returns the last answer."""
    browser = visitor()
    start = browser.post("/api/email/start", json={"nickname": nickname})
    assert start.status_code == 200, start.text
    assert str(mail.sent[-1]["To"]) == f"{nickname}@{SCHOOL}"
    sent = re.search(r"\b\d{6}\b", mail.sent[-1].get_body(("plain",)).get_content())[0]
    return browser, browser.post(
        "/api/email/verify", json={"id": start.json()["id"], "code": code or sent}
    )


def send(c, selection, note="", request_id=None):
    return c.post(
        MAIL,
        json={
            "selection": selection,
            "note": note,
            "request_id": request_id or str(uuid4()),
        },
    )


ALL = {"scope": "all"}


def drain(times=20):
    for _ in range(times):
        app.state.redis.clock += 60
        if not roster_mail.run_one(app.state):
            break


def test_invitations_are_previewed_confirmed_and_sent_once(world):
    c, db, me, mail = world
    load(c, HEAD + row("neo") + row("trinity") + row("morph") + row("student"))
    stop = app_mail.address_key(app.state.settings, f"morph@{SCHOOL}")
    db.app_mail_blocks.insert_one({"_id": stop})
    selection = {
        "scope": "emails",
        "emails": f"neo@{SCHOOL}; trinity@{SCHOOL}\nmorph@{SCHOOL}, "
        f"student@{SCHOOL} x@gmail.com stranger@{SCHOOL}",
    }
    preview = c.post(MAIL + "/preview", json={"selection": selection}).json()
    assert preview["recipients"] == 2
    assert {k: v for k, v in preview["skipped"].items() if v} == {
        "joined": 1,
        "stopped": 1,
        "invalid": 1,
        "not_confirmed": 1,
    }
    for bad in ("see http://x.uz", "www.evil", "go to evil.com", "a@b"):
        assert send(c, selection, bad).json()["code"] == "bad_note"
    recent(db, me, minutes=6)
    refused = send(c, selection)
    assert (refused.status_code, refused.json()["action"]) == (
        428,
        "broadcast",
    )
    recent(db, me)
    key = str(uuid4())
    assert send(c, selection, "Жду вас.", key).json() == {"id": key}
    assert send(c, selection, "Жду вас.", key).json() == {"id": key}
    assert send(c, selection).json()["code"] == "nobody_to_invite"
    drain()
    assert sorted(mail.to()) == [f"neo@{SCHOOL}", f"trinity@{SCHOOL}"]
    text = mail.sent[0].get_body(("plain",)).get_content()
    assert "https://app.21id.uz/join#nickname=" in text
    assert "/api/mail/stop/" in text and "Жду вас." in text
    for greeting in ("Здравствуйте", "Assalomu alaykum", "Hello"):
        assert greeting in text
    drain()
    assert len(mail.sent) == 2
    totals = c.get(MAIL).json()
    assert (totals["invited"], totals["joined"]) == (2, 0)
    assert (totals["items"][0]["sent"], totals["items"][0]["state"]) == (2, "done")


def test_the_pace_is_even_and_codes_go_first(world):
    c, _, _, mail = world
    load(c, HEAD + row("neo") + row("trinity") + row("morph"))
    send(c, ALL)
    redis = app.state.redis
    assert roster_mail.run_one(app.state)
    # Two seconds for 30 a minute, whatever replica asks.
    redis.clock += 1.9
    assert not roster_mail.run_one(app.state)
    redis.clock += 0.2
    assert roster_mail.run_one(app.state)
    redis.clock += 60
    redis.set(onboarding.CODE_SENT_KEY, "1", ex=5)
    assert not roster_mail.run_one(app.state)
    redis.clock += 6
    assert roster_mail.run_one(app.state)
    assert len(mail.sent) == 3


def test_one_reminder_not_before_three_days_and_none_to_the_joined(world):
    c, db, _, mail = world
    load(c, HEAD + row("neo") + row("trinity"))
    send(c, ALL)
    drain()
    preview = c.post(MAIL + "/preview", json={"selection": ALL}).json()
    assert (preview["recipients"], preview["skipped"]["too_soon"]) == (0, 2)
    db.web_roster.update_many({}, {"$set": {"mailed_at": now() - timedelta(days=4)}})
    db.user.insert_one({"nickname": "trinity", "is_verified": True})
    assert send(c, ALL).status_code == 200
    drain()
    assert mail.to()[2:] == [f"neo@{SCHOOL}"]
    assert mail.sent[2]["Subject"] == roster_mail.REMINDER
    db.web_roster.update_many({}, {"$set": {"mailed_at": now() - timedelta(days=9)}})
    assert send(c, ALL).json()["code"] == "nobody_to_invite"
    items = c.get(MAIL).json()
    assert (items["invited"], items["joined"]) == (2, 1)


def test_joined_and_stopped_after_filing_are_not_mailed(world):
    c, db, _, mail = world
    load(c, HEAD + row("neo") + row("trinity"))
    send(c, ALL)
    db.user.insert_one({"nickname": "neo", "is_verified": True})
    db.app_mail_blocks.insert_one(
        {"_id": app_mail.address_key(app.state.settings, f"trinity@{SCHOOL}")}
    )
    drain()
    assert mail.sent == []


def test_failures_and_a_restart_never_send_twice(world):
    c, db, _, mail = world
    load(c, HEAD + row("neo") + row("trinity"))
    send(c, ALL)
    mail.failures = [smtplib.SMTPRecipientsRefused({"x": (550, b"unknown user")})]
    app.state.redis.clock += 60
    assert roster_mail.run_one(app.state)
    # The process died while sending.
    roster_mail.claim(db, roster_mail.due(db))
    db.web_invites.update_many(
        {"status": "sending"}, {"$set": {"claimed_at": now() - timedelta(hours=1)}}
    )
    roster_mail.cleanup(db)
    drain()
    assert mail.sent == []
    assert db.web_invites.count_documents({"status": "failed", "refused": True}) == 1
    assert db.web_invites.count_documents({"status": "sent", "unsure": True}) == 1
    assert send(c, ALL).json()["code"] == "nobody_to_invite"


def test_pause_resume_and_cancel(world):
    c, db, _, mail = world
    load(c, HEAD + row("neo") + row("trinity"))
    key = send(c, ALL).json()["id"]
    assert c.post(f"{MAIL}/{key}/pause").json()["state"] == "paused"
    drain()
    assert mail.sent == []
    assert c.post(f"{MAIL}/{key}/resume").json()["state"] == "active"
    assert roster_mail.run_one(app.state)
    assert c.post(f"{MAIL}/{key}/cancel").json()["cancelled"] == 1
    assert c.post(f"{MAIL}/{key}/resume").status_code == 409
    drain()
    assert len(mail.sent) == 1
    people = c.get(f"{MAIL}/{key}").json()["items"]
    assert sorted(p["status"] for p in people) == ["cancelled", "sent"]
    # A cancelled person was never mailed, so can be invited again.
    assert send(c, ALL).status_code == 200


def test_a_test_goes_to_the_administrator(world):
    c, _, _, mail = world
    assert c.post(MAIL + "/test", json={"note": "Hi."}).status_code == 204
    assert mail.to() == [f"student@{SCHOOL}"]


@real
def test_two_administrators_invite_at_once(world):
    c, db, *_ = world
    load(
        c,
        HEAD
        + "".join(
            row(f"p{'abcdefghij'[i % 10]}{chr(97 + i // 10)}") for i in range(100)
        ),
    )

    def run(_):
        other = TestClient(app, base_url="https://test", headers={"X-21ID": "1"})
        other.cookies.update(c.cookies)
        return send(other, ALL).status_code

    with ThreadPoolExecutor(2) as pool:
        assert 200 in list(pool.map(run, range(2)))
    assert db.web_invites.count_documents({}) == 100


@real
def test_workers_of_two_replicas_send_each_mail_once(world):
    c, db, _, mail = world
    load(c, HEAD + row("neo") + row("trinity") + row("morph"))
    send(c, ALL)
    app.state.redis.get = lambda key: None
    app.state.redis.set = lambda *a, **k: True

    def work(_):
        while roster_mail.run_one(app.state):
            time.sleep(0)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(work, range(2)))
    assert sorted(mail.to()) == sorted({*mail.to()}) and len(mail.sent) == 3


def test_deleting_an_account_leaves_no_name_or_reason_in_the_audit(world):
    c, db, *_ = world
    load(c, HEAD + row("neo") + row("trinity"))
    for path in ("recheck", "remove"):
        body = {"nicknames": ["neo"], "reason": "neo asked at the desk"}
        assert c.post(f"{ROSTER}/{path}", json=body).status_code == 200
    gone = account_deletion.Target(
        {"subject": ObjectId(), "nickname": "neo", "tombstone": ObjectId()}
    )
    account_deletion.scrub_roster(db, gone)
    for collection in (db.admin_audit, db.security_events):
        left = str(list(collection.find()))
        assert "neo" not in left and "asked at the desk" not in left


def test_an_outage_at_joining_keeps_a_good_link(world):
    c, db, _, mail = world
    token = invited(c, mail)
    old = now() - timedelta(days=2)
    db.web_roster.update_one({}, {"$set": {"checked_at": old}})
    School.down = True
    for _ in range(2):
        assert join(token)[1].status_code == 503
    assert db.web_roster.find_one()["check"] == "confirmed"
    School.down = False
    assert join(token)[1].status_code == 200


def test_a_goodbye_the_server_botches_does_not_send_again(world, monkeypatch):
    c, _, _, mail = world
    load(c, HEAD + row("neo"))
    send(c, ALL)

    def botched(smtp, *_):
        smtp.close()
        raise smtplib.SMTPResponseException(421, b"closing")

    monkeypatch.setattr(onboarding.smtplib.SMTP, "__exit__", botched)
    drain()
    app.state.redis.clock += 10**5
    drain()
    assert len(mail.sent) == 1


def test_a_cancel_just_before_the_link_mails_nothing(world, monkeypatch):
    c, db, _, mail = world
    load(c, HEAD + row("neo"), no_code=True)
    key = send(c, ALL).json()["id"]
    claim = roster_mail.claim

    def late(db_, query):
        taken = claim(db_, query)
        assert c.post(f"{MAIL}/{key}/cancel").status_code == 200
        return taken

    monkeypatch.setattr(roster_mail, "claim", late)
    drain()
    assert mail.sent == [] and "link" not in db.web_roster.find_one()


def test_a_refused_reminder_leaves_the_first_link(world):
    c, db, _, mail = world
    token = invited(c, mail)
    db.web_roster.update_one({}, {"$set": {"mailed_at": now() - timedelta(days=4)}})
    send(c, ALL)
    mail.failures = [smtplib.SMTPRecipientsRefused({"x": (550, b"mailbox full")})]
    drain()
    assert join(token)[1].status_code == 200


def test_checking_again_does_not_drop_queued_mails(world):
    c, _, _, mail = world
    load(c, HEAD + row("neo"))
    send(c, ALL)
    body = {"nicknames": ["neo"], "reason": "look again"}
    assert c.post(ROSTER + "/recheck", json=body).status_code == 200
    drain()
    assert mail.to() == [f"neo@{SCHOOL}"]


def test_the_preview_shows_the_words_that_will_be_sent(world):
    c, *_ = world

    def text():
        return c.post(MAIL + "/preview", json={"selection": ALL}).json()["text"]

    load(c, HEAD + row("neo"), no_code=True)
    assert "/join#k=sample" in text() and "no emailed code" in text()
    load(c, HEAD + row("trinity"))
    assert "/join#k=sample" in text() and "/join#nickname=" in text()
