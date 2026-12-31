"""Sign in with Telegram by a link to the bot: what each browser and request may do."""

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from web21 import geoip, onboarding, telegram_signin
from web21.main import app
from web21.sessions import now

from .test_api import client  # noqa: F401  (fixture)

START = "/api/telegram-signin/start"
STATUS = "/api/telegram-signin/status"
EMAIL = "/api/telegram-signin/email"
CONNECT = "/api/telegram-signin/connect"


@pytest.fixture
def mail(client, monkeypatch):  # noqa: F811
    """Real email codes, delivered to a list instead of SMTP."""
    settings = app.state.settings
    for name, value in (
        ("smtp_host", "mail.test"),
        ("smtp_sender", "id@example.test"),
        ("smtp_login", "login"),
        ("smtp_password", "password"),
        ("otp_key", "k" * 32),
    ):
        setattr(settings, name, value)
    app.state.otp_secret = b"k" * 32
    app.state.redis = Redis()
    sent = []
    monkeypatch.setattr(
        onboarding,
        "deliver",
        lambda cfg, nick, subject, body: sent.append((nick, subject, body)),
    )
    return sent


class Redis:
    def __init__(self):
        self.values = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.values:
            return False
        self.values[key] = value
        return True

    def get(self, key):
        return self.values.get(key)

    def eval(self, script, keys, key, window):
        self.values[key] = self.values.get(key, 0) + 1
        return self.values[key]


def browser():
    return TestClient(app, base_url="https://test", headers={"X-21ID": "1"})


def begin(http):
    response = http.post(START, json={})
    assert response.status_code == 200, response.text
    return response.json()


def status(http, key):
    return http.post(STATUS, json={"id": key})


def confirm(key, telegram, nickname):
    """What the bot records once the student has pressed the matching number."""
    app.state.db.web_telegram_signins.update_one(
        {"_id": key},
        {
            "$set": {
                "state": "confirmed",
                "telegram_id": telegram,
                "telegram_username": "sample",
                "telegram_label": "@sample",
                "nickname": nickname,
                "expires_at": now() + timedelta(minutes=10),
            }
        },
    )


def code_in(sent):
    return next(word for word in sent[-1][2].split() if word[:6].isdigit())[:6]


def prove(http, key, sent):
    attempt = http.post(EMAIL, json={"id": key})
    assert attempt.status_code == 200, attempt.text
    return http.post(
        "/api/email/verify", json={"id": attempt.json()["id"], "code": code_in(sent)}
    )


def student(nickname, telegram=None):
    key = ObjectId()
    row = {
        "_id": key,
        "nickname": nickname,
        "is_verified": True,
        "campus": {"short_name": "TAS"},
    }
    if telegram:
        row["telegram_id"] = telegram
    app.state.db.user.insert_one(row)
    return key


def connect(http, key):
    return http.post(CONNECT, json={"id": key})


def signed_in(sent, nickname="fresh"):
    """A student without Telegram who proved the email after `777` answered."""
    http = browser()
    key = begin(http)["id"]
    subject = student(nickname)
    confirm(key, 777, nickname)
    answer = prove(http, key, sent).json()
    assert answer == {
        "status": "ready",
        "telegram": "offer",
        "telegram_username": "sample",
    }
    return http, key, subject


def linked_to(subject):
    return app.state.db.user.find_one({"_id": subject}).get("telegram_id")


def test_link_carries_a_uuidv7_and_a_random_token_bound_to_the_browser(mail):
    http = browser()
    response = http.post(START, json={})
    body = response.json()
    start = parse_qs(urlsplit(body["url"]).query)["start"][0]
    prefix, key, token = start.split("_", 2)
    assert prefix == "si" and key == body["id"] and key[12] == "7"
    assert len(token) == 22 and len(start) <= 64
    cookie = response.headers["set-cookie"]
    assert all(flag in cookie for flag in ("HttpOnly", "Secure", "SameSite=lax"))
    row = app.state.db.web_telegram_signins.find_one()
    secret = http.cookies.get(telegram_signin.COOKIE)
    assert token not in str(row) and secret not in str(row)
    assert secret not in body["url"]
    assert status(http, body["id"]).json()["state"] == "waiting"


