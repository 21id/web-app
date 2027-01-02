"""Invitations by mail: rights, limits, the letter, the queue and the stop link."""

import asyncio
import email
import email.policy
import re
import smtplib
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone
from urllib.parse import urlsplit

import pytest
from bson import ObjectId
from pymongo.errors import OperationFailure

from web21 import account_deletion, app_mail, onboarding
from web21.main import app
from web21.sessions import now

from .real_mongo import client as client
from .real_mongo import memory_client as memory_client
from .real_mongo import real
from .test_mini_apps import FakeRedis, admin
from .test_mini_apps import world as world

GUEST = "guest@example.org"
START = (now() + timedelta(days=3)).replace(hour=9, minute=0, second=0, microsecond=0)
END = START + timedelta(minutes=90)


class Redis(FakeRedis):
    def incrby(self, key, by):
        self.values[key] = int(self.values.get(key, 0)) + by
        return self.values[key]


class Mail:
    """A mail server that keeps the bytes `smtplib` would put on the wire."""

    def __init__(self, world, monkeypatch):
        self.world, self.sent, self.failures = world, [], []
        self.logins, self.login_failures = 0, []
        outer = self

        class Wire(smtplib.SMTP):
            def __init__(self, host, port, timeout):
                super().__init__()

            def starttls(self, *, context=None):
                assert context.verify_mode.name == "CERT_REQUIRED"

            def ehlo_or_helo_if_needed(self):
                pass

            def login(self, user, password):
                outer.logins += 1
                if outer.login_failures:
                    raise outer.login_failures.pop(0)

            def sendmail(self, sender, to, message, *_):
                if outer.failures:
                    raise outer.failures.pop(0)
                outer.sent.append((sender, to, message))

            def quit(self):
                pass

            def __exit__(self, *_):
                self.close()

        monkeypatch.setattr(onboarding.smtplib, "SMTP", Wire)
        settings = app.state.settings
        settings.smtp_host, settings.smtp_port = "mail.test", 587
        settings.smtp_login = settings.smtp_password = "x"
        settings.smtp_sender = "no-reply@21id.uz"
        settings.portal_origin = "https://app.21id.uz"
        settings.app_mail_key = "k" * 32
        settings.app_mail_student_daily = 20
        settings.app_mail_address_daily = 5
        settings.app_mail_app_daily = 500
        settings.invite_mail_per_hour = settings.invite_mail_per_day = 10_000
        world.redis = app.state.redis = Redis()
        self.key = world.app(mail_allowed=True)
        self.slug = world.db.web_apps.find_one({"_id": self.key})["mini"]["slug"]
        self.url = f"https://{self.slug}.21app.uz/guest/#{'a' * 36}"
        self.session = world.session(self.key)

    def ask(self, kind="invited", to=GUEST, key=None, session=True, **params):
        return self.world.call(
            key or self.key,
            "mail",
            "invite",
            session=self.session if session is True else session,
            params={
                "to": {"email": to} if isinstance(to, str) else to,
                "event": "event-1",
                "kind": kind,
                "title": "Design review",
                "starts_at": START.isoformat(),
                "ends_at": END.isoformat(),
                "place": "Room 3",
                "url": self.url,
                **params,
            },
            fresh=False,
        )

    def status(self, *args, **params):
        response = self.ask(*args, **params)
        assert response.status_code == 200, response.text
        return response.json()["status"]

    def run(self):
        """Send what is due; the messages sent by this call, parsed."""
        before = len(self.sent)
        try:
            while app_mail.run_one(app.state):
                pass
        except app_mail.ServerAway:
            pass
        return [
            email.message_from_bytes(raw, policy=email.policy.default)
            for _, _, raw in self.sent[before:]
        ]


@pytest.fixture
def mail(world, monkeypatch):
    return Mail(world, monkeypatch)


def refusal(response):
    return response.status_code, response.json()["code"]


