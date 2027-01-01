"""21ID Screen: terminals, device apps and sign-in at a screen. Synthetic only."""

import base64
import copy
import io
import json
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import cv2
import httpx
import numpy as np
import pytest
from bson import ObjectId
from PIL import Image

from web21 import device_apps, device_views, face, mini_launch, terminals
from web21.main import app
from web21.sessions import now

from .test_api import client as client
from .test_login import signed
from .test_mini_apps import RUNTIME, FakeRedis, seed


def test_a_revoked_screen_cannot_fetch_the_token_it_was_promised(client):
    world = World(client)
    world.sign_in()
    made = client.post(
        "/api/admin/terminals",
        json={"kind": "panel-480", "name": "Hall", "campus": "TAS"},
    ).json()["id"]
    shown = client.post(
        "/api/terminal/pair", json={"kind": "panel-480", "firmware": "1"}
    ).json()
    path = f"/api/admin/terminals/{made}"
    assert client.post(f"{path}/pair", json={"code": shown["code"]}).is_success
    assert client.post(f"{path}/revoke").is_success
    poll = client.post("/api/terminal/pair/poll", json={"pairing": shown["pairing"]})
    assert poll.status_code == 410
    assert world.db.terminals.find_one({"_id": made})["status"] == "revoked"


EXAMPLES = Path(device_views.__file__).parent / "device_view_examples"
PUBLIC_VIEW = {
    "type": "AdaptiveCard",
    "version": "1.5",
    "body": [{"type": "TextBlock", "text": "Rooms"}],
    "actions": [{"type": "Action.Execute", "title": "Book", "verb": "book"}],
}


class Redis(FakeRedis):
    def rpush(self, key, value):
        self.values.setdefault(key, []).append(value)
        return len(self.values[key])

    def lrange(self, key, start, end):
        return self.values.get(key, [])[start : end + 1]


class World:
    def __init__(self, client):
        self.client = client
        self.db = app.state.db
        self.me = self.db.user.find_one()["_id"]
        self.admin = ObjectId()
        app.state.redis = Redis()
        settings = app.state.settings
        settings.portal_origin = "https://app.21id.uz"
        settings.global_admin_ids = str(self.me)
        settings.mini_launch_private_key = seed()
        settings.mini_launch_previous_public_keys = ""
        settings.mini_issuer = "https://app.21id.uz"
        settings.mini_host_url = "http://host"
        settings.host_internal_token = "internal"
        settings.cli_client_id = "21id-cli"
        settings.docs_client_id = "21id-docs"
        self.calls = []
        self.answer = lambda body: {"view": PUBLIC_VIEW, "title": "Rooms"}
        app.state.device_http = httpx.Client(transport=httpx.MockTransport(self.host))
        app.state.hydra = httpx.Client(
            transport=httpx.MockTransport(self.hydra), base_url="https://hydra"
        )
        self.developer = self.me

    def host(self, request):
        sent = json.loads(request.content)
        self.calls.append(sent)
        if sent["method"] == "GET":
            buffer = io.BytesIO()
            Image.new("RGB", (900, 300), "red").save(buffer, "PNG")
            return httpx.Response(200, content=buffer.getvalue())
        answer = self.answer(json.loads(sent["body"]))
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    def hydra(self, request):
        if request.url.path == "/admin/oauth2/introspect":
            return httpx.Response(
                200,
                json={
                    "active": True,
                    "sub": str(self.developer),
                    "client_id": "21id-cli",
                    "scope": "openid apps:manage",
                    "token_use": "access_token",
                    "ext": {"auth_time": now().timestamp()},
                },
            )
        return httpx.Response(200, json=[])

    # Set-up

    def sign_in(self):
        assert self.client.post("/api/login", json=signed(True)).status_code == 200

    def hosted(self, name="Rooms", **mini):
        key = str(uuid4())
        self.db.web_apps.insert_one(
            {
                "_id": key,
                "name": name,
                "owner": self.me,
                "status": "approved",
                "release": {"version": 1},
                "mini": {
                    "source": "hosted",
                    "slug": "rooms",
                    "status": "approved",
                    "scopes": ["openid", "profile"],
                    **mini,
                },
            }
        )
        return key

    def submit(self, app_id, expect=201, **declaration):
        response = self.client.post(
            f"/api/v1/apps/{app_id}/device/releases",
            headers={"Authorization": "Bearer t"},
            json={"entry": "/api/device", "kinds": ["panel-480"], **declaration},
        )
        assert response.status_code == expect, response.text
        return response.json()

    def approve(self, app_id, number=1):
        response = self.client.post(
            f"/api/admin/device-releases/{app_id}/{number}/decision",
            json={"decision": "approve"},
        )
        assert response.status_code == 204, response.text

    def terminal(self, kind="panel-480", **place):
        response = self.client.post(
            "/api/admin/terminals",
            json={"kind": kind, "name": "Hall", "campus": "TAS", **place},
        )
        assert response.status_code == 201, response.text
        return Screen(self, response.json()["id"], kind)

    def assign(self, app_id, target, expect=204, release=1, config=None):
        response = self.client.put(
            "/api/admin/device-assignments",
            json={
                "app_id": app_id,
                "release": release,
                "config": config or {},
                **target,
            },
        )
        assert response.status_code == expect, response.text

    def ready(self, public=True, **declaration):
        """A signed-in admin, an approved app and a paired terminal showing it."""
        self.sign_in()
        app_id = self.hosted()
        self.submit(app_id, public=public, **declaration)
        self.approve(app_id)
        screen = self.terminal()
        screen.pair()
        self.assign(app_id, {"terminal_id": screen.id})
        return app_id, screen

    def age(self, seconds):
        """Let terminal sessions go `seconds` without a touch."""
        for row in self.db.terminal_sessions.find():
            self.db.terminal_sessions.update_one(
                {"_id": row["_id"]},
                {"$set": {"last_seen": row["last_seen"] - timedelta(seconds=seconds)}},
            )


