"""Authenticated, read-only access to selected School 21 API operations."""

import json
import re
import threading
import time
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AwareDatetime

from .cards import STUDENTS, is_staff, not_a_student
from .onboarding import limited
from .sessions import current

router = APIRouter(prefix="/api/school")
SELF = {
    "profile": "",
    "workstation": "/workstation",
    "skills": "/skills",
    "points": "/points",
    "logtime": "/logtime",
    "feedback": "/feedback",
    "courses": "/courses",
    "coalition": "/coalition",
    "badges": "/badges",
}
# Not used by 21ID, so never passed through or stored.
HIDDEN = ("expValue", "level", "expToNextLevel")
_login_lock = threading.Lock()
# After a failed sign-in, waiting callers give up at once instead of queueing to retry.
LOGIN_PAUSE = 10
# Some reads answer 200 with no body; that means "no data", unlike a refused token.
_EMPTY = object()
# The same for everybody and seldom changed: read once an hour, not once per caller.
SHARED = ("/v1/campuses", "/v1/graph")
SHARED_SECONDS = 3600


def _grant(settings, form):
    """Same OpenID Connect token endpoint and client as the bot's student lookup."""
    response = httpx.post(
        f"{settings.s21api_auth_url.rstrip('/')}/auth/realms/"
        f"{settings.s21api_auth_realm}/protocol/openid-connect/token",
        data={"client_id": "s21-open-api", **form},
        timeout=10,
        follow_redirects=False,
    )
    response.raise_for_status()
    data = response.json()
    return data["access_token"], data["refresh_token"]


def session_token(state, expired=None):
    """Cached access token; `expired` forces one refresh, then a password login."""
    with _login_lock:
        session = getattr(state, "school_session", None)
        if session and session[0] != expired:
            return session[0]
        if time.monotonic() < getattr(state, "school_login_after", 0):
            raise httpx.ConnectError("School 21 sign-in recently failed")
        settings = state.settings
        if session:
            try:
                state.school_session = _grant(
                    settings,
                    {"grant_type": "refresh_token", "refresh_token": session[1]},
                )
                return state.school_session[0]
            except httpx.HTTPError, ValueError, KeyError:
                pass  # The refresh token expired too.
        try:
            state.school_session = _grant(
                settings,
                {
                    "grant_type": "password",
                    "username": settings.s21api_login,
                    "password": settings.s21api_password,
                },
            )
        except httpx.HTTPError, ValueError, KeyError:
            state.school_login_after = time.monotonic() + LOGIN_PAUSE
            raise
        return state.school_session[0]


def _fetch(url, params, token):
    with httpx.stream(
        "GET",
        url,
        params=params,
        headers={"Authorization": "Bearer " + token},
        timeout=10,
        follow_redirects=False,
    ) as response:
        if response.status_code == 401:
            return None
        if response.status_code == 404:
            raise HTTPException(404, "School 21 data not found")
        response.raise_for_status()
        content = bytearray()
        for chunk in response.iter_bytes():
            content.extend(chunk)
            if len(content) > 2_000_000:
                raise HTTPException(502, "School 21 response is too large")
    return json.loads(content) if content.strip() else _EMPTY


def student(request):
    """The signed-in student. Staff never reach School 21."""
    user = current(request)[2]
    if is_staff(user):
        raise not_a_student()
    return user


def call(request, path, params=None, *, actor=None):
    """`actor` is an account that already passed `student`."""
    state = request.app.state
    if actor is None:
        actor = student(request)["_id"]
    return fetch(state, path, params, throttle="school:" + str(actor))


