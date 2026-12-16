"""Authenticated, read-only access to selected School 21 API operations."""

import re
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AwareDatetime

from .onboarding import limited
from .sessions import current

router = APIRouter(prefix="/api/school")
BASE = "https://platform.21-school.ru/services/21-school/api"
SELF = {
    "profile": "",
    "workstation": "/workstation",
    "skills": "/skills",
    "projects": "/projects",
    "points": "/points",
    "logtime": "/logtime",
    "feedback": "/feedback",
    "experience-history": "/experience-history",
    "courses": "/courses",
    "coalition": "/coalition",
    "badges": "/badges",
}
PAGED = {"projects", "experience-history", "courses"}


def call(request, path, params=None, *, actor=None):
    state = request.app.state
    if actor is None:
        actor = current(request)[2]["_id"]
    token = getattr(state.settings, "school_api_token", "")
    if not token:
        raise HTTPException(503, "School 21 API is not configured")
    segments = path.split("/")[1:]
    if not segments or not all(
        re.fullmatch(r"[A-Za-z0-9-]{1,64}", s) for s in segments
    ):
        raise HTTPException(400, "Invalid School 21 path")
    base = httpx.URL(BASE)
    url = base.copy_with(path=base.path + "/" + "/".join(segments))
    limited(state, "school:" + str(actor), 1)
    try:
        with httpx.stream(
            "GET",
            url,
            params=params,
            headers={"Authorization": "Bearer " + token},
            timeout=10,
            follow_redirects=False,
        ) as response:
            if response.status_code == 404:
                raise HTTPException(404, "School 21 data not found")
            response.raise_for_status()
            content = bytearray()
            for chunk in response.iter_bytes():
                content.extend(chunk)
                if len(content) > 2_000_000:
                    raise HTTPException(502, "School 21 response is too large")
        import json

        return json.loads(content)
    except httpx.HTTPError, ValueError:
        raise HTTPException(502, "School 21 API unavailable") from None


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
    user = current(request)[2]
    campus = user["campus"]["short_name"]
    values = request.app.state.db.user.distinct(
        "wave_name",
        {
            "is_verified": True,
            "campus.short_name": campus,
            "wave_name": {"$type": "string", "$ne": ""},
        },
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
        "projects",
        "points",
        "logtime",
        "feedback",
        "experience-history",
        "courses",
        "coalition",
        "badges",
    ],
    limit: Annotated[int | None, Query(ge=0, le=100)] = None,
    offset: int = Query(0, ge=0, le=100000),
    status: Literal[
        "ASSIGNED", "REGISTERED", "IN_PROGRESS", "IN_REVIEWS", "ACCEPTED", "FAILED"
    ]
    | None = None,
    day: Annotated[date | None, Query(alias="date")] = None,
):
    user = current(request)[2]
    login = user.get("nickname", "")
    if not re.fullmatch(r"[A-Za-z]{1,8}", login):
        raise HTTPException(422, "Invalid School 21 nickname")
    params: dict[str, int | str] = {}
    if resource in PAGED:
        default_limit = 50 if resource == "experience-history" else 10
        params["limit"] = default_limit if limit is None else limit
        params["offset"] = offset
    if status is not None:
        if resource not in ("projects", "courses") or (
            resource == "courses" and status == "IN_REVIEWS"
        ):
            raise HTTPException(422, "Invalid status for resource")
        params["status"] = status
    if day is not None:
        if resource != "logtime":
            raise HTTPException(422, "Invalid date for resource")
        params["date"] = day.isoformat()
    return call(
        request,
        f"/v1/participants/{login.lower()}{SELF[resource]}",
        params,
        actor=user["_id"],
    )


@router.get("/me/{resource}/{item_id}")
def own_item(request: Request, resource: Literal["projects", "courses"], item_id: int):
    user = current(request)[2]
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

    user = current(request)[2]
    campus = user["campus"]["short_name"]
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
def catalog(request: Request, kind: Literal["projects", "courses"], item_id: int):
    if item_id < 1:
        raise HTTPException(422, "Invalid School 21 identifier")
    return call(request, f"/v1/{kind}/{item_id}")


def privileged(request, operation):
    from .administration import audit, operator

    state, actor = operator(request)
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


@router.get("/admin/projects/{item_id}/participants")
def project_participants(
    request: Request,
    item_id: int,
    limit: int = Query(50, ge=0, le=100),
    offset: int = Query(0, ge=0, le=100000),
    status: Literal[
        "ASSIGNED", "REGISTERED", "IN_PROGRESS", "IN_REVIEWS", "ACCEPTED", "FAILED"
    ]
    | None = None,
    campus_id: Annotated[UUID | None, Query(alias="campusId")] = None,
):
    if item_id < 1:
        raise HTTPException(422, "Invalid School 21 identifier")
    actor = privileged(request, "project-participants")
    params = {"limit": limit, "offset": offset}
    if status is not None:
        params["status"] = status
    if campus_id is not None:
        params["campusId"] = str(campus_id)
    return call(request, f"/v1/projects/{item_id}/participants", params, actor=actor)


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