class Screen:
    def __init__(self, world, key, kind):
        self.world, self.id, self.kind = world, key, kind
        self.token = self.beat = self.session = self.state = None
        self.http = world.client.__class__(app, base_url="https://test")

    def headers(self):
        values = {"Authorization": f"Bearer {self.token}"}
        if self.beat:
            values["X-Terminal-Beat"] = self.beat
        if self.session:
            values["X-Terminal-Session"] = self.session
        return values

    def pair(self):
        # Pairing is rate limited per address.
        self.world.db.terminal_pairings.delete_many({})
        app.state.redis.values.clear()
        started = self.http.post(
            "/api/terminal/pair", json={"kind": self.kind, "firmware": "1.0"}
        ).json()
        poll = {"pairing": started["pairing"]}
        assert (
            self.http.post("/api/terminal/pair/poll", json=poll).json()["status"]
            == "pending"
        )
        response = self.world.client.post(
            f"/api/admin/terminals/{self.id}/pair", json={"code": started["code"]}
        )
        assert response.status_code == 204, response.text
        paired = self.http.post("/api/terminal/pair/poll", json=poll).json()
        assert self.http.post("/api/terminal/pair/poll", json=poll).status_code == 410
        self.token, self.beat, self.session = paired["token"], None, None
        assert self.heartbeat().status_code == 200

    def heartbeat(self, beat=None):
        response = self.http.post(
            "/api/terminal/heartbeat",
            headers=self.headers(),
            json={"beat": self.beat or "" if beat is None else beat},
        )
        if response.status_code == 200:
            self.beat = response.json()["beat"]
        return response

    def view(self, event=None, values=None, **more):
        body = {"state": self.state, **more}
        if event:
            body |= {"event": event, "values": values or {}}
        response = self.http.post(
            "/api/terminal/view", headers=self.headers(), json=body
        )
        assert response.status_code == 200, response.text
        data = response.json()
        self.state = data["state"]
        device_views.validate(data["view"], system=True)
        if data["session"] is None:
            self.session = None
        elif "token" in data["session"]:
            self.session = data["session"]["token"]
        return data

    def read_qr(self, data):
        url = next(
            n["url"] for n, _ in device_views.walk(data["view"]) if n["type"] == "Image"
        )
        picture = self.http.get(url, headers=self.headers())
        pixels = cv2.imdecode(np.frombuffer(picture.content, np.uint8), 0)
        # OpenCV's older QRCodeDetector cannot read a few codes that phones and jsQR can.
        text = cv2.QRCodeDetectorAruco().detectAndDecode(pixels)[0]
        parts = urlsplit(text)
        assert parts.path == "/terminal-login"
        return parts.fragment

    def qr_code(self, event="21id.signin.qr"):
        self.view()
        return self.read_qr(self.view(event))

    def sign_in(self):
        code = self.qr_code()
        response = self.world.client.post(
            "/api/terminal-login/approve", json={"code": code}
        )
        assert response.status_code == 200, response.text
        data = self.view()
        assert data["session"]["nickname"] == "student"
        return data


