"""Proof of presence: a guest without an account at a 21ID screen. Synthetic only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import cv2
import numpy as np
import pytest

from web21 import device_views, presence
from web21.main import app
from web21.sessions import now

from .real_mongo import client as client
from .real_mongo import memory_client as memory_client
from .real_mongo import real
from .test_mini_apps import RUNTIME
from .test_terminals import open_
from .test_terminals import world as world

CODE = "/api/terminal-login/"


def redeem(world, app_id, code, clear=True):
    if clear:
        app.state.redis.values.clear()
    app.state.settings.mini_runtime_token = "runtime-secret"
    return world.client.post(
        "/api/internal/mini/call",
        json={
            "app_id": app_id,
            "session": None,
            "api": "screens",
            "method": "redeem",
            "params": {"code": code},
        },
        headers=RUNTIME,
    )


def refused(response):
    return (response.status_code, response.json()["code"]) == (410, "code_expired")


def age(world, seconds):
    """Let the codes of every screen grow older."""
    for row in world.db.terminal_logins.find():
        items = [
            {**item, "until": item["until"] - timedelta(seconds=seconds)}
            for item in row.get("presence", [])
        ]
        world.db.terminal_logins.update_one(
            {"_id": row["_id"]}, {"$set": {"presence": items}}
        )


def shown(data):
    """The code a person reads beside the QR."""
    return next(
        n["text"].partition(": ")[2]
        for n, _ in device_views.walk(data["view"])
        if n["type"] == "TextBlock" and "Guest" in n["text"]
    )


def test_a_guest_proves_presence_once_and_the_student_still_signs_in(world):
    app_id, screen = world.ready(doors=True)
    code = screen.qr_code()
    answer = redeem(world, app_id, f"https://app.21id.uz/terminal-login#{code}")
    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "screen": {
            "id": screen.id,
            "kind": "panel-480",
            "name": "Hall",
            "campus": "TAS",
            "location": "",
            "config": {},
            "door": True,
        }
    }
    assert refused(redeem(world, app_id, code))
    # Nobody was signed in by it, and the same picture still signs the student in.
    assert screen.view()["session"] is None
    assert not world.db.terminal_sessions.count_documents({})
    assert world.client.post(CODE + "preview", json={"code": code}).is_success
    assert world.client.post(CODE + "approve", json={"code": code}).is_success
    assert screen.view()["session"]["nickname"] == "student"
    event = world.db.security_events.find_one({"action": "terminal.presence"})
    assert event["meta"] == {"terminal": screen.id, "app_id": app_id}


def test_a_student_signing_in_is_not_disturbed(world):
    app_id, screen = world.ready()
    code = screen.qr_code()
    assert world.client.post(CODE + "preview", json={"code": code}).is_success
    assert redeem(world, app_id, code).status_code == 200
    assert world.client.post(CODE + "approve", json={"code": code}).is_success
    assert screen.view()["session"]["nickname"] == "student"


def test_the_typed_code_works_however_it_is_written(world):
    app_id, screen = world.ready()
    screen.view()
    code = shown(screen.view("21id.signin.qr"))
    assert redeem(world, app_id, f" {code.lower().replace('-', ' ')} ").is_success


def test_a_photo_stops_working(world):
    app_id, screen = world.ready()
    old = screen.qr_code()
    age(world, 65)
    fresh = screen.read_qr(screen.view())
    assert fresh != old and fresh.split(".")[0] == old.split(".")[0]
    # Shown a moment ago: still good. After ninety seconds: not.
    age(world, 26)
    assert refused(redeem(world, app_id, old))
    assert redeem(world, app_id, fresh).is_success
    # The older picture still signs a student in until the sign-in itself ends.
    assert world.client.post(CODE + "preview", json={"code": old}).is_success


def test_a_used_code_is_replaced_on_the_screen(world):
    app_id, screen = world.ready()
    first = screen.qr_code()
    assert redeem(world, app_id, first).is_success
    second = screen.read_qr(screen.view())
    assert second != first and redeem(world, app_id, second).is_success


@pytest.mark.parametrize("event", ["21id.home", "21id.signin.qr"])
def test_a_code_ends_when_the_screen_leaves_it(world, event):
    app_id, screen = world.ready()
    code = screen.qr_code()
    screen.view("21id.home")
    if event != "21id.home":
        screen.view(event)
    assert refused(redeem(world, app_id, code))


def test_a_blocked_screen_proves_nothing(world):
    app_id, screen = world.ready()
    code = screen.qr_code()
    assert world.client.post(f"/api/admin/terminals/{screen.id}/revoke").is_success
    assert refused(redeem(world, app_id, code))


def test_another_app_learns_nothing_and_does_not_use_it_up(world):
    app_id, screen = world.ready()
    other = world.hosted(name="Other", slug="other")
    code = screen.qr_code()
    assert refused(redeem(world, other, code))
    assert redeem(world, app_id, code).is_success


def test_the_two_codes_of_a_qr_are_not_interchangeable(world):
    app_id, screen = world.ready()
    signin, guest = screen.qr_code().split(".")
    for wrong in (signin, signin[:8], "", "." * 500, guest[:-1], guest + "2"):
        assert refused(redeem(world, app_id, wrong)), wrong
    response = world.client.post(CODE + "approve", json={"code": guest})
    assert response.status_code == 422
    forged = f"{'x' * 43}.{guest}"
    assert world.client.post(CODE + "approve", json={"code": forged}).status_code == 410
    assert redeem(world, app_id, guest).is_success


def test_guessing_is_limited_per_app(world):
    app_id, screen = world.ready()
    code = screen.qr_code()
    app.state.redis.values.clear()
    app.state.redis.values[f"budget:web:screen-redeem:{app_id}"] = (
        presence.TRIES_PER_MINUTE
    )
    response = redeem(world, app_id, code, clear=False)
    assert (response.status_code, response.json()["code"]) == (429, "rate_limited")
    assert response.json()["retry_after"] == 60


def test_only_the_host_may_ask(world):
    app_id, screen = world.ready()
    app.state.settings.mini_runtime_token = "runtime-secret"
    body = {
        "app_id": app_id,
        "api": "screens",
        "method": "redeem",
        "params": {"code": screen.qr_code()},
    }
    path = "/api/internal/mini/call"
    assert world.client.post(path, json=body).status_code == 401


def test_the_registration_qr_proves_presence_too(world):
    app_id, screen = world.ready()
    assert redeem(world, app_id, screen.qr_code("21id.register")).is_success


def test_codes_are_stored_only_as_hashes_in_the_sign_in(world):
    _, screen = world.ready()
    guest = screen.qr_code().split(".")[1]
    [record] = world.db.terminal_logins.find()
    assert guest not in repr(record)
    assert record["presence"][0]["until"] <= now() + presence.LIFETIME


def test_the_panel_picture_stays_readable(world):
    """The panel asks for 192 pixels; the longer address must survive that."""
    _, screen = world.ready()
    open_(screen, world.db.web_apps.find_one()["_id"])
    for _ in range(5):
        screen.view("21id.home")
        data = screen.view("21id.signin.qr")
        url = next(
            n["url"] for n, _ in device_views.walk(data["view"]) if n["type"] == "Image"
        )
        picture = screen.http.get(url + "?w=192", headers=screen.headers())
        pixels = cv2.imdecode(np.frombuffer(picture.content, np.uint8), 0)
        pixels = cv2.resize(pixels, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST)
        text = cv2.QRCodeDetectorAruco().detectAndDecode(pixels)[0]
        assert text.endswith("." + shown(data).replace("-", ""))


@real
def test_two_phones_with_one_code_at_the_same_moment(world):
    app_id, screen = world.ready()
    code = screen.qr_code()
    with ThreadPoolExecutor(6) as pool:
        codes = list(
            pool.map(
                lambda _: redeem(world, app_id, code, clear=False).status_code,
                range(6),
            )
        )
    assert codes.count(200) == 1 and codes.count(410) == 5