def calendar(message):
    [item] = message.iter_attachments()
    assert item.get_filename() == "invite.ics"
    raw = item.get_payload(decode=True)
    assert all(len(line) <= 75 for line in raw.split(b"\r\n"))
    lines = raw.decode().replace("\r\n ", "").strip().split("\r\n")
    values = dict(line.split(":", 1) for line in lines)
    assert item.get_param("method") == values["METHOD"]
    return values


def test_an_administrator_gives_the_right_and_it_is_recorded(world, mail):
    key = world.app()
    session = world.session(key)
    assert refusal(mail.ask(key=key, session=session)) == (403, "mail_not_allowed")
    path = f"/api/admin/apps/{key}/hosting"
    assert world.client.put(path, json={"mail": True}).status_code == 403
    admin(world)
    assert world.client.get(path).json()["mail"] is False
    assert world.client.put(path, json={"mail": True}).json()["mail"] is True
    note = world.db.admin_audit.find_one({"action": "mini_app.hosting_limits"})
    assert note["mail"] is True and note["actor"] == world.me
    slug = world.db.web_apps.find_one({"_id": key})["mini"]["slug"]
    url = f"https://{slug}.21app.uz/"
    assert mail.status(key=key, session=session, url=url) == "queued"
    # The right taken away also stops what waits in the queue.
    world.client.put(path, json={"mail": False})
    assert mail.run() == []
    assert world.db.app_mail_queue.find_one()["status"] == "skipped"


def test_an_app_that_is_not_listed_sends_nothing(world, mail):
    world.db.web_apps.update_one({"_id": mail.key}, {"$set": {"mini.hidden": True}})
    assert refusal(mail.ask(session=None))[1] == "mail_not_allowed"


