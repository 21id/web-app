"""End-to-end scenarios across web-api, auth-api, the bot, Hydra, Mongo and Redis.

Runs only inside the stack of `ops/e2e/compose.yaml`; see that file for the command.
The test plays the browser, the student's Telegram and a provider app's server.
"""

import base64
import hashlib
import hmac
import itertools
import json
import os
import secrets
import ssl
import time
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx
import pytest
from bson import ObjectId
from pymongo import MongoClient

if not os.environ.get("E2E_APP_ORIGIN"):
    pytest.skip("needs the ops/e2e stack", allow_module_level=True)

APP = os.environ["E2E_APP_ORIGIN"]
AUTH = os.environ["E2E_AUTH_ORIGIN"]
FAKE = os.environ["E2E_FAKE"]
BOT = os.environ["E2E_BOT"]
LANGS = ("en", "ru", "uz", "uz_new", "tg")
SEQUENCE = itertools.count(1)


def person(key, nickname, telegram_id, **extra):
    return {
        "_id": ObjectId(key * 24),
        "nickname": nickname,
        "telegram_id": telegram_id,
        "telegram_username": nickname + "_e2e",
        "is_verified": True,
        "campus": {
            "uuid": "00000000-0000-4000-8000-000000000001",
            "short_name": "Tashkent",
        },
        "wave_name": "24_01_TAS",
        "parallel": "Core program",
        "school_status": "ACTIVE",
        "communities": [],
        "language": "en",
        "search_enabled_at": datetime.now(UTC) - timedelta(days=1),
        **extra,
    }


ADMIN = person("a", "adminone", 7000001)
ALICE = person("b", "alice", 7000002)
BOB = person("c", "bobby", 7000003)
HIDDEN = person(
    "d", "carol", 7000004, search_enabled_at=datetime.now(UTC) + timedelta(days=6)
)


def eventually(check, timeout=30, message="condition not met"):
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        assert time.monotonic() < deadline, message
        time.sleep(0.3)


def client():
    return httpx.Client(
        verify=ssl.create_default_context(cafile=os.environ["E2E_CA"]),
        follow_redirects=False,
        timeout=30,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/140.0 e2e"},
    )


def call(http, method, path, expected=200, **kwargs):
    """A portal API call; waits out per-student throttles."""
    headers = {"X-21ID": "1", **kwargs.pop("headers", {})}
    for _ in range(5):
        response = http.request(method, urljoin(APP, path), headers=headers, **kwargs)
        if response.status_code != 429 or expected == 429:
            break
        time.sleep(1.1)
    assert response.status_code == expected, (path, response.status_code, response.text)
    return response.json() if response.content else None


def portal(user):
    """A browser signed in to the student portal through the Telegram widget."""
    token = os.environ["E2E_BOT_TOKEN"]
    fields = {
        "id": str(user["telegram_id"]),
        "first_name": f"E2E{next(SEQUENCE)}",
        "auth_date": str(int(time.time())),
    }
    data = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    fields["hash"] = hmac.new(
        hashlib.sha256(token.encode()).digest(), data.encode(), "sha256"
    ).hexdigest()
    http = client()
    assert call(http, "POST", "/api/login", json={"telegram": fields})["id"] == str(
        user["_id"]
    )
    return http


class Page(HTMLParser):
    """Hidden fields, checkboxes and the number shown on an auth-api page."""

    def __init__(self, html):
        super().__init__()
        self.hidden, self.checkboxes, self.number = {}, [], None
        self._in_number = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("type") == "hidden":
            self.hidden[attrs["name"]] = attrs.get("value", "")
        if tag == "input" and attrs.get("type") == "checkbox":
            self.checkboxes.append(attrs["value"])
        self._in_number = tag == "p" and "number" in attrs.get("class", "").split()

    def handle_data(self, data):
        if self._in_number and data.strip().isdigit():
            self.number = data.strip()
            self._in_number = False


def follow(http, response, stop=()):
    """Follow redirects until a page, or a redirect to one of `stop` prefixes."""
    for _ in range(20):
        if not response.is_redirect:
            return response
        url = urljoin(str(response.url), response.headers["location"])
        if url.startswith(tuple(stop) or ("\0",)):
            return response
        response = http.get(url)
    raise AssertionError("redirect loop")


# Telegram


def telegram_calls(chat_id):
    calls = httpx.get(FAKE + "/_calls").raise_for_status().json()
    return [c for c in calls if str(c["fields"].get("chat_id")) == str(chat_id)]


def buttons(entry):
    markup = entry["fields"].get("reply_markup") or {}
    return [b for row in markup.get("inline_keyboard", []) for b in row]


