import hashlib
import hmac
import time
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest
from fastapi import HTTPException

from web21 import face_engine, onboarding
from web21.keys import derive
from web21.security import Login, verify

TOKEN = "example" * 8


def signed(mini=False, stamp=None):
    data = {"auth_date": stamp or int(time.time())}
    if mini:
        data["user"] = '{"id":123}'
        key = hmac.digest(b"WebAppData", TOKEN.encode(), "sha256")
    else:
        data["id"] = 123
        key = hashlib.sha256(TOKEN.encode()).digest()
    message = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    data["hash"] = hmac.digest(key, message.encode(), "sha256").hex()
    return {"init_data": urlencode(data)} if mini else {"telegram": data}


@pytest.mark.parametrize("mini", [True, False])
def test_telegram(mini):
    payload = Login(**signed(mini))
    assert verify(payload, *derive(TOKEN.encode()))[0] == 123
    with pytest.raises(HTTPException):
        verify(payload, *derive((TOKEN + "x").encode()))
    with pytest.raises(HTTPException):
        verify(Login(**signed(mini, 1)), *derive(TOKEN.encode()))


@pytest.fixture
def handoff_request(monkeypatch):
    settings = SimpleNamespace(face_enabled=False)
    handoffs = Mock()
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=settings,
                db=SimpleNamespace(web_handoffs=handoffs, security_events=Mock()),
            )
        ),
        cookies={"__Host-21id_portal": "browser-binding"},
        headers={},
        client=None,
    )
    device = {"members": {"subject": "face:generation"}}
    monkeypatch.setattr(
        onboarding, "current", lambda request: (device, None, {"_id": "subject"})
    )
    monkeypatch.setattr(onboarding, "login_info", Mock())
    return request, device, handoffs


@pytest.mark.parametrize("readiness", ["disabled", "uninitialized", "different_config"])
def test_face_handoff_denied_when_engine_unavailable(
    monkeypatch, handoff_request, readiness
):
    request, _, handoffs = handoff_request
    settings = request.app.state.settings
    settings.face_enabled = readiness != "disabled"
    ready = {
        "disabled": (settings,),
        "uninitialized": None,
        "different_config": (SimpleNamespace(face_enabled=True),),
    }[readiness]
    monkeypatch.setattr(face_engine, "_ready", ready)

    with pytest.raises(HTTPException) as error:
        onboarding.handoff(onboarding.Challenge(challenge="oauth-challenge"), request)

    assert error.value.status_code == 503
    assert error.value.detail == (
        "Face ID is unavailable. Use school email or Telegram."
    )
    handoffs.insert_one.assert_not_called()


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("member", ["telegram", "email", "passkey:credential"])
def test_other_handoffs_available_without_face_engine(
    monkeypatch, handoff_request, enabled, member
):
    request, device, handoffs = handoff_request
    request.app.state.settings.face_enabled = enabled
    monkeypatch.setattr(face_engine, "_ready", None)
    device["members"]["subject"] = member

    result = onboarding.handoff(
        onboarding.Challenge(challenge="oauth-challenge"), request
    )

    handoffs.insert_one.assert_called_once()
    row = handoffs.insert_one.call_args.args[0]
    assert row["_id"] == onboarding.digest(result["token"])
    assert row["subject"] == "subject"
    assert row["challenge"] == "oauth-challenge"
    assert row["method"] == member.partition(":")[0]
    if member.startswith("passkey:"):
        assert row["credential_id"] == "credential"
        assert row["browser"] == onboarding.digest("browser-bindingoauth-challenge")
    else:
        assert "credential_id" not in row
        assert "browser" not in row


def test_passkey_handoff_still_requires_browser_binding(monkeypatch, handoff_request):
    request, device, handoffs = handoff_request
    monkeypatch.setattr(face_engine, "_ready", None)
    device["members"]["subject"] = "passkey:credential"
    request.cookies.clear()

    with pytest.raises(HTTPException) as error:
        onboarding.handoff(onboarding.Challenge(challenge="oauth-challenge"), request)

    assert error.value.status_code == 403
    handoffs.insert_one.assert_not_called()