@pytest.fixture
def world(client, monkeypatch):
    monkeypatch.setattr(terminals.mini_apps.developers, "catalog", lambda *a: {})
    return World(client)


def verbs(data):
    return [
        node["verb"]
        for node, _ in device_views.walk(data["view"])
        if node["type"] == "Action.Execute"
    ]


def open_(screen, app_id):
    screen.view()
    return screen.view("21id.open", {"app": app_id})


# Terminals


def test_revoked_and_cloned_tokens_stop_working(world):
    _, screen = world.ready()
    stolen = copy.copy(screen)
    assert stolen.heartbeat(beat="").status_code == 200
    # The real one now presents a beat the server no longer knows.
    assert screen.heartbeat().json()["code"] == "terminal_cloned"
    for holder in (screen, stolen):
        response = holder.http.post(
            "/api/terminal/view", headers=holder.headers(), json={}
        )
        assert response.json()["code"] == "terminal_cloned"
    screen.pair()
    assert screen.view()["title"] == "Hall"
    assert stolen.heartbeat().json()["code"] == "terminal_revoked"
    assert world.client.post(f"/api/admin/terminals/{screen.id}/revoke").is_success
    assert screen.heartbeat().json()["code"] == "terminal_revoked"


def test_the_heartbeat_tells_the_campus_time(world):
    _, screen = world.ready()
    assert screen.heartbeat().json()["offset_s"] == 5 * 3600
    world.db.terminals.update_one({}, {"$set": {"campus": "Nowhere"}})
    assert screen.heartbeat().json()["offset_s"] is None


def test_a_lost_heartbeat_answer_is_not_a_clone(world):
    _, screen = world.ready()
    old = screen.beat
    assert screen.heartbeat().status_code == 200
    for _ in range(2):
        assert screen.heartbeat(beat=old).status_code == 200


def test_a_token_alone_is_not_enough_without_a_beat(world):
    _, screen = world.ready()
    screen.beat = None
    response = screen.http.post("/api/terminal/view", headers=screen.headers(), json={})
    assert response.json()["code"] == "stale_beat"


def test_groups_by_campus_and_location(world):
    world.sign_in()
    app_id = world.hosted()
    world.submit(app_id)
    world.approve(app_id)
    hall = world.terminal(location="Floor 2")
    other = world.terminal(location="Floor 3")
    for screen in (hall, other):
        screen.pair()
    world.assign(app_id, {"campus": "TAS", "location": "Floor 2"})
    assert "21id.open" in verbs(hall.view())
    assert "21id.open" not in verbs(other.view())
    world.assign(app_id, {"campus": "TAS"})
    assert "21id.open" in verbs(other.view())


# Views


def test_the_examples_are_valid():
    files = list(EXAMPLES.glob("*.json"))
    assert len(files) == 5
    for path in files:
        device_views.validate(json.loads(path.read_text()), system=True)


def card(*body, **more):
    return {"type": "AdaptiveCard", "version": "1.5", "body": list(body), **more}


def nested(depth):
    node = {"type": "TextBlock", "text": "x"}
    for _ in range(depth):
        node = {"type": "Container", "items": [node]}
    return node


@pytest.mark.parametrize(
    "view",
    [
        card({"type": "Media", "sources": []}),
        card({"type": "TextBlock", "text": "x", "onclick": "alert(1)"}),
        card({"type": "Image", "url": "https://elsewhere.example/x.png"}),
        card({"type": "Image", "url": "//elsewhere.example/x.png"}),
        card(
            {
                "type": "ActionSet",
                "actions": [{"type": "Action.OpenUrl", "url": "https://x"}],
            }
        ),
        card(actions=[{"type": "Action.Execute", "verb": "21id.allow"}]),
        card(nested(8)),
        card(*[{"type": "TextBlock", "text": "x"}] * 31),
        {"type": "AdaptiveCard", "version": "2.0", "body": []},
    ],
)
def test_a_view_that_breaks_the_schema_is_refused(world, view):
    app_id, screen = world.ready()
    world.answer = lambda body: {"view": view}
    data = open_(screen, app_id)
    assert data["view"]["body"][0]["text"] == "This app is not answering properly."