def find_button(chat_id, attempt_id, choice):
    wanted = f"aa:{attempt_id}:{choice}"
    return next(
        (
            entry
            for entry in telegram_calls(chat_id)
            if any(b.get("callback_data") == wanted for b in buttons(entry))
        ),
        None,
    )


def tap(user, entry, data):
    chat = user["telegram_id"]
    update = {
        "update_id": next(SEQUENCE),
        "callback_query": {
            "id": str(next(SEQUENCE)),
            "from": {"id": chat, "is_bot": False, "first_name": "E2E"},
            "chat_instance": "e2e",
            "data": data,
            "message": {
                "message_id": entry["message_id"],
                "date": int(time.time()),
                "chat": {"id": chat, "type": "private"},
                "text": "request",
            },
        },
    }
    httpx.post(
        BOT + "/telegram/webhook",
        json=update,
        headers={"X-Telegram-Bot-Api-Secret-Token": os.environ["E2E_WEBHOOK_SECRET"]},
    ).raise_for_status()


# OAuth


class Flow:
    """One authorization code request with PKCE from one browser."""

    def __init__(self, app, scopes):
        self.app, self.http = app, client()
        self.verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(self.verifier.encode()).digest()
        ).rstrip(b"=")
        query = urlencode(
            {
                "client_id": app["id"],
                "response_type": "code",
                "redirect_uri": app["redirect_uri"],
                "scope": " ".join(scopes),
                "state": secrets.token_urlsafe(16),
                "code_challenge": challenge.decode(),
                "code_challenge_method": "S256",
            }
        )
        response = follow(self.http, self.http.get(f"{AUTH}/oauth2/auth?{query}"))
        assert response.status_code == 200, response.text
        self.login_page = Page(response.text)

    def submit(self, nickname):
        """Enter a nickname; lands on the attempt page."""
        response = follow(
            self.http,
            self.http.post(
                APP + "/auth/login", data={**self.login_page.hidden, "login": nickname}
            ),
        )
        assert response.status_code == 200, response.text
        self.attempt_url = str(response.url)
        self.attempt_id = self.attempt_url.rsplit("/", 1)[1]
        self.page = Page(response.text)
        assert self.page.number
        return self

    def start(self, user):
        """Enter the student's nickname and wait for the bot's request."""
        self.submit(user["nickname"])
        self.message = eventually(
            lambda: find_button(user["telegram_id"], self.attempt_id, self.page.number),
            message="the bot sent no sign-in request",
        )
        return self

    def status(self):
        return (
            self.http.get(f"{APP}/auth/v1/attempts/{self.attempt_id}")
            .raise_for_status()
            .json()["status"]
        )

    def tap(self, user, choice):
        tap(user, self.message, f"aa:{self.attempt_id}:{choice}")

    def complete(self):
        """Finish an approved attempt; stops at the consent page or the app."""
        eventually(lambda: self.status() == "approved", message="sign-in not approved")
        response = self.http.post(
            f"{APP}/auth/login/attempt/{self.attempt_id}/complete",
            data=self.page.hidden,
        )
        return follow(self.http, response, stop=[self.app["redirect_uri"]])

    def ended(self):
        """Where the attempt page sends the browser once the sign-in is over."""
        return follow(
            self.http,
            self.http.get(self.attempt_url),
            stop=[self.app["redirect_uri"]],
        )

    def consent(self, response, choose=()):
        assert response.status_code == 200, response.text
        page = Page(response.text)
        assert "consent_challenge" in page.hidden, "expected the consent page"
        assert set(choose) <= set(page.checkboxes), page.checkboxes
        response = self.http.post(
            APP + "/auth/consent",
            data={**page.hidden, "action": "accept", "scope": list(choose)},
        )
        return follow(self.http, response, stop=[self.app["redirect_uri"]])

    def tokens(self, response):
        assert response.is_redirect, response.text
        location = response.headers["location"]
        assert location.startswith(self.app["redirect_uri"])
        code = parse_qs(urlsplit(location).query)["code"][0]
        return (
            self.http.post(
                AUTH + "/oauth2/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": self.app["id"],
                    "redirect_uri": self.app["redirect_uri"],
                    "code": code,
                    "code_verifier": self.verifier,
                },
            )
            .raise_for_status()
            .json()
        )


def sign_in_with_consent(app, user, scopes, choose):
    flow = Flow(app, scopes).start(user)
    flow.tap(user, flow.page.number)
    return flow.tokens(flow.consent(flow.complete(), choose))


def userinfo(token):
    with client() as http:
        return http.get(
            AUTH + "/userinfo", headers={"Authorization": "Bearer " + token}
        )