def fetch(state, path, params=None, *, throttle=None):
    """One School 21 read with the service account; callers own authorization.

    Returns None when School 21 has no data for the request.
    """
    settings = state.settings
    if not (settings.s21api_login and settings.s21api_password):
        raise HTTPException(503, "School 21 API is not configured")
    segments = path.split("/")[1:]
    if not segments or not all(
        re.fullmatch(r"[A-Za-z0-9-]{1,64}", s) for s in segments
    ):
        raise HTTPException(400, "Invalid School 21 path")
    base = httpx.URL(settings.s21api_base_url.rstrip("/"))
    url = base.copy_with(path=base.path + "/" + "/".join(segments))
    shared = path in SHARED and not params
    if shared:
        cache = getattr(state, "school_shared", None)
        if cache is None:
            cache = state.school_shared = {}
        stamp, kept = cache.get(url, (0.0, None))
        if stamp > time.monotonic():
            return kept
    if throttle:
        limited(state, throttle, 1)
    try:
        token = session_token(state)
        data = _fetch(url, params, token)
        if data is None:
            data = _fetch(url, params, session_token(state, expired=token))
        if data is not None:
            data = None if data is _EMPTY else data
            if shared and data is not None:
                cache[url] = (time.monotonic() + SHARED_SECONDS, data)
            return data
    except httpx.HTTPError, ValueError, KeyError:
        pass
    raise HTTPException(502, "School 21 API unavailable")


@router.get("/campuses")
def campuses(request: Request):
    return call(request, "/v1/campuses")


@router.get("/campuses/{campus_id}/coalitions")
def coalitions(
    request: Request,
    campus_id: UUID,
    limit: int = Query(50, ge=0, le=100),
    offset: int = Query(0, ge=0, le=100000),
):
    return call(
        request,
        f"/v1/campuses/{campus_id}/coalitions",
        {"limit": limit, "offset": offset},
    )


@router.get("/campuses/{campus_id}/clusters")
def clusters(request: Request, campus_id: UUID):
    return call(request, f"/v1/campuses/{campus_id}/clusters")


@router.get("/waves")
def waves(request: Request):
    user = student(request)
    campus = (user.get("campus") or {}).get("short_name")
    values = (
        request.app.state.db.user.distinct(
            "wave_name",
            {
                "is_verified": True,
                **STUDENTS,
                "campus.short_name": campus,
                "wave_name": {"$type": "string", "$ne": ""},
            },
        )
        if campus
        else []
    )
    return {
        "source": "21id-verified-students",
        "campus": campus,
        "waves": sorted(values),
    }


@router.get("/me/{resource}")
def own_data(
    request: Request,
    resource: Literal[
        "profile",
        "workstation",
        "skills",
        "points",
        "logtime",
        "feedback",
        "courses",
        "coalition",
        "badges",
    ],
    limit: Annotated[int | None, Query(ge=0, le=100)] = None,
    offset: int = Query(0, ge=0, le=100000),
    status: Literal["ASSIGNED", "REGISTERED", "IN_PROGRESS", "ACCEPTED", "FAILED"]
    | None = None,
    day: Annotated[date | None, Query(alias="date")] = None,
):
    user = student(request)
    login = user.get("nickname", "")
    if not re.fullmatch(r"[A-Za-z]{1,8}", login):
        raise HTTPException(422, "Invalid School 21 nickname")
    params: dict[str, int | str] = {}
    if resource == "courses":
        params["limit"] = 10 if limit is None else limit
        params["offset"] = offset
    if status is not None:
        if resource != "courses":
            raise HTTPException(422, "Invalid status for resource")
        params["status"] = status
    if day is not None:
        if resource != "logtime":
            raise HTTPException(422, "Invalid date for resource")
        params["date"] = day.isoformat()
    data = call(
        request,
        f"/v1/participants/{login.lower()}{SELF[resource]}",
        params,
        actor=user["_id"],
    )
    if resource == "profile":
        if not isinstance(data, dict) or not data:
            raise HTTPException(
                502,
                {
                    "code": "school_profile_unavailable",
                    "message": "School 21 has no profile data right now. Try again later.",
                },
            )
        data = {key: value for key, value in data.items() if key not in HIDDEN}
    return data