@pytest.mark.parametrize(
    "failure",
    [
        "big",
        "slow",
        "status",
        "not json",
    ],
)
def test_an_oversized_or_slow_app_gets_a_friendly_screen(world, failure):
    app_id, screen = world.ready()

    def answer(body):
        if failure == "big":
            return {
                "view": card({"type": "TextBlock", "text": "x"}),
                "toast": "x" * 40000,
            }
        if failure == "slow":
            raise httpx.ReadTimeout("slow")
        if failure == "status":
            return httpx.Response(504)
        return httpx.Response(200, content=b"<html>")

    world.answer = answer
    data = open_(screen, app_id)
    assert data["view"]["body"][0]["text"] == "This app is not answering properly."
    assert "21id.home" in verbs(data)


def test_images_are_converted_by_21id(world):
    app_id, screen = world.ready()
    world.answer = lambda body: {"view": card({"type": "Image", "url": "/plan.png"})}
    url = open_(screen, app_id)["view"]["body"][0]["url"]
    assert url.startswith("/api/terminal/images/")
    picture = Image.open(
        io.BytesIO(screen.http.get(url, headers=screen.headers()).content)
    )
    assert picture.size == (480, 160)
    raw = screen.http.get(url + "?w=96&format=rgb565", headers=screen.headers())
    assert raw.headers["x-width"] == "96" and len(raw.content) == 96 * 32 * 2


# Identity


def claims(call):
    token = call["headers"]["x-21id-device"]
    head, payload, _ = token.split(".")
    return (
        json.loads(mini_launch.unb64(head)),
        json.loads(mini_launch.unb64(payload)),
        token,
    )


def test_the_app_gets_a_signed_device_identity_not_launch_data(world):
    app_id, screen = world.ready(
        config={"type": "object", "properties": {"room": {"type": "string"}}}
    )
    world.assign(app_id, {"terminal_id": screen.id}, config={"room": "101"})
    open_(screen, app_id)
    header, body, token = claims(world.calls[-1])
    assert header["typ"] == "21id-device+jwt"
    assert body["aud"] == app_id and body["user"] is None
    assert body["device"] == {
        "id": screen.id,
        "kind": "panel-480",
        "name": "Hall",
        "campus": "TAS",
        "location": "",
        "config": {"room": "101"},
    }
    assert "authorization" not in world.calls[-1]["headers"]
    # Neither kind of token passes for the other.
    assert (
        mini_launch.verify(
            app.state.settings, token, audience=app_id, at=now().timestamp()
        )
        is None
    )


def test_a_browser_cannot_send_its_own_device_to_21id(world):
    app_id, screen = world.ready()
    open_(screen, app_id)
    response = screen.http.post(
        "/api/terminal/view",
        headers=screen.headers() | {"X-21ID-Device": "forged"},
        json={"device": {"id": "somewhere else"}},
    )
    assert response.status_code == 422


# Sign-in


def test_qr_sign_in_opens_the_app_and_the_app_sees_the_student(world):
    app_id, screen = world.ready(public=False)
    data = open_(screen, app_id)
    assert verbs(data)[0] == "21id.signin.qr"
    code = screen.read_qr(screen.view("21id.signin.qr"))
    assert world.client.post(
        "/api/terminal-login/approve", json={"code": code}
    ).is_success
    # Consent first: the app has not been allowed yet.
    data = screen.view()
    assert verbs(data) == ["21id.allow", "21id.home"] and not world.calls
    data = screen.view("21id.allow", {"app": app_id})
    assert data["title"] == "Rooms"
    body = json.loads(world.calls[-1]["body"])
    assert body["user"]["nickname"] == "student"
    token = world.calls[-1]["headers"]["authorization"].removeprefix("Bearer ")
    assert token.startswith("21mini_")
    # The app learns that the token is a screen's, even when it arrives without the
    # screen's signature.
    app.state.settings.mini_runtime_token = "runtime-secret"
    me = world.client.post(
        "/api/internal/mini/call",
        json={"app_id": app_id, "session": token, "api": "21id", "method": "me"},
        headers=RUNTIME,
    )
    assert me.json().get("screen") is True, me.text