# Fixtures


@pytest.fixture(scope="module")
def db():
    mongo = MongoClient(os.environ["E2E_MONGO_URI"], tz_aware=True)
    database = mongo["21id"]
    for user in (ADMIN, ALICE, BOB, HIDDEN):
        database.user.replace_one({"_id": user["_id"]}, user, upsert=True)
    yield database
    mongo.close()


@pytest.fixture(scope="module")
def admin(db):
    return portal(ADMIN)


@pytest.fixture(scope="module")
def locked():
    with client() as http:
        rows = http.get(APP + "/auth/scopes").raise_for_status().json()
    return [row["id"] for row in rows if row["locked"]]


def register(owner, admin, name, scopes):
    """Register an app in the portal and approve it as the administrator."""
    domain = f"{name}.e2e.test"
    body = {
        "name": name,
        "description": "Synthetic e2e app",
        "url": f"https://{domain}/",
        "domain": domain,
        "redirect_uri": f"https://{domain}/callback",
        "privacy_url": f"https://{domain}/privacy",
        "tos_url": f"https://{domain}/terms",
        "scopes": scopes,
        "scope_reasons": {
            s: "Needed by the e2e test"
            for s in scopes
            if s not in {"openid", "profile", "offline_access"}
        },
    }
    app = call(owner, "POST", "/api/apps", json=body)
    path = f"/api/admin/apps/{app['id']}"
    seen = call(admin, "GET", path + "?scope=global")["revision"]
    call(admin, "POST", path + "/approve", 409, json={"revision": "stale"})
    call(admin, "POST", path + "/approve", json={"revision": seen})
    return {"id": app["id"], "redirect_uri": body["redirect_uri"]}


@pytest.fixture(scope="module")
def rooms(admin, locked):
    """A provider app with one approved action, a live and a test API key."""
    owner = portal(BOB)
    app = register(owner, admin, "rooms", sorted({*locked, "openid", "profile"}))
    action = call(
        owner,
        "POST",
        f"/api/apps/{app['id']}/actions",
        201,
        json={
            "slug": "rooms",
            "name": "book",
            "titles": {lang: "Book a room" for lang in LANGS},
            "descriptions": {lang: "Book a room for you" for lang in LANGS},
            "sensitive": True,
        },
    )
    call(
        owner,
        "PATCH",
        f"/api/apps/{app['id']}/actions/{action['id']}",
        json={"submit": True},
    )
    queue = call(admin, "GET", "/api/admin/app-actions?status=pending")["items"]
    seen = next(row["revision"] for row in queue if row["id"] == action["id"])
    decision = f"/api/admin/app-actions/{action['id']}"
    body = {"decision": "approve", "reason": ""}
    call(admin, "POST", decision, 409, json={**body, "revision": "stale"})
    call(admin, "POST", decision, json={**body, "revision": seen})
    keys = {
        mode: call(
            owner, "POST", f"/api/apps/{app['id']}/keys", 201, json={"mode": mode}
        )["key"]
        for mode in ("live", "test")
    }
    return {"scope": action["id"], "app": app, **keys}


@pytest.fixture(scope="module")
def consumer(admin, locked, rooms):
    owner = portal(ALICE)
    scopes = sorted(
        {*locked, "openid", "profile", "email", "messages:send", rooms["scope"]}
    )
    return {**register(owner, admin, "planner", scopes), "owner": owner}


def introspect(rooms, token, key=None, expected=200):
    with client() as http:
        response = http.post(
            APP + "/api/v1/actions/introspect",
            headers={"Authorization": "Bearer " + (key or rooms["live"])},
            json={"token": token},
        )
    assert response.status_code == expected, response.text
    return response.json()


# Scenarios


def test_sign_in_consent_token_userinfo(consumer, locked):
    scopes = sorted({*locked, "openid", "profile", "messages:send"})
    tokens = sign_in_with_consent(consumer, ALICE, scopes, choose=())
    info = userinfo(tokens["access_token"])
    assert info.status_code == 200, info.text
    assert info.json()["sub"] == str(ALICE["_id"])
    assert info.json()["login"] == ALICE["nickname"]
    assert "email" not in info.json()
    assert userinfo("not-a-token").status_code == 401


def test_chat_consent(consumer, locked):
    scopes = sorted({*locked, "openid", "profile", "email"})
    flow = Flow(consumer, scopes).start(BOB)
    flow.tap(BOB, flow.page.number)
    flow.message = eventually(
        lambda: find_button(BOB["telegram_id"], flow.attempt_id, "a"),
        message="no consent question in Telegram",
    )
    assert flow.status() == "pending"
    flow.tap(BOB, "a")
    # The answer given in Telegram replaces the consent page.
    tokens = flow.tokens(flow.complete())
    assert userinfo(tokens["access_token"]).json()["sub"] == str(BOB["_id"])


