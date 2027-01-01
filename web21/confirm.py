"""Approvals in Telegram: a tap on the matching number, or a code the bot sends.

auth-api owns the attempt and lets each approval be used once. Here it is bound to
the account, the action and whoever asked, so it confirms nothing else.
"""

from datetime import timedelta

import httpx
from fastapi import HTTPException

from .client_ip import client_ip
from .developers import Problem
from .sessions import device_label, now

LIFETIME = timedelta(minutes=10)


def available(state, user):
    return bool(
        user.get("telegram_id")
        and len(getattr(state.settings, "confirm_portal_token", "")) >= 32
    )


def _call(state, route, **payload):
    token = getattr(state.settings, "confirm_portal_token", "")
    if len(token) < 32:
        raise Problem(
            503, "confirmation_unavailable", "Confirming in Telegram is unavailable."
        )
    try:
        result = httpx.post(
            f"{state.settings.auth_internal.rstrip('/')}/auth/confirm/{route}",
            json=payload,
            headers={"Authorization": "Bearer " + token},
            timeout=5,
        )
        if result.status_code == 429:
            raise Problem(429, "rate_limited", "Please wait before trying again.")
        if 400 <= result.status_code < 500:
            raise Problem(
                410, "confirmation_expired", "This request has expired. Start again."
            )
        result.raise_for_status()
        return result.json() if result.content else {}
    except httpx.HTTPError, ValueError:
        raise HTTPException(503, "The authentication service is unavailable") from None


def _withdraw(state, uid, holder):
    """What this browser or CLI asked before and left open gives way to the new request."""
    mine = {"subject": uid, "holder": holder}
    for row in state.db.web_confirmations.find(mine):
        try:
            _call(
                state, "cancel", id=row["_id"], subject=str(uid), action=row["action"]
            )
        except Problem as problem:
            if problem.status_code != 410:  # 410: already over
                raise
    state.db.web_confirmations.delete_many(mine)


def start(request, user, action, holder, method="push"):
    """Send the request to the student's Telegram; ``holder`` is who may use it."""
    return send(
        request.app.state,
        user,
        action,
        holder,
        method,
        ip=client_ip(request),
        device=device_label(request.headers.get("User-Agent", "")),
    )


def send(state, user, action, holder, method="push", *, ip="", device=""):
    """``start`` for a caller that names the asking device itself."""
    if not available(state, user):
        raise Problem(
            409, "telegram_not_available", "This account has no Telegram connected."
        )
    _withdraw(state, user["_id"], holder)
    answer = _call(
        state,
        "start",
        subject=str(user["_id"]),
        action=action,
        method=method,
        ip=ip,
        device=device,
        locale=user.get("language") or "",
    )
    state.db.web_confirmations.insert_one(
        {
            "_id": answer["id"],
            "subject": user["_id"],
            "action": action,
            "holder": holder,
            "expires_at": now() + LIFETIME,
        }
    )
    return {k: answer.get(k) for k in ("id", "number", "expires_at")}


def _own(state, key, uid, action, holder):
    query = {"_id": key, "subject": uid, "action": action, "holder": holder}
    if not state.db.web_confirmations.find_one(query, {"_id": 1}):
        raise Problem(
            410, "confirmation_expired", "This request has expired. Start again."
        )
    return query


def check(state, key, uid, action, holder, code=None):
    """``pending``, ``failed``, ``expired`` or ``approved``; approved is answered once."""
    query = _own(state, key, uid, action, holder)
    body = {"id": key, "subject": str(uid), "action": action}
    answer = (
        _call(state, "code", code=code, **body)
        if code is not None
        else _call(state, "status", **body)
    )
    if answer["state"] != "approved":
        return answer["state"]
    # Taken before it is used, so that two polls cannot both confirm.
    if not state.db.web_confirmations.delete_one(query).deleted_count:
        raise Problem(
            410, "confirmation_expired", "This request has expired. Start again."
        )
    _call(state, "consume", **body)
    return "approved"