def test_a_registration_code_works_once_and_for_one_person(world):
    _, screen = world.ready()
    code = screen.qr_code("21id.register")
    assert (
        world.client.post("/api/terminal-login/preview", json={"code": code}).json()[
            "intent"
        ]
        == "register"
    )
    first = world.db.terminal_logins.find_one()["claimed_by"]
    assert first == world.me
    # Somebody else.
    world.db.terminal_logins.update_one({}, {"$set": {"claimed_by": ObjectId()}})
    for step in ("preview", "approve"):
        response = world.client.post(f"/api/terminal-login/{step}", json={"code": code})
        assert response.json()["code"] == "qr_used"
    world.db.terminal_logins.update_one({}, {"$set": {"claimed_by": first}})
    assert world.client.post(
        "/api/terminal-login/approve", json={"code": code}
    ).is_success
    assert screen.view()["session"]["nickname"] == "student"
    again = world.client.post("/api/terminal-login/approve", json={"code": code})
    assert again.status_code in (409, 410)


def test_a_terminal_session_reaches_no_portal_route(world):
    _, screen = world.ready()
    screen.sign_in()
    stranger = world.client.__class__(
        app, base_url="https://test", headers={"X-21ID": "1"}
    )
    credentials = {"Authorization": f"Bearer {screen.session}"}
    stranger.cookies.set("__Host-21id", screen.session)
    for method, path in (
        ("GET", "/api/me"),
        ("GET", "/api/me/sessions"),
        ("GET", "/api/admin/terminals"),
        ("POST", f"/api/admin/terminals/{screen.id}/revoke"),
        ("GET", "/api/me/deletion"),
        ("POST", "/api/me/deletion/code"),
    ):
        response = stranger.request(method, path, headers=credentials, json={})
        assert response.status_code in (401, 404, 405), (path, response.status_code)
    assert world.db.terminals.find_one()["status"] == "active"


def test_the_session_ends_by_itself_and_takes_the_app_session_with_it(world):
    app_id, screen = world.ready()
    screen.sign_in()
    screen.view("21id.open", {"app": app_id})
    screen.view("21id.allow", {"app": app_id})
    token = world.calls[-1]["headers"]["authorization"].split()[1]
    from web21 import mini_runtime

    row = world.db.web_apps.find_one()
    assert mini_runtime.resolve_session(app.state, row, token)[0]["_id"] == world.me
    # The terminal says nothing at all.
    world.age(61)
    with pytest.raises(mini_runtime.Problem):
        mini_runtime.resolve_session(app.state, row, token)
    ended = screen.http.post("/api/terminal/session/touch", headers=screen.headers())
    assert ended.json()["code"] == "session_ended"
    data = screen.view("book")
    assert data["session"] is None and data["toast"] == "Signed out"
    assert "21id.signin.qr" in verbs(data)


def test_refreshes_and_heartbeats_do_not_keep_a_session_alive(world):
    _, screen = world.ready()
    screen.sign_in()
    world.age(50)
    assert screen.view()["session"]["expires_in"] <= 10
    assert screen.heartbeat().json()["expires_in"] <= 10
    assert (
        screen.http.post(
            "/api/terminal/session/touch", headers=screen.headers()
        ).json()["expires_in"]
        >= 59
    )


def test_face_sign_in_takes_frames_and_keeps_none(world, monkeypatch):
    _, screen = world.ready()
    app.state.settings.face_enabled = True
    camera = world.client.post(f"/api/admin/terminals/{screen.id}/cameras").json()
    seen = []

    def check(state, terminal, frames, named=None):
        seen.append(len(frames))
        done = len(frames) >= 6
        return {
            "user_id": str(world.me) if done else None,
            "next_prompt": None if done else "left",
            "reasons": [],
        }

    monkeypatch.setattr(face, "check_terminal_face", check, raising=False)
    screen.view()
    idle = {"Authorization": f"Bearer {camera['token']}", "Content-Type": "image/jpeg"}
    # Nobody is signing in: the picture is turned away unread.
    assert screen.http.get("/api/terminal/frame", headers=idle).json() == {
        "status": "idle"
    }
    refused = screen.http.post(
        "/api/terminal/frame", headers=idle, content=b"\xff\xd8x"
    )
    assert refused.json() == {"status": "idle"} and seen == []
    assert not app.state.redis.values.get(terminals.frames_key({"_id": screen.id}))
    assert screen.view("21id.signin.face")["camera"] == {"prompt": "left"}
    assert screen.http.get("/api/terminal/frame", headers=idle).json() == {
        "status": "more",
        "prompt": "left",
    }
    frame = {
        "Authorization": f"Bearer {camera['token']}",
        "Content-Type": "image/jpeg",
    }
    answers = [
        screen.http.post(
            "/api/terminal/frame", headers=frame, content=b"\xff\xd8x"
        ).json()
        for _ in range(6)
    ]
    assert answers[-1] == {"status": "done"} and seen == [0, 3, 6]
    assert not app.state.redis.values.get(terminals.frames_key({"_id": screen.id}))
    assert screen.view()["session"]["nickname"] == "student"
    # A camera's token sends frames and nothing else.
    response = screen.http.post(
        "/api/terminal/view",
        headers={"Authorization": frame["Authorization"]},
        json={},
    )
    assert response.status_code == 401