def test_seeing_the_link_gives_no_access(mail):
    owner, other = browser(), browser()
    body = begin(owner)
    student("linked", telegram=777)
    confirm(body["id"], 777, "linked")
    begin(other)
    for response in (
        status(other, body["id"]),
        other.post(EMAIL, json={"id": body["id"]}),
        status(browser(), body["id"]),
    ):
        assert response.status_code == 410
        assert response.json()["code"] == "telegram_signin_expired"
    assert other.get("/api/me").status_code == 401


def test_a_linked_student_needs_the_email_code_too(mail):
    http = browser()
    key = begin(http)["id"]
    subject = student("linked", telegram=777)
    confirm(key, 777, "linked")
    assert status(http, key).json()["state"] == "confirmed"
    assert http.get("/api/me").status_code == 401
    assert prove(http, key, mail).json() == {"status": "ready", "telegram": "linked"}
    assert http.get("/api/me").json()["id"] == str(subject)
    body = mail[0][2]
    assert "new browser: " in body and " UTC" in body
    assert "Never share this code" in body
    assert status(http, key).status_code == 410


def test_expired_request_is_reported_and_unusable(mail):
    http = browser()
    key = begin(http)["id"]
    confirm(key, 777, "fresh")
    app.state.db.web_telegram_signins.update_one(
        {"_id": key}, {"$set": {"expires_at": now() - timedelta(seconds=1)}}
    )
    assert status(http, key).json()["state"] == "expired"
    assert http.post(EMAIL, json={"id": key}).status_code == 410
    assert not mail


@pytest.mark.parametrize(
    ("stored", "shown"),
    [("opened", "opened"), ("nickname", "opened"), ("refused", "refused")],
)
def test_nickname_is_not_given_out_or_used_before_confirmation(mail, stored, shown):
    http = browser()
    key = begin(http)["id"]
    app.state.db.web_telegram_signins.update_one(
        {"_id": key}, {"$set": {"state": stored, "nickname": "victim"}}
    )
    answer = status(http, key).json()
    assert answer["state"] == shown and "nickname" not in answer
    response = http.post(EMAIL, json={"id": key})
    assert response.json()["code"] == "telegram_signin_not_confirmed"
    assert not mail


def test_a_claimed_nickname_is_nothing_until_the_code_is_right(mail):
    http = browser()
    key = begin(http)["id"]
    subject = student("victim")
    confirm(key, 777, "victim")
    assert status(http, key).json()["nickname"] == "victim"
    attempt = http.post(EMAIL, json={"id": key}).json()["id"]
    assert mail[-1][0] == "victim" and "Telegram @sample" in mail[-1][2]
    wrong = "000000" if code_in(mail) != "000000" else "111111"
    for left in (4, 3, 2, 1, 0):
        refused = http.post("/api/email/verify", json={"id": attempt, "code": wrong})
        assert refused.json()["attempts_left"] == left
    spent = http.post("/api/email/verify", json={"id": attempt, "code": code_in(mail)})
    assert spent.json()["code"] == "email_code_expired"
    assert linked_to(subject) is None
    assert http.get("/api/me").status_code == 401


def test_signing_in_connects_nothing_until_the_student_says_so(mail):
    http, key, subject = signed_in(mail)
    assert http.get("/api/me").json()["id"] == str(subject)
    assert linked_to(subject) is None
    assert connect(http, key).json() == {"telegram": "linked"}
    assert linked_to(subject) == 777
    events = [e["action"] for e in app.state.db.security_events.find()]
    assert "auth.recovery.telegram_link" in events
    assert mail[-1][1] == "21ID: Telegram is being linked"
    assert connect(http, key).status_code == 410


