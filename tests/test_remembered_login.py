"""Apps stay signed in for a month, so whatever ends a portal session ends that too."""

from datetime import timedelta
from urllib.parse import parse_qs

import httpx
import pytest

from web21 import account_deletion, sessions
from web21.main import app

from .test_account_sessions import account, email_sign_in
from .test_account_sessions import linked as linked
from .test_api import client as client
from .test_api import demo as demo
from .test_web_security import browser

LOGIN = "/admin/oauth2/auth/sessions/login"
CONSENT = "/admin/oauth2/auth/sessions/consent"
SID = "0f9f6f5e-0000-4000-8000-000000000000"


class Hydra:
    def __init__(self):
        self.ended = []
        self.status = 204

    def __call__(self, request):
        if request.method == "GET":
            return httpx.Response(200, json=[])
        if self.status == 204:
            query = parse_qs(request.url.query.decode())
            self.ended.append((request.url.path, {k: v[0] for k, v in query.items()}))
        return httpx.Response(self.status)


@pytest.fixture
def hydra(client, monkeypatch):  # noqa: F811
    fake = Hydra()
    monkeypatch.setattr(
        app.state,
        "hydra",
        httpx.Client(transport=httpx.MockTransport(fake), base_url="https://hydra"),
    )
    return fake


def app_session(nickname, via="oauth"):
    """What an app holds after a direct visit (oauth) or inside the portal (launch)."""
    app.state.db.mini_sessions.insert_one(
        {
            "user_id": account(nickname)["_id"],
            "app_id": "app",
            "via": via,
            "expires_at": sessions.now() + timedelta(hours=1),
        }
    )


def remember(who):
    """What auth-api leaves in the browser after an app sign-in."""
    # The cookie jar files a host without a dot under ".local".
    who.cookies.set("__Host-21id_login", SID, domain="test.local", path="/")


def remembered(who):
    return who.cookies.get("__Host-21id_login") == SID


def left():
    return {(row["user_id"], row["via"]) for row in app.state.db.mini_sessions.find({})}


def test_signing_out_ends_app_sign_ins_of_this_browser(linked, hydra):
    remember(linked)
    for nickname in ("student", "peer"):
        app_session(nickname)
    app_session("student", via="launch")
    assert linked.post("/api/logout").is_success
    assert hydra.ended == [(LOGIN, {"sid": SID})]
    assert not remembered(linked)
    assert left() == {(account("student")["_id"], "launch")}


def test_a_failed_sign_out_can_be_repeated(linked, hydra):
    remember(linked)
    hydra.status = 503
    failed = linked.post("/api/logout")
    assert (failed.status_code, failed.json()["code"]) == (502, "sessions_not_ended")
    assert remembered(linked)
    assert linked.get("/api/me").is_success
    hydra.status = 204
    assert linked.post("/api/logout").is_success
    assert linked.get("/api/me").status_code == 401


def test_end_all_sessions_ends_every_app_sign_in(linked, hydra):
    remember(linked)
    app_session("student")
    assert linked.post("/api/me/sessions/end").is_success
    assert (LOGIN, {"subject": str(account("student")["_id"])}) in hydra.ended
    assert (LOGIN, {"sid": SID}) in hydra.ended
    assert not remembered(linked)
    assert left() == set()


def test_ending_another_device_ends_its_app_sign_ins(linked, hydra):
    other = browser()
    email_sign_in(other, "student")
    app_session("student")
    device = next(
        d for d in linked.get("/api/me").json()["devices"] if not d["current"]
    )
    assert linked.delete(f"/api/devices/{device['id']}").is_success
    assert hydra.ended == [(LOGIN, {"subject": str(account("student")["_id"])})]
    assert left() == set()


def test_apps_follow_the_active_account(linked, hydra):
    student, peer = (str(account(name)["_id"]) for name in ("student", "peer"))
    remember(linked)
    assert linked.post(f"/api/accounts/{student}/main").is_success
    assert remembered(linked) and hydra.ended == []
    assert linked.post(f"/api/accounts/{peer}/main").is_success
    assert not remembered(linked)
    remember(linked)
    assert linked.delete(f"/api/accounts/{student}").is_success
    assert not remembered(linked)
    assert hydra.ended == [(LOGIN, {"sid": SID})] * 2


def test_signing_in_replaces_the_previous_students_app_sign_in(demo, hydra):  # noqa: F811
    """A shared computer: the last student signed in to an app and left."""
    remember(demo)
    email_sign_in(demo, "student")
    assert hydra.ended == [(LOGIN, {"sid": SID})]
    assert not remembered(demo)


def test_a_sign_in_that_cannot_replace_it_does_not_happen(demo, hydra):  # noqa: F811
    remember(demo)
    row = demo.post("/api/email/start", json={"nickname": "student"}).json()
    hydra.status = 503
    failed = demo.post(
        "/api/email/verify", json={"id": row["id"], "code": row["demo_code"]}
    )
    assert (failed.status_code, failed.json()["code"]) == (502, "sessions_not_ended")
    assert demo.get("/api/me").status_code == 401


def test_removing_an_app_forgets_the_answer(linked, hydra):
    student = account("student")["_id"]
    app_session("student")
    assert linked.delete("/api/grants/app").is_success
    assert hydra.ended == [(CONSENT, {"subject": str(student), "client": "app"})]
    assert left() == set()


def test_locking_an_account_forgets_everything(linked, hydra):
    student = account("student")
    app_session("student")
    account_deletion.lock_account(app.state, student)
    uid = str(student["_id"])
    assert hydra.ended == [
        (LOGIN, {"subject": uid}),
        (CONSENT, {"subject": uid, "all": "true"}),
    ]
    assert left() == set()
    assert account("student")["deletion_locked_at"]