def test_sign_in_denials(consumer, locked):
    scopes = sorted({*locked, "openid", "profile"})
    wrong = Flow(consumer, scopes).start(ADMIN)
    number = next(
        b["callback_data"].rsplit(":", 1)[1]
        for b in buttons(wrong.message)
        if b["callback_data"].rsplit(":", 1)[1] not in {wrong.page.number, "x"}
    )
    wrong.tap(ADMIN, number)
    eventually(lambda: wrong.status() not in {"pending", "approved"})

    not_me = Flow(consumer, scopes).start(HIDDEN)
    # Someone else's Telegram cannot answer for the student.
    tap(BOB, not_me.message, f"aa:{not_me.attempt_id}:{not_me.page.number}")
    time.sleep(2)
    assert not_me.status() == "pending"
    not_me.tap(HIDDEN, "x")
    eventually(lambda: not_me.status() not in {"pending", "approved"})


def test_declined_in_telegram(consumer, locked):
    scopes = sorted({*locked, "openid", "profile", "email"})
    flow = Flow(consumer, scopes).start(BOB)
    flow.tap(BOB, flow.page.number)
    flow.message = eventually(
        lambda: find_button(BOB["telegram_id"], flow.attempt_id, "d"),
        message="no consent question in Telegram",
    )
    flow.tap(BOB, "d")
    eventually(lambda: flow.status() == "failed")
    # Straight back to the app: no consent page after "Don't allow".
    response = flow.ended()
    assert response.is_redirect, response.text
    location = response.headers["location"]
    assert location.startswith(consumer["redirect_uri"]), location
    assert parse_qs(urlsplit(location).query)["error"] == ["access_denied"]


def test_unknown_nickname_gets_a_decoy(consumer, locked):
    def asked():
        calls = httpx.get(FAKE + "/_calls").raise_for_status().json()
        return sum("aa:" in json.dumps(c["fields"]) for c in calls)

    before = asked()
    flow = Flow(consumer, sorted({*locked, "openid", "profile"})).submit("nobody")
    time.sleep(3)
    assert flow.status() == "pending"
    assert asked() == before