def test_a_door_tells_the_app_only_who_it_may_let_in(world, monkeypatch):
    app_id, screen = world.ready(doors=True)
    app.state.settings.face_enabled = True
    camera = world.client.post(f"/api/admin/terminals/{screen.id}/cameras").json()
    head = {
        "Authorization": f"Bearer {camera['token']}",
        "Content-Type": "image/jpeg",
    }
    # The signed-in student is also the global administrator of these tests.
    app.state.settings.global_admin_ids = str(world.me)
    allowed = [{"nickname": "student"}]
    world.answer = lambda body: (
        {"people": allowed} if body["event"] == "21id.door.who" else {"ok": True}
    )
    monkeypatch.setattr(
        face,
        "check_terminal_face",
        lambda state, terminal, frames, named=None, approval=True: {
            # A door asks without an approval in Telegram: the room right decides.
            "user_id": str(world.me) if len(frames) >= 3 and not approval else None,
            "next_prompt": None if len(frames) >= 3 else "left",
            "reasons": [],
        },
    )

    def show():
        return [
            screen.http.post(
                "/api/terminal/door", headers=head, content=b"\xff\xd8x"
            ).json()["status"]
            for _ in range(3)
        ]

    def events():
        return [json.loads(c["body"]) for c in world.calls]

    # No consent for rooms: the app hears nothing.
    assert show() == ["more", "more", "failed"] and len(events()) == 1
    world.db.terminal_logins.delete_many({})
    world.db.web_profiles.update_one(
        {"_id": world.me}, {"$set": {"face_room_at": now()}}, upsert=True
    )
    assert show() == ["more", "more", "done"]
    who = {"sub": str(world.me), "nickname": "student"}
    # Only a marked app learns who is a global administrator.
    assert events()[-1]["user"] == who
    world.db.terminal_logins.delete_many({})
    world.db.web_apps.update_one({"_id": app_id}, {"$set": {"admin_role": True}})
    assert show() == ["more", "more", "done"]
    assert events()[-1]["user"] == who | {"global_admin": True}
    # Somebody the app did not name.
    world.db.terminal_logins.delete_many({})
    allowed[:] = [{"sub": str(ObjectId())}, {"nickname": "nobody"}]
    world.calls.clear()
    # An administrator still passes; anybody else does not.
    assert show()[-1] == "done"
    world.db.terminal_logins.delete_many({})
    app.state.settings.global_admin_ids = ""
    world.calls.clear()
    assert show()[-1] == "failed" and len(events()) == 1
    # A screen's token is no camera.
    response = screen.http.post(
        "/api/terminal/door",
        headers=screen.headers() | {"Content-Type": "image/jpeg"},
        content=b"\xff\xd8x",
    )
    assert response.status_code == 401


# Device releases


def test_mini_app_approval_does_not_approve_the_device_app(world):
    world.sign_in()
    app_id = world.hosted()
    world.submit(app_id)
    screen = world.terminal()
    assert world.db.web_apps.find_one()["mini"]["status"] == "approved"
    world.assign(app_id, {"terminal_id": screen.id}, expect=409)
    queue = world.client.get("/api/admin/review-queue").json()["items"]
    assert [item["kind"] for item in queue] == ["device"]
    before = world.db.web_apps.find_one()
    world.approve(app_id)
    assert world.db.web_apps.find_one() == before