def test_the_letter(world, mail):
    world.db.user.update_one(
        {"_id": world.me}, {"$set": {"campus.short_name": "Tashkent"}}
    )
    assert mail.status() == "queued"
    [message] = mail.run()
    assert mail.sent[0][:2] == ("no-reply@21id.uz", [GUEST])
    assert message["Subject"] == "student invites you: Design review"
    plain, html = (message.get_body((k,)).get_content() for k in ("plain", "html"))
    for body in (plain, html):
        assert "student, a student of School 21, invites you through Planner." in body
        assert mail.url in body and "Room 3" in body
        # UTC from the app is shown in the time of the inviter's campus.
        assert f"{START:%d.%m.%Y} 14:00–15:30 (UTC+5)" in body
    values = calendar(message)
    assert values["METHOD"] == "REQUEST" and values["STATUS"] == "CONFIRMED"
    assert values["DTSTART"] == f"{START:%Y%m%d}T090000Z"
    assert values["DTEND"] == f"{START:%Y%m%d}T103000Z"
    assert values["SEQUENCE"] == "0" and values["URL"] == mail.url
    raw = mail.sent[0][2]
    stop = message["List-Unsubscribe"]
    # On one line and as it is: mail programs do not decode this header.
    assert f"List-Unsubscribe: {stop}\r\n".encode() in raw.replace(b":\r\n ", b": ")
    assert message["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert stop.strip("<>") in plain


def test_an_offset_of_the_app_is_kept(mail):
    plus3 = START.astimezone(timezone(timedelta(hours=3)))
    assert mail.status(
        starts_at=plus3.isoformat(), ends_at=(plus3 + timedelta(hours=1)).isoformat()
    )
    [message] = mail.run()
    assert "12:00–13:00 (UTC+3)" in message.get_body(("plain",)).get_content()
    assert calendar(message)["DTSTART"].endswith("T090000Z")


@pytest.mark.parametrize(
    "bad",
    [
        {"title": "Hi\r\nBcc: all@example.org"},
        {"title": "Hi\nthere"},
        {"title": "safe\u202etxt"},
        {"title": "  "},
        {"title": "x" * 121},
        {"place": "Room\x003"},
        {"event": "a b"},
        {"event": "e\n"},
        {"to": "guest@example.org\r\nBcc: a@example.org"},
        {"to": "Guest <guest@example.org>"},
        {"to": "a@example.org,b@example.org"},
        {"to": '"a b"@example.org'},
        {"to": "a@localhost"},
        {"to": {"email": GUEST, "nickname": "student"}},
        {"to": {}},
        {"starts_at": "2027-05-01T10:00:00"},
        {"ends_at": START.isoformat()},
        {"ends_at": (START + timedelta(days=32)).isoformat()},
        {"starts_at": "0001-01-01T00:00:00+14:00"},
        {
            "starts_at": (now() - timedelta(hours=2)).isoformat(),
            "ends_at": (now() - timedelta(hours=1)).isoformat(),
        },
        {"html": "<b>x</b>"},
        {"language": "de"},
        {"kind": "advert"},
    ],
)
def test_values_that_are_refused(mail, bad):
    assert refusal(mail.ask(**bad)) == (422, "invalid_params")
    assert mail.run() == []


def test_a_link_leads_only_to_the_app(world, mail):
    world.db.mini_domains.insert_one(
        {
            "_id": "d",
            "app_id": mail.key,
            "domain": "rooms.example",
            "status": "verified",
        }
    )
    world.db.mini_domains.insert_one(
        {"_id": "e", "app_id": mail.key, "domain": "new.example", "status": "pending"}
    )
    host = f"{mail.slug}.21app.uz"
    for url in (
        f"http://{host}/",
        f"https://{host}.evil.example/",
        f"https://{host}@evil.example/",
        f"https://evil.example\\@{host}/",
        f"https://{host}:8443/",
        "https://other.21app.uz/",
        "https://new.example/",
        f'https://{host}/"><script>',
        f"https://{host}/a b",
        "javascript:alert(1)",
        "https://[/",
    ):
        assert refusal(mail.ask(url=url)) == (422, "invalid_params"), url
    assert mail.status(url="https://rooms.example/x?y=1#z") == "queued"


def test_words_of_the_app_are_neither_markup_nor_links(mail):
    title = "<img src=x onerror=1> & win at evil.example/x; a,b"
    assert mail.status(title=title, place="</p><a href=//evil.example>") == "queued"
    [message] = mail.run()
    plain, html = (message.get_body((k,)).get_content() for k in ("plain", "html"))
    assert "<img" not in html and "&lt;img" in html and "<a href=//" not in html
    assert "evil.example" not in html and "evil.example" not in plain
    assert calendar(message)["SUMMARY"] == (
        "<img src=x onerror=1> & win at evil.\u200bexample/\u200bx\\; a\\,b"
    )


def test_a_long_subject_is_cut_and_other_alphabets_survive(mail):
    mail.status(title="Ж" * 120, language="ru")
    [message] = mail.run()
    assert message["Subject"] == "student приглашает вас: " + "Ж" * 120
    mail.status("changed", title="🙂" * 120)
    [message] = mail.run()
    assert len(message["Subject"]) <= app_mail.SUBJECT + 1
    assert calendar(message)["SUMMARY"] == "🙂" * 120


def test_a_repeated_call_sends_nothing(world, mail):
    assert mail.status() == "queued" and mail.status() == "queued"
    assert len(mail.run()) == 1
    assert mail.status() == "sent"
    assert mail.status(to="GUEST@Example.org") == "sent"
    assert mail.run() == []
    # A call that broke off between its two writes is completed by its repetition.
    world.db.app_mail_queue.delete_many({})
    assert mail.status() == "queued" and len(mail.run()) == 1


def test_one_calendar_entry_through_its_changes(world, mail):
    mail.status()
    first = calendar(mail.run()[0])
    later = (START + timedelta(hours=1)).isoformat()
    moved = {"starts_at": later, "ends_at": (END + timedelta(hours=1)).isoformat()}
    # A schedule has no student; the invitation made before is enough.
    assert mail.status("changed", session=None, **moved) == "queued"
    second = calendar(mail.run()[0])
    assert mail.status("reminder", session=None) == "skipped"
    assert mail.status("reminder", session=None, **moved) == "queued"
    [reminder] = mail.run()
    assert reminder["Subject"] == "Reminder: Design review"
    assert mail.status("reminder", session=None, **moved) == "sent"
    assert mail.status("cancelled", session=None, **moved) == "queued"
    [message] = mail.run()
    last = calendar(message)
    assert mail.url not in message.get_body(("plain",)).get_content()
    assert first["UID"] == second["UID"] == last["UID"]
    assert [v["SEQUENCE"] for v in (first, second, last)] == ["0", "1", "2"]
    assert (last["METHOD"], last["STATUS"]) == ("CANCEL", "CANCELLED")
    assert mail.status("reminder", session=None, **moved) == "skipped"
    # Invited again after a cancellation is a new mail of the same entry.
    assert mail.status(**moved) == "queued"
    assert calendar(mail.run()[0])["UID"] == first["UID"]


def test_an_older_state_never_arrives_after_a_newer_one(world, mail):
    mail.status()
    mail.status("cancelled")
    [message] = mail.run()
    assert calendar(message)["METHOD"] == "CANCEL"


def test_who_may_ask(world, mail):
    assert refusal(mail.ask(session=None)) == (401, "unauthenticated")
    assert refusal(mail.ask(session="21mini_" + "x" * 43)) == (401, "invalid_session")
    for kind in ("changed", "cancelled", "reminder"):
        assert mail.status(kind, session=None) == "skipped"
    # Another app cannot speak about this one's event.
    other = world.app(mail_allowed=True)
    mail.status()
    assert mail.status("cancelled", key=other, session=None, url="") == "skipped"
    world.db.notification_pauses.insert_one(
        {"_id": world.me, "resolved_by": None, "until": None}
    )
    assert refusal(mail.ask(event="event-2"))[1] == "sender_paused"


def test_a_shared_screen_sends_no_invitations(world, mail):
    world.db.terminal_sessions.insert_one(
        {
            "_id": "t",
            "terminal": "hall",
            "expires": now() + timedelta(minutes=5),
            "last_seen": now(),
        }
    )
    world.db.mini_sessions.update_one(
        {}, {"$set": {"via": "terminal", "terminal": "hall", "terminal_session": "t"}}
    )
    assert refusal(mail.ask()) == (403, "insufficient_scope")


def test_a_closed_mail_server_is_said_at_once(mail):
    app.state.settings.app_mail_key = "short"
    assert refusal(mail.ask()) == (503, "mail_unavailable")


def test_limit_of_new_addresses_per_student(mail):
    app.state.settings.app_mail_student_daily = 2
    assert mail.status(to="a@example.org") == "queued"
    assert mail.status(to="b@example.org") == "queued"
    response = mail.ask(to="c@example.org")
    assert refusal(response) == (429, "rate_limited")
    assert response.json()["limit"] == "student"
    assert response.json()["retry_after"] and response.headers["Retry-After"]
    # Somebody invited before is not new.
    assert mail.status(to="a@example.org", event="event-2") == "queued"


def test_limit_per_mailbox_whatever_its_spelling(mail):
    spellings = (
        "a.b@gmail.com",
        "ab+1@gmail.com",
        "AB@googlemail.com",
        "a.b+2@GMAIL.com",
        "ab@gmail.com",
    )
    for number, to in enumerate(spellings):
        assert mail.status(to=to, event=f"e{number}") == "queued"
    response = mail.ask(to="a.b+9@gmail.com", event="e9")
    assert (refusal(response), response.json()["limit"]) == (
        (429, "rate_limited"),
        "address",
    )


def test_limit_per_app_and_a_refusal_costs_nothing(mail):
    app.state.settings.app_mail_app_daily = 1
    assert mail.status() == "queued"
    for _ in range(6):
        response = mail.ask(to="b@example.org")
        assert (response.status_code, response.json()["limit"]) == (429, "app")
    app.state.settings.app_mail_app_daily = 2
    assert mail.status(to="b@example.org") == "queued"


def test_students_by_id_and_nickname_without_showing_the_address(world, mail):
    peer = world.db.user.insert_one(
        {"nickname": "peer", "is_verified": True, "language": "ru"}
    ).inserted_id
    response = mail.ask(to={"nickname": "Peer"})
    assert response.json() == {"status": "queued"}
    assert mail.status(to={"user": str(peer)}) == "queued"
    assert mail.status(to="peer@student.21-school.ru") == "queued"
    [message] = mail.run()
    assert message["To"] == "peer@student.21-school.ru"
    assert message["Subject"] == "student приглашает вас: Design review"
    assert world.db.app_mail_invites.find_one()["email"] is None
    # An unknown student, a refusal and a block look the same.
    assert mail.status(to={"nickname": "nobody"}) == "skipped"
    assert mail.status(to={"user": str(ObjectId())}) == "skipped"
    world.db.user_blocks.insert_one(
        {"user_id": peer, "blocked_kind": "user", "blocked_id": world.me}
    )
    assert mail.status(to={"nickname": "peer"}, event="event-2") == "skipped"
    world.db.user_blocks.delete_many({})
    world.db.user.update_one({"_id": peer}, {"$set": {"app_messages": False}})
    assert mail.status(to={"nickname": "peer"}, event="event-3") == "skipped"


def test_ones_own_booking(world, mail):
    app.state.settings.app_mail_student_daily = 0
    assert mail.status(to={"user": str(world.me)}) == "queued"
    [message] = mail.run()
    assert message["Subject"] == "Booked: Design review"
    assert "You booked this in Planner." in message.get_body(("plain",)).get_content()
    mail.status("changed", session=None, place="Room 4", to={"user": str(world.me)})
    assert mail.run()[0]["Subject"] == "Changed: Design review"


def due(world):
    past = now() - timedelta(seconds=1)
    world.db.app_mail_queue.update_many({}, {"$set": {"next_attempt_at": past}})


def test_a_mail_survives_a_server_that_is_away(world, mail, caplog):
    mail.status()
    mail.failures = [
        smtplib.SMTPDataError(451, GUEST.encode()),
        smtplib.SMTPRecipientsRefused({GUEST: (450, b"later")}),
    ]
    assert mail.run() == []
    assert world.db.app_mail_queue.find_one()["status"] == "queued"
    due(world)
    assert mail.run() == []
    due(world)
    [message] = mail.run()
    sequence = world.db.app_mail_queue.find_one()
    assert sequence["attempts"] == 3 and sequence["status"] == "sent"
    assert message["Message-ID"].startswith(f"<{sequence['_id'].replace(':', '.')}@")
    assert GUEST not in caplog.text and GUEST not in repr(sequence)
    # Nothing of the letter stays, above all not the personal link.
    assert not {"url", "title", "place"} & set(sequence)


def test_a_mail_taken_by_a_process_that_died_is_sent_later(world, mail):
    mail.status()
    assert app_mail.claim(world.db)
    assert mail.run() == []
    due(world)
    assert len(mail.run()) == 1


def test_a_refused_address_is_not_tried_again(world, mail, caplog):
    mail.status()
    mail.failures = [smtplib.SMTPRecipientsRefused({GUEST: (550, b"No such user")})]
    assert mail.run() == []
    assert world.db.app_mail_queue.find_one()["status"] == "failed"
    assert mail.status() == "skipped"
    assert GUEST not in caplog.text


def test_the_stop_link(world, mail):
    mail.status()
    mail.status(event="event-2")
    path = urlsplit(mail.run()[0]["List-Unsubscribe"].strip("<>")).path
    # No session and no portal header: only the signature counts.
    http = mail.world.client.__class__(app, base_url="https://test")
    asked = http.get(path, headers={"Accept-Language": "ru"})
    assert asked.status_code == 200 and "Не присылать" in asked.text
    assert "form-action 'self'" in asked.headers["Content-Security-Policy"]
    assert mail.status(event="event-3") == "queued"
    forged = path[:-4] + ("AAAA" if path[-4:] != "AAAA" else "BBBB")
    assert http.post(forged).status_code == 404
    assert http.post(app_mail.STOP_PATH + "x").status_code == 422
    assert not world.db.app_mail_blocks.count_documents({})
    done = http.post(path, data={"List-Unsubscribe": "One-Click"})
    assert done.status_code == 200 and http.post(path).status_code == 200
    assert mail.run() == []
    for params in ({}, {"event": "event-4"}, {"to": "guest+new@example.org"}):
        assert mail.status(**params) == "skipped"
    assert mail.status("cancelled", session=None) == "skipped"
    # Neither the address nor a plain hash of it is kept.
    [block] = world.db.app_mail_blocks.find()
    assert set(block) == {"_id", "at"} and re.fullmatch("[0-9a-f]{32}", block["_id"])
    assert block["_id"] not in onboarding.digest(GUEST)
    assert not world.db.app_mail_invites.count_documents({})


def test_addresses_go_thirty_days_after_the_event(world, mail):
    mail.status()
    row = world.db.app_mail_invites.find_one()
    assert row["email"] == GUEST and row["delete_at"] == END + timedelta(days=30)
    app_mail.cleanup(world.db)
    assert world.db.app_mail_invites.count_documents({}) == 1
    past = {"$set": {"delete_at": now() - timedelta(seconds=1)}}
    world.db.app_mail_invites.update_many({}, past)
    world.db.app_mail_queue.update_many({}, past)
    app_mail.cleanup(world.db)
    assert not world.db.app_mail_invites.count_documents({})
    assert not world.db.app_mail_queue.count_documents({})


def test_deleting_the_app_deletes_its_invitations(world, mail):
    mail.status()
    app.state.settings.host_internal_token = ""
    account_deletion.retire_app(
        app.state, world.db.web_apps.find_one({"_id": mail.key})
    )
    assert not world.db.app_mail_invites.count_documents({})
    assert mail.run() == []


def test_an_event_that_is_over_sends_no_invitation(world, mail):
    mail.status()
    world.db.app_mail_queue.update_one({}, {"$set": {"ends_at": now()}})
    assert mail.run() == []


def test_missing_database_rights_stop_only_the_mail(mail, monkeypatch, caplog):
    class Denied:
        def __getattr__(self, name):
            def refuse(*args, **kwargs):
                raise OperationFailure("not authorized", 13)

            return refuse

    class Db:
        def __init__(self, db):
            self.db = db

        def __getattr__(self, name):
            return Denied() if name.startswith("app_mail") else getattr(self.db, name)

    monkeypatch.setattr(app.state, "db", Db(app.state.db))
    asyncio.run(app_mail.indexes(app.state.db))
    assert "check the Mongo rights" in caplog.text
    assert refusal(mail.ask()) == (503, "mail_unavailable")

    async def worker():
        stopped = asyncio.Event()
        asyncio.get_running_loop().call_later(0.1, stopped.set)
        await app_mail.loop(app.state, stopped)

    asyncio.run(worker())


@real
def test_parallel_calls_and_workers_send_one_mail(world, mail):
    asyncio.run(app_mail.indexes(world.db))
    with ThreadPoolExecutor(6) as pool:
        answers = list(pool.map(lambda _: mail.ask(), range(6)))
        assert {r.json()["status"] for r in answers} == {"queued"}
        list(pool.map(lambda _: app_mail.run_one(app.state), range(6)))
    assert len(mail.sent) == 1
    assert world.db.app_mail_invites.find_one()["sequence"] == 1
    names = {
        index["key"][0][0]
        for index in world.db.app_mail_invites.index_information().values()
    }
    assert {"delete_at", "inviter_id", "address_key"} <= names


def plain_of(message):
    return message.get_body(("plain",)).get_content()


@pytest.mark.parametrize(
    "to",
    [
        "=?utf-8?b?Z3Vlc3Q=?=@example.org",
        "=?utf-8?q?guest?=@example.org",
        "=?utf-8?q?a=0D=0A?=@example.org",
        "x=?utf-8?q?y?=@example.org",
    ],
)
def test_an_encoded_address_is_refused(mail, to):
    assert refusal(mail.ask(to=to)) == (422, "invalid_params")


def test_the_letter_goes_to_exactly_the_address_that_was_checked(mail):
    odd = "a!#$%&'*+-/=^?_`{|}~b.c=3Dd@example.org"
    assert mail.status(to=odd) == "queued"
    [message] = mail.run()
    assert mail.sent[0][1] == [odd]
    assert [a.addr_spec for a in message["To"].addresses] == [odd]


def test_encoded_words_in_a_title_stay_words(mail):
    title = "=?utf-8?q?a=0D=0ABcc:_x@evil.example?="
    assert mail.status(title=title, place=title) == "queued"
    [message] = mail.run()
    assert message["Bcc"] is None
    assert "utf-8" in message["Subject"] and "evil.example" not in message["Subject"]


def test_a_mail_that_cannot_be_written_holds_up_no_other(world, mail, monkeypatch):
    mail.status()
    mail.status(to="good@example.org")
    real_letter = app_mail.letter

    def letter(state, item):
        row = world.db.app_mail_invites.find_one({"_id": item["invite"]})
        if row["email"] == GUEST:
            raise ValueError(GUEST)
        return real_letter(state, item)

    monkeypatch.setattr(app_mail, "letter", letter)
    assert [m["To"] for m in mail.run()] == ["good@example.org"]
    for _ in range(app_mail.MAX_ATTEMPTS):
        due(world)
        mail.run()
    bad = world.db.app_mail_queue.find_one({"status": {"$ne": "sent"}})
    assert (bad["status"], bad["attempts"]) == ("failed", app_mail.MAX_ATTEMPTS)


def test_no_link_of_the_app_reaches_subject_or_calendar(mail):
    link = "https://evil.example/x"
    assert mail.status(title=f"See {link}", place=link) == "queued"
    [message] = mail.run()
    values = calendar(message)
    for text in (message["Subject"], values["SUMMARY"], values["LOCATION"]):
        assert "evil" in text and "evil.example" not in text and "://" not in text
    assert values["URL"] == mail.url


def pause(world):
    world.db.notification_pauses.insert_one(
        {"_id": world.me, "resolved_by": None, "until": None}
    )


def test_a_paused_students_words_go_nowhere(world, mail):
    mail.status()
    mail.run()
    mail.status("changed", session=None, title="Waiting words")
    pause(world)
    assert mail.run() == []
    for kind in ("changed", "reminder"):
        for session in (None, True):
            response = mail.ask(kind, session=session, title="New words")
            assert refusal(response) == (403, "sender_paused"), kind
    # The guest still hears that it is off, in our words only.
    assert mail.status("cancelled", title="New words", place="New place") == "queued"
    [message] = mail.run()
    assert calendar(message)["METHOD"] == "CANCEL"
    assert "New" not in str(message["Subject"]) + plain_of(message)
    assert "New" not in calendar(message)["SUMMARY"]


def test_spellings_of_one_yandex_mailbox(mail):
    spellings = (
        "ivan.petrov@yandex.ru",
        "ivan-petrov@ya.ru",
        "Ivan.Petrov@yandex.com",
        "ivan-petrov+x@yandex.kz",
        "ivan.petrov@yandex.uz",
    )
    keys = {app_mail.address_key(app.state.settings, to) for to in spellings}
    assert len(keys) == 1
    other = app_mail.address_key(app.state.settings, "ivan-petrov@example.org")
    assert other != app_mail.address_key(app.state.settings, "ivan.petrov@example.org")


def test_a_day_without_a_mail_server_loses_nothing(world, mail, monkeypatch):
    mail.status()
    clock = [now()]
    monkeypatch.setattr(app_mail, "now", lambda: clock[0])
    until = clock[0] + timedelta(hours=24)
    while clock[0] < until:
        mail.failures = [ConnectionRefusedError()]
        assert mail.run() == []
        item = world.db.app_mail_queue.find_one()
        assert item["status"] == "queued"
        clock[0] += timedelta(seconds=app_mail.LONGEST_AWAY)
    assert mail.status() == "queued"
    mail.failures = []
    assert clock[0] - until <= timedelta(seconds=app_mail.LONGEST_AWAY)
    assert len(mail.run()) == 1


def test_a_server_that_never_returns_ends_the_tries(world, mail):
    mail.status()
    old = now() - app_mail.GIVE_UP - timedelta(minutes=1)
    world.db.app_mail_queue.update_many({}, {"$set": {"created_at": old}})
    mail.failures = [ConnectionRefusedError()]
    mail.run()
    assert world.db.app_mail_queue.find_one()["status"] == "failed"


@pytest.mark.parametrize(
    "error",
    [
        smtplib.SMTPDataError(554, b"rejected " + GUEST.encode()),
        smtplib.SMTPSenderRefused(553, b"not yours", "no-reply@21id.uz"),
    ],
)
def test_a_permanent_refusal_is_final_and_the_next_mail_goes(world, mail, error):
    mail.status()
    mail.status(to="good@example.org")
    mail.failures = [error]
    assert [m["To"] for m in mail.run()] == ["good@example.org"]
    states = sorted(row["status"] for row in world.db.app_mail_queue.find())
    assert states == ["failed", "sent"]


def test_a_temporary_refusal_waits_alone(world, mail):
    mail.status()
    mail.status(to="good@example.org")
    mail.failures = [smtplib.SMTPDataError(451, b"later")]
    assert [m["To"] for m in mail.run()] == ["good@example.org"]
    due(world)
    assert len(mail.run()) == 1


@pytest.mark.parametrize(
    "error",
    [
        smtplib.SMTPAuthenticationError(535, b"bad " + GUEST.encode()),
        ConnectionRefusedError(GUEST),
        TimeoutError(),
        smtplib.SMTPServerDisconnected(GUEST),
        smtplib.SMTPConnectError(554, b"no"),
        smtplib.SMTPDataError(421, b"closing"),
    ],
)
def test_a_server_that_is_away_is_asked_once(world, mail, error, caplog):
    for number in range(4):
        mail.status(to=f"g{number}@example.org")
    mail.login_failures = [error]
    with pytest.raises(app_mail.ServerAway):
        while app_mail.run_one(app.state):
            pass
    assert mail.logins == 1 and not mail.sent
    rows = list(world.db.app_mail_queue.find())
    assert {row["status"] for row in rows} == {"queued"}
    # It is not the mail's fault: nothing counts against it, and all go at once later.
    assert {row["attempts"] for row in rows} == {0}
    assert len(mail.run()) == 4
    assert GUEST not in caplog.text


def test_one_mail_that_breaks_the_connection_does_not_stay_first(world, mail):
    mail.status()
    mail.status(to="good@example.org")
    mail.failures = [smtplib.SMTPServerDisconnected()]
    assert mail.run() == []
    assert [m["To"] for m in mail.run()] == ["good@example.org", GUEST]


def test_the_worker_waits_longer_each_time_and_says_it_once(mail, monkeypatch, caplog):
    mail.status()
    mail.login_failures = [smtplib.SMTPAuthenticationError(535, b"x")] * 6
    waits = []

    async def scenario():
        stopped = asyncio.Event()

        async def wait_for(waiting, timeout):
            waiting.close()
            waits.append(timeout)
            if len(waits) == 8:
                stopped.set()
            raise TimeoutError

        monkeypatch.setattr(app_mail.asyncio, "wait_for", wait_for)
        await app_mail.loop(app.state, stopped)

    caplog.set_level("WARNING", logger="web21.app_mail")
    asyncio.run(scenario())
    minutes = [300, 600, 1200, 2400, 3600, 3600]
    assert waits == [*minutes, app_mail.PAUSE, app_mail.PAUSE]
    assert mail.logins == 7 and len(mail.sent) == 1
    lines = [r for r in caplog.records if r.name == "web21.app_mail"]
    assert len(lines) == 6 and "SMTPAuthenticationError" in lines[0].getMessage()