def qr_sign_in(consumer, locked, approve):
    cv2 = pytest.importorskip("cv2")
    numpy = pytest.importorskip("numpy")
    flow = Flow(consumer, sorted({*locked, "openid", "profile"}))
    form = {
        "csrf_token": flow.login_page.hidden["csrf_token"],
        "challenge": flow.login_page.hidden["login_challenge"],
    }
    issued = flow.http.post(APP + "/auth/qr/issue", data=form).raise_for_status().json()
    png = base64.b64decode(issued["image"].split(",", 1)[1])
    image = cv2.imdecode(numpy.frombuffer(png, numpy.uint8), cv2.IMREAD_GRAYSCALE)
    image = cv2.copyMakeBorder(image, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
    link = cv2.QRCodeDetector().detectAndDecode(image)[0]
    assert link.startswith(APP + "/scan#"), "QR code not readable"
    token = link.split("#", 1)[1]
    phone = portal(ALICE)
    assert call(phone, "POST", "/api/qr/preview", json={"token": token})["name"]
    decision = {"token": token, "approve": approve}
    call(phone, "POST", "/api/qr/decision", json=decision)
    # A decision is single use.
    call(phone, "POST", "/api/qr/decision", 409, json=decision)
    poll = {"csrf_token": form["csrf_token"], "poll": issued["poll"]}
    return flow, flow.http.post(
        APP + "/auth/qr/poll", data=poll
    ).raise_for_status().json()


def test_qr_approval(consumer, locked):
    flow, result = qr_sign_in(consumer, locked, approve=True)
    assert result["status"] == "approved"
    response = follow(
        flow.http, flow.http.get(result["redirect"]), stop=[consumer["redirect_uri"]]
    )
    tokens = flow.tokens(flow.consent(response))
    assert userinfo(tokens["access_token"]).json()["sub"] == str(ALICE["_id"])


def test_qr_denied(consumer, locked):
    _, result = qr_sign_in(consumer, locked, approve=False)
    assert result == {"status": "denied"}


def test_admin_status_sync(admin, db):
    httpx.post(
        FAKE + "/_students",
        json={
            "login": BOB["nickname"],
            "className": "25_09_TAS",
            "parallelName": "Core program",
            "expValue": 100,
            "level": 1,
            "expToNextLevel": 100,
            "status": "FROZEN",
            "campus": {"id": BOB["campus"]["uuid"], "shortName": "Tashkent"},
        },
    ).raise_for_status()
    path = f"/api/admin/students/{BOB['_id']}/sync"
    body = {"reason": "e2e status check"}
    call(portal(ALICE), "POST", path, 403, json=body)
    job = call(admin, "POST", path, 202, json=body)["job_id"]

    def finished():
        row = call(admin, "GET", f"/api/admin/sync-jobs/{job}")
        return row if row["status"] in {"done", "failed"} else None

    assert eventually(finished, timeout=60)["status"] == "done"
    user = db.user.find_one({"_id": BOB["_id"]})
    assert (user["wave_name"], user["school_status"]) == ("25_09_TAS", "FROZEN")


def test_search_visibility(db):
    with client() as anonymous:
        assert anonymous.get(APP + "/api/directory?q=alice").status_code == 401
    viewer = portal(BOB)

    def found(nickname):
        page = call(viewer, "GET", f"/api/directory?q={nickname}")
        return [row["nickname"] for row in page["items"]]

    assert found(ALICE["nickname"]) == [ALICE["nickname"]]
    assert found(HIDDEN["nickname"]) == []
    call(viewer, "GET", f"/api/students/{HIDDEN['nickname']}", 404)
    card = call(viewer, "GET", f"/api/students/{ALICE['nickname']}")
    assert card["contacts"]["telegram"]
    assert not card["contacts"]["phone"] and not card["name"]


def test_admin_api_is_closed_to_students():
    call(portal(ALICE), "GET", "/api/admin/students", 403)
    with client() as anonymous:
        assert anonymous.get(APP + "/api/admin/students").status_code == 401


def test_delegated_message(admin, consumer, locked):
    owner = consumer["owner"]
    template = call(
        owner,
        "POST",
        f"/api/apps/{consumer['id']}/notification-templates",
        json={
            "text": "Study session in {{room}}",
            "fields": {"room": {"type": "string"}},
        },
    )
    decision = f"/api/admin/notification-templates/{template['id']}/approve"
    call(admin, "POST", decision, 409, json={"revision": "stale"})
    call(admin, "POST", decision, json={"revision": template["revision"]})
    scopes = sorted({*locked, "openid", "profile", "messages:send"})
    allowed = sign_in_with_consent(consumer, ALICE, scopes, choose=["messages:send"])
    denied = sign_in_with_consent(consumer, ALICE, scopes, choose=())
    body = {
        "template_id": template["id"],
        "recipient": BOB["nickname"],
        "values": {"room": "Mars"},
        "idempotency_key": "11111111-1111-4111-8111-111111111111",
    }

    def send(token, expected):
        with client() as http:
            response = http.post(
                APP + "/api/v1/messages",
                headers={"Authorization": "Bearer " + token},
                json=body,
            )
        assert response.status_code == expected, response.text
        return response.json()

    send(denied["access_token"], 403)
    first = send(allowed["access_token"], 202)
    assert send(allowed["access_token"], 202)["id"] == first["id"]

    def delivered():
        return [
            c
            for c in telegram_calls(BOB["telegram_id"])
            if "Study session in Mars" in json.dumps(c["fields"])
        ]

    eventually(delivered, timeout=60, message="message not delivered")
    time.sleep(3)
    assert len(delivered()) == 1


def test_cross_app_room_booking(consumer, rooms, locked):
    scopes = sorted({*locked, "openid", "profile", rooms["scope"]})
    granted = sign_in_with_consent(consumer, ALICE, scopes, choose=[rooms["scope"]])
    result = introspect(rooms, granted["access_token"])
    assert result["active"] is True
    assert result["sandbox"] is False
    # A test key sees nothing of a real student.
    assert introspect(rooms, granted["access_token"], key=rooms["test"]) == {
        "active": False
    }

    path = f"/api/apps/{consumer['id']}/test-token"
    sandbox = call(consumer["owner"], "POST", path)["token"]
    assert introspect(rooms, sandbox) == {"active": False}
    assert introspect(rooms, sandbox, key=rooms["test"])["sandbox"] is True
    assert result["sub"] == str(ALICE["_id"])
    assert result["client_id"] == consumer["id"]
    assert result["scopes"] == [rooms["scope"]]

    # Actions are unchecked by default; leaving it so gives the provider nothing.
    declined = sign_in_with_consent(consumer, ALICE, scopes, choose=())
    assert introspect(rooms, declined["access_token"]) == {"active": False}
    assert introspect(rooms, "not-a-token") == {"active": False}
    introspect(rooms, granted["access_token"], key="21key_wrong", expected=401)