def test_the_offer_belongs_to_the_session_that_signed_in(mail):
    http, key, subject = signed_in(mail)
    other = browser()
    for name, value in http.cookies.items():
        if name == telegram_signin.COOKIE:
            other.cookies.set(name, value)
    assert connect(other, key).status_code == 401
    assert connect(browser(), key).status_code == 410
    # Another session of the same student, even with the request cookie.
    app.state.db.web_telegram_signins.update_one(
        {"_id": key}, {"$set": {"session": "another-session"}}
    )
    assert connect(http, key).json()["code"] == "telegram_offer_expired"
    assert linked_to(subject) is None


def test_the_offer_expires(mail):
    http, key, subject = signed_in(mail)
    app.state.db.web_telegram_signins.update_one(
        {"_id": key}, {"$set": {"offer_until": now() - timedelta(seconds=1)}}
    )
    assert connect(http, key).status_code == 410
    assert linked_to(subject) is None


def test_no_offer_is_made_before_signing_in(mail):
    http = browser()
    key = begin(http)["id"]
    student("fresh")
    confirm(key, 777, "fresh")
    assert connect(http, key).status_code == 401


def test_new_student_gets_an_account_and_the_offer(mail):
    http = browser()
    key = begin(http)["id"]
    confirm(key, 777, "newone")
    pending = prove(http, key, mail).json()
    assert pending == {"status": "pending"}
    assert not app.state.db.user.find_one({"nickname": "newone"})
    job = app.state.db.web_onboarding.find_one()
    # The bot's worker verifies with School 21 and creates the account.
    subject = student("newone")
    app.state.db.web_onboarding.update_one(
        {"_id": job["_id"]}, {"$set": {"status": "ready", "subject": subject}}
    )
    ready = http.post("/api/email/status", json={"id": job["_id"]}).json()
    assert ready["telegram"] == "offer" and linked_to(subject) is None
    assert connect(http, key).json()["telegram"] == "linked"


@pytest.mark.parametrize(("held", "answer"), [(5, "other_linked"), (777, "linked")])
def test_account_that_has_telegram_gets_no_offer(mail, held, answer):
    http = browser()
    key = begin(http)["id"]
    subject = student("owner", telegram=held)
    confirm(key, 777, "owner")
    assert prove(http, key, mail).json() == {"status": "ready", "telegram": answer}
    assert connect(http, key).status_code == 410
    assert linked_to(subject) == held


def test_telegram_of_another_student_is_never_moved(mail):
    http, key, subject = signed_in(mail)
    holder = student("holder")
    app.state.db.user.update_one({"_id": holder}, {"$set": {"telegram_id": 777}})
    assert connect(http, key).json()["telegram"] == "not_linked"
    assert linked_to(holder) == 777 and linked_to(subject) is None


def test_no_link_when_command_line_access_cannot_be_ended(mail):
    http, key, subject = signed_in(mail)
    app.state.hydra = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        base_url="https://hydra",
    )
    assert connect(http, key).json()["telegram"] == "not_linked"
    assert linked_to(subject) is None


def test_a_link_opened_by_two_accounts_is_not_usable(mail):
    http = browser()
    key = begin(http)["id"]
    app.state.db.web_telegram_signins.update_one(
        {"_id": key}, {"$set": {"state": "taken"}}
    )
    assert status(http, key).json()["state"] == "taken"
    response = http.post(EMAIL, json={"id": key})
    assert response.json()["code"] == "telegram_signin_taken"
    assert not mail
    assert status(http, begin(http)["id"]).json()["state"] == "waiting"


@pytest.mark.parametrize("asked", [True, False])
def test_page_shows_the_username_only_and_whether_to_ask_first(mail, asked):
    http = browser()
    key = begin(http)["id"]
    confirm(key, 777, "fresh")
    app.state.db.web_telegram_signins.update_one(
        {"_id": key}, {"$set": {"telegram_username": None, "asked": asked}}
    )
    answer = status(http, key).json()
    assert answer["telegram_username"] is None and answer["asked"] is asked
    assert "telegram_name" not in answer