@router.get("/me/{resource}/{item_id}")
def own_item(request: Request, resource: Literal["courses"], item_id: int):
    user = student(request)
    login = user.get("nickname", "")
    if not re.fullmatch(r"[A-Za-z]{1,8}", login) or item_id < 1:
        raise HTTPException(422, "Invalid School 21 identifier")
    return call(
        request,
        f"/v1/participants/{login.lower()}/{resource}/{item_id}",
        actor=user["_id"],
    )


@router.get("/tribes")
def tribes(request: Request):
    from .tribes import resolve

    user = student(request)
    campus = (user.get("campus") or {}).get("short_name")
    membership = resolve(request, user)
    rows = request.app.state.db.web_tribes.find(
        {"campus": campus}, {"name": 1, "logo": 1, "color": 1, "svg": 1}
    )
    return {
        "source": "21id",
        "campus": campus,
        "membership": (
            {"id": membership["tribe_id"], "name": membership["tribe_name"]}
            if membership
            else None
        ),
        "tribes": [
            {key: row.get(key, "") for key in ("name", "logo", "color", "svg")}
            for row in rows
        ],
    }


@router.get("/sales")
def sales(request: Request):
    return call(request, "/v1/sales")


@router.get("/catalog/{kind}/{item_id}")
def catalog(request: Request, kind: Literal["courses"], item_id: int):
    if item_id < 1:
        raise HTTPException(422, "Invalid School 21 identifier")
    return call(request, f"/v1/{kind}/{item_id}")


def privileged(request, operation):
    from .administration import audit, operator

    state, actor = operator(request)
    student(request)
    if not getattr(state.settings, "school_privileged_reads", False):
        raise HTTPException(403, "School 21 privileged reads are disabled")
    audit(state, actor, "school.read", operation)
    return actor


@router.get("/admin/graph")
def graph(request: Request):
    actor = privileged(request, "graph")
    return call(request, "/v1/graph", actor=actor)


@router.get("/admin/events")
def events(
    request: Request,
    starts: Annotated[AwareDatetime, Query(alias="from")],
    ends: Annotated[AwareDatetime, Query(alias="to")],
    limit: int = Query(50, ge=0, le=100),
    offset: int = Query(0, ge=0, le=100000),
    event_type: Annotated[
        Literal["ACTIVITY", "EXAM", "TEST"] | None, Query(alias="type")
    ] = None,
):
    actor = privileged(request, "events")
    params = {
        "limit": limit,
        "offset": offset,
        "from": starts.isoformat(),
        "to": ends.isoformat(),
    }
    if event_type is not None:
        params["type"] = event_type
    return call(request, "/v1/events", params, actor=actor)


@router.get("/admin/coalitions/{item_id}/participants")
def coalition_participants(
    request: Request,
    item_id: int,
    limit: int = Query(50, ge=0, le=100),
    offset: int = Query(0, ge=0, le=100000),
):
    if item_id < 1:
        raise HTTPException(422, "Invalid School 21 identifier")
    actor = privileged(request, "coalition-participants")
    return call(
        request,
        f"/v1/coalitions/{item_id}/participants",
        {"limit": limit, "offset": offset},
        actor=actor,
    )


@router.get("/admin/campuses/{campus_id}/participants")
def campus_participants(
    request: Request,
    campus_id: UUID,
    limit: int = Query(50, ge=0, le=100),
    offset: int = Query(0, ge=0, le=100000),
):
    actor = privileged(request, "campus-participants")
    return call(
        request,
        f"/v1/campuses/{campus_id}/participants",
        {"limit": limit, "offset": offset},
        actor=actor,
    )


@router.get("/admin/clusters/{item_id}/map")
def cluster_map(
    request: Request,
    item_id: int,
    limit: int = Query(50, ge=0, le=100),
    offset: int = Query(0, ge=0, le=100000),
    occupied: bool | None = None,
):
    if item_id < 1:
        raise HTTPException(422, "Invalid School 21 identifier")
    actor = privileged(request, "cluster-map")
    params = {"limit": limit, "offset": offset}
    if occupied is not None:
        params["occupied"] = "true" if occupied else "false"
    return call(request, f"/v1/clusters/{item_id}/map", params, actor=actor)
