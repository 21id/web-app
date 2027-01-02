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
from fastapi.testclient import TestClient

from web21 import app_mail, onboarding, roster, roster_mail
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
    settings.campus_networks = ""
    settings.geoip_database_path = ""
    settings.trusted_proxies = ""
    settings.campus_ip_multiplier = 10
    app.state.redis = Redis()
    monkeypatch.setattr(app.state, "otp_secret", b"x" * 32, raising=False)
    monkeypatch.setattr(app.state, "synthetic_demo", False, raising=False)
    recent(db, me)
    return client, db, me, Mail(monkeypatch)


def upload(text, encoding="utf-8"):
    return {"file": ("students.csv", text.encode(encoding), "text/csv")}


def check(c, text, verified=False, encoding="utf-8"):
    response = c.post(
        ROSTER + "/check",
        files=upload(text, encoding),
        data={"verified": str(verified).lower()},
    )
    assert response.status_code == 200, response.text
    return response.json()


def load(c, text, verified=False, request_id=None):
    response = c.post(
        ROSTER + ("/import-verified" if verified else "/import"),
        files=upload(text),
        data={"request_id": request_id or str(uuid4())},
    )
    assert response.status_code == 200, response.text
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
    assert answer["counts"] == {"new": 1, "exists": 1, "verify": 0, "wrong": 7}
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


def test_marking_verified_needs_the_right_and_a_confirmation(world):
    c, db, me, _ = world
    form = {"request_id": str(uuid4())}

    def ask():
        return c.post(
            ROSTER + "/import-verified", files=upload(HEAD + row("neo")), data=form
        )

    recent(db, me, minutes=6)
    assert ask().status_code == 428
    assert ask().json()["action"] == "special_access"
    recent(db, me)
    app.state.settings.global_admin_ids = ""
    assert ask().status_code == 403
    assert db.web_roster.count_documents({}) == 0


def test_the_mark_is_only_added_to_a_listed_person(world):
    c, db, *_ = world
    text = HEAD + row("neo")
    load(c, text)
    assert statuses(load(c, text, verified=True))["neo"][0] == "verify"
    assert db.web_roster.find_one()["vouched"] is True
    assert statuses(load(c, text))["neo"][0] == "exists"
    assert db.web_roster.find_one()["vouched"] is True


def sign_in(mail, nickname, browser=None, code=None):
    """The portal's email sign-in with the code from the mail; returns the last answer."""
    browser = browser or TestClient(
        app, base_url="https://test", headers={"X-21ID": "1"}
    )
    app.state.redis.clock += 120
    start = browser.post("/api/email/start", json={"nickname": nickname})
    assert start.status_code == 200, start.text
    assert str(mail.sent[-1]["To"]) == f"{nickname}@{SCHOOL}"
    sent = re.search(r"\b\d{6}\b", mail.sent[-1].get_body(("plain",)).get_content())[0]
    return browser, browser.post(
        "/api/email/verify", json={"id": start.json()["id"], "code": code or sent}
    )


def test_an_imported_record_cannot_be_taken_over(world):
    c, db, _, mail = world
    load(c, HEAD + row("neo"), verified=True)
    anyone = TestClient(app, base_url="https://test", headers={"X-21ID": "1"})
    # Telegram alone.
    assert anyone.post("/api/login", json=signed(777)).status_code != 200
    # A face: nothing is enrolled, and no face method starts an account.
    face = anyone.post("/api/face/start", json={"nickname": "neo", "consent": True})
    assert face.status_code != 200
    # The nickname typed, without the code of its mailbox.
    browser, answer = sign_in(mail, "neo", code="000000")
    assert answer.status_code == 400
    assert browser.get("/api/me").status_code == 401
    # Somebody else's mailbox gives somebody else's account.
    other, answer = sign_in(mail, "smith")
    assert answer.json() == {"status": "pending"}
    assert db.user.count_documents({}) == 1
    assert db.web_roster.find_one({"_id": "neo"})["joined_at"] is None