def test_a_browser_new_to_the_account_is_announced_once(mail):
    http, _, subject = signed_in(mail)
    [notice] = app.state.db.web_delivery_outbox.find()
    assert notice["kind"] == "signin_notice" and notice["subject"] == subject
    assert notice["ip"] and notice["device"] and notice["city"] is None
    app.state.redis = Redis()
    attempt = http.post("/api/email/start", json={"nickname": "fresh"}).json()["id"]
    http.post("/api/email/verify", json={"id": attempt, "code": code_in(mail)})
    assert app.state.db.web_delivery_outbox.count_documents({}) == 1


class Database:
    """A MaxMind reader that knows one address."""

    def get(self, ip):
        if ip != "93.184.216.34":
            return None
        return {
            "city": {"names": {"en": "Tashkent"}},
            "country": {"names": {"en": "Uzbekistan"}},
        }


@pytest.fixture
def geo(monkeypatch):
    geoip._reader.cache_clear()
    monkeypatch.setattr(geoip.maxminddb, "open_database", lambda path: Database())
    yield "city.mmdb"
    geoip._reader.cache_clear()


def from_address(address):
    return TestClient(
        app,
        base_url="https://test",
        headers={"X-21ID": "1"},
        client=(address, 1),
    )


@pytest.mark.parametrize(
    ("address", "place"),
    [("93.184.216.34", "Tashkent, Uzbekistan"), ("192.168.1.4", ""), ("8.8.8.8", "")],
)
def test_email_names_the_address_and_only_a_known_place(mail, geo, address, place):
    app.state.settings.geoip_database_path = geo
    http = from_address(address)
    key = begin(http)["id"]
    student("fresh")
    confirm(key, 777, "fresh")
    assert http.post(EMAIL, json={"id": key}).status_code == 200
    body = mail[-1][2]
    assert address in body
    assert ("Approximate place: Tashkent, Uzbekistan" in body) == bool(place)
    assert ("Approximate place" in body) == bool(place)


def test_a_broken_database_leaves_sign_in_working(mail, tmp_path):
    geoip._reader.cache_clear()
    broken = tmp_path / "broken.mmdb"
    broken.write_bytes(b"not a database")
    for path in (str(broken), str(tmp_path / "missing.mmdb")):
        app.state.settings.geoip_database_path = path
        http = from_address("93.184.216.34")
        assert http.post(START, json={}).status_code == 200
    assert app.state.db.web_telegram_signins.find_one()["place"] == ""
    geoip._reader.cache_clear()


def test_connected_telegram_keeps_a_budget_strangers_cannot_spend(mail):
    student("victim", telegram=777)
    app.state.redis.values["budget:web:email-send:victim"] = str(
        onboarding.SENDS_PER_NICKNAME
    )
    for telegram, expected in ((777, 200), (888, 429)):
        http = browser()
        key = begin(http)["id"]
        confirm(key, telegram, "victim")
        response = http.post(EMAIL, json={"id": key})
        assert response.status_code == expected, response.text
        app.state.redis.values.pop("email:victim", None)
    assert response.json()["code"] == "sign_in_budget_spent"
    # The separate budget is small and refuses in the same words.
    app.state.redis.values["budget:web:email-send-telegram:victim"] = str(
        onboarding.SENDS_PER_LINKED_TELEGRAM
    )
    app.state.redis.values = {
        k: v for k, v in app.state.redis.values.items() if k.startswith("budget:")
    }
    http = browser()
    key = begin(http)["id"]
    confirm(key, 777, "victim")
    assert http.post(EMAIL, json={"id": key}).json() == response.json()


def test_replies_do_not_tell_whether_an_account_exists_or_is_linked(mail):
    student("linked", telegram=777)
    student("elsewhere", telegram=5)
    student("unlinked")
    answers = []
    for nickname in ("linked", "elsewhere", "unlinked", "unknown"):
        app.state.redis = Redis()
        http = browser()
        key = begin(http)["id"]
        confirm(key, 777, nickname)
        state = status(http, key).json()
        sent = http.post(EMAIL, json={"id": key}).json()
        assert state["state"] == "confirmed"
        answers.append((sorted(state), sorted(sent)))
    assert all(answer == answers[0] for answer in answers)