def test_configuration_follows_the_schema_of_the_app(world):
    schema = {
        "type": "object",
        "required": ["rooms"],
        "additionalProperties": False,
        "properties": {"rooms": {"type": "array", "items": {"type": "string"}}},
    }
    world.sign_in()
    app_id = world.hosted()
    world.submit(app_id, config=schema)
    world.approve(app_id)
    target = {"terminal_id": world.terminal().id}
    for config in ({}, {"rooms": "101"}, {"rooms": [], "extra": 1}):
        world.assign(app_id, target, expect=422, config=config)
    world.assign(app_id, target, config={"rooms": ["101"]})
    world.submit(app_id, expect=422, config={"type": "string", "pattern": "(a+)+$"})


def test_a_screen_runs_the_version_that_was_approved(world):
    app_id, screen = world.ready()
    # A newer version is deployed; nobody has approved it for screens.
    world.db.web_apps.update_one({"_id": app_id}, {"$set": {"release.version": 2}})
    open_(screen, app_id)
    assert world.calls[-1]["version"] == 1


def test_a_release_needs_deployed_code(world):
    app_id = world.hosted()
    world.db.web_apps.update_one({"_id": app_id}, {"$unset": {"release": ""}})
    assert world.submit(app_id, expect=409)["code"] == "nothing_deployed"


def test_rollback_moves_terminals_to_an_approved_release(world):
    app_id, screen = world.ready()
    world.submit(app_id, public=True)
    world.approve(app_id, 2)
    world.assign(app_id, {"terminal_id": screen.id}, release=2)
    auth = {"Authorization": "Bearer t"}
    url = f"/api/v1/apps/{app_id}/device"
    moved = world.client.post(url + "/rollback", headers=auth, json={"version": 1})
    assert moved.json() == {"number": 1, "moved": 1}
    assert world.db.terminals.find_one()["app_configs"][app_id]["release"] == 1
    history = world.client.get(f"/api/apps/{app_id}/device").json()["history"]
    assert history[0]["action"] == "device.rollback"


def test_base64_pictures_that_are_not_pictures_become_words(world):
    app_id, screen = world.ready()
    data = "data:image/png;base64," + base64.b64encode(b"not a picture").decode()
    world.answer = lambda body: {
        "view": card({"type": "Image", "url": data, "altText": "Plan"})
    }
    assert open_(screen, app_id)["view"]["body"][0] == {
        "type": "TextBlock",
        "text": "Plan",
        "isSubtle": True,
    }


def test_replies_are_checked_before_use():
    with pytest.raises(ValueError):
        device_apps.Reply.model_validate({"view": {}, "navigate": "a b"})


def test_a_public_app_asks_for_sign_in_and_gets_the_student_back(world):
    app_id, screen = world.ready()

    def answer(body):
        if body.get("event") == "book" and not body["user"]:
            return {"navigate": "signin"}
        name = "room/3" if body["view"] == "home" else body["view"]
        return {"view": PUBLIC_VIEW, "navigate": name}

    world.answer = answer
    open_(screen, app_id)
    data = screen.view("book")
    assert verbs(data) == ["21id.signin.qr", "21id.home"]
    code = screen.read_qr(screen.view("21id.signin.qr"))
    assert world.client.post(
        "/api/terminal-login/approve", json={"code": code}
    ).is_success
    screen.view()
    screen.view("21id.allow", {"app": app_id})
    sent = json.loads(world.calls[-1]["body"])
    assert sent["view"] == "room/3" and sent["user"]["nickname"] == "student"


def test_a_resumable_tap_is_done_once_after_sign_in_and_never_a_door(world):
    app_id, screen = world.ready()

    def answer(body):
        if body.get("event") and not body["user"]:
            return {"navigate": "signin", "resume": True}
        return {"view": PUBLIC_VIEW, "navigate": "room/3", "title": "Room 3"}

    def events():
        return [json.loads(c["body"]).get("event") for c in world.calls]

    def sign_in():
        code = screen.read_qr(screen.view("21id.signin.qr"))
        approve = "/api/terminal-login/approve"
        assert world.client.post(approve, json={"code": code}).is_success
        screen.view()

    world.answer = answer
    open_(screen, app_id)
    screen.view("book")
    sign_in()
    data = screen.view("21id.allow", {"app": app_id})
    assert events()[-1] == "book" and events().count("book") == 2
    # The bar keeps the approved name; the app's own words go under it.
    assert data["title"] == "Rooms" and data["subtitle"] == "Room 3"
    screen.view()
    assert events().count("book") == 2

    screen.view("21id.signout")
    screen.session = None
    open_(screen, app_id)
    screen.view("open")
    sign_in()
    assert events().count("open") == 1