def test_the_school_email_gives_a_vouched_person_a_verified_account(world):
    c, db, me, mail = world
    db.user.update_one(
        {"_id": me}, {"$set": {"campus": {"short_name": "TAS", "uuid": "u-1"}}}
    )
    load(c, HEAD + row("neo", name="Thomas", wave="24_03_TAS"), verified=True)
    browser, answer = sign_in(mail, "neo")
    assert answer.json()["status"] == "ready", answer.text
    assert browser.get("/api/me").json()["nickname"] == "neo"
    user = db.user.find_one({"nickname": "neo"})
    assert user["is_verified"] and "telegram_id" not in user
    assert user["campus"] == {"short_name": "TAS", "uuid": "u-1"}
    assert (user["name"], user["wave_name"]) == ("Thomas", "24_03_TAS")
    assert db.web_onboarding.count_documents({}) == 0
    assert db.web_roster.find_one()["joined_at"]
    assert c.get(ROSTER).json()["total"] == 0


def test_without_the_mark_joining_is_the_usual_check_by_the_platform(world):
    c, db, _, mail = world
    load(c, HEAD + row("neo"))
    _, answer = sign_in(mail, "neo")
    assert answer.json() == {"status": "pending"}
    assert db.user.find_one({"nickname": "neo"}) is None
    assert db.web_onboarding.find_one()["nickname"] == "neo"


def test_who_has_not_joined(world):
    c, db, *_ = world
    load(c, HEAD + row("neo") + row("trinity"))
    assert [r["nickname"] for r in c.get(ROSTER).json()["items"]] == [
        "neo",
        "trinity",
    ]
    # The bot registered one of them.
    db.user.insert_one({"nickname": "neo", "is_verified": True})
    answer = c.get(ROSTER, params={"q": "tri"}).json()
    assert [r["nickname"] for r in answer["items"]] == ["trinity"]
    assert c.get(ROSTER).json()["total"] == 1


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
    load(c, HEAD + row("neo") + row("trinity") + row("morph"))
    stop = app_mail.address_key(app.state.settings, f"morph@{SCHOOL}")
    db.app_mail_blocks.insert_one({"_id": stop})
    selection = {
        "scope": "emails",
        "emails": f"neo@{SCHOOL}; trinity@{SCHOOL}\nmorph@{SCHOOL}, "
        f"student@{SCHOOL} x@gmail.com",
    }
    preview = c.post(MAIL + "/preview", json={"selection": selection}).json()
    assert preview["recipients"] == 2
    assert {k: v for k, v in preview["skipped"].items() if v} == {
        "joined": 1,
        "stopped": 1,
        "invalid": 1,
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
    db.web_invites.update_many({}, {"$set": {"sent_at": now() - timedelta(days=4)}})
    db.user.insert_one({"nickname": "trinity", "is_verified": True})
    assert send(c, ALL).status_code == 200
    drain()
    assert mail.to()[2:] == [f"neo@{SCHOOL}"]
    assert mail.sent[2]["Subject"] == roster_mail.REMINDER
    db.web_invites.update_many({}, {"$set": {"sent_at": now() - timedelta(days=9)}})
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
    mail.failures = [smtplib.SMTPAuthenticationError(535, b"no")]
    with pytest.raises(app_mail.ServerAway):
        roster_mail.run_one(app.state)
    assert db.web_invites.count_documents({"status": "queued"}) == 2
    mail.failures = [smtplib.SMTPRecipientsRefused({"x": (550, b"unknown")})]
    app.state.redis.clock += 60
    assert roster_mail.run_one(app.state)
    # The process died after the server took the mail.
    roster_mail.claim(db, roster_mail.due(db))
    db.web_invites.update_many(
        {"status": "sending"}, {"$set": {"claimed_at": now() - timedelta(hours=1)}}
    )
    roster_mail.cleanup(db)
    drain()
    assert mail.sent == []
    assert db.web_invites.count_documents({"status": "failed", "refused": True}) == 2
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