def test_starts_are_limited_per_browser_and_per_address(mail):
    http = browser()
    for _ in range(telegram_signin.STARTS_PER_BROWSER):
        begin(http)
    refused = http.post(START, json={})
    assert refused.status_code == 429 and refused.json()["code"] == "rate_limited"
    for _ in range(
        telegram_signin.STARTS_PER_ADDRESS - telegram_signin.STARTS_PER_BROWSER - 1
    ):
        begin(browser())
    assert browser().post(START, json={}).status_code == 429


def test_a_new_start_cancels_the_earlier_request(mail):
    http = browser()
    first = begin(http)["id"]
    begin(http)
    assert status(http, first).status_code == 410


def test_request_names_the_app_and_refuses_a_stale_challenge(mail):
    app.state.settings.portal_client_id = "21id-portal"
    app.state.hydra = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: (
                httpx.Response(404)
                if "stale" in str(r.url)
                else httpx.Response(200, json={"client": {"client_name": "Rooms"}})
            )
        ),
        base_url="https://hydra",
    )
    http = browser()
    assert http.post(START, json={"challenge": "live"}).status_code == 200
    assert app.state.db.web_telegram_signins.find_one()["app"] == "Rooms"
    stale = http.post(START, json={"challenge": "stale"})
    assert stale.status_code == 410
    assert stale.json()["code"] == "login_request_expired"


def test_widget_no_longer_signs_in(client):  # noqa: F811
    from .test_login import signed

    assert client.post("/api/login", json=signed()).status_code == 422
    assert client.get("/api/me").status_code == 401


def test_sign_in_notes_what_was_there_for_this_was_not_me(mail):
    _, key, subject = signed_in(mail)
    row = app.state.db.web_telegram_signins.find_one({"_id": key})
    assert row["subject"] == subject and row["session"]
    assert row["had_telegram"] is None and row["signed_at"] <= now()


@pytest.mark.parametrize(
    ("held", "registered", "full"),
    [(777, False, True), (5, True, True), (5, False, False), (None, False, False)],
)
def test_who_may_undo_everything_is_decided_at_sign_in(mail, held, registered, full):
    http = browser()
    key = begin(http)["id"]
    student("owner", telegram=held)
    confirm(key, 777, "owner")
    app.state.db.web_telegram_signins.update_one(
        {"_id": key}, {"$set": {"registered": registered}}
    )
    assert prove(http, key, mail).status_code == 200
    row = app.state.db.web_telegram_signins.find_one({"_id": key})
    assert row["full"] is full


def test_a_passkey_remembers_the_session_that_added_it(client, monkeypatch):  # noqa: F811
    from web21 import hardware

    db = app.state.db
    uid = db.user.find_one()["_id"]
    db.auth_passkeys.insert_one({"_id": "older", "subject": str(uid)})

    def auth_api(state, path, **kwargs):
        db.auth_passkeys.insert_one({"_id": "added", "subject": str(uid)})
        return {}

    monkeypatch.setattr(hardware, "call", auth_api)
    monkeypatch.setattr(hardware, "binding", lambda request: "b")
    monkeypatch.setattr(hardware, "current", lambda request: (None, None, {"_id": uid}))
    request = type("R", (), {})()
    request.app = app
    request.state = type("S", (), {"device_id": "this-session"})()
    payload = hardware.Credential.model_construct(label="key")
    hardware.verify(
        "register",
        payload,
        request,
        type("Re", (), {"delete_cookie": lambda *a, **k: None})(),
    )
    assert (
        db.auth_passkeys.find_one({"_id": "added"})["portal_session"] == "this-session"
    )
    assert "portal_session" not in db.auth_passkeys.find_one({"_id": "older"})
