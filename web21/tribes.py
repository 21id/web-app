"""School-authoritative memberships and independently editable tribe artwork."""

import re
from datetime import timedelta
from xml.etree import ElementTree

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, field_validator

from .administration import Input, audit, changes, operator
from .sessions import now

router = APIRouter(prefix="/api/admin/tribes")
TTL = timedelta(hours=1)
SVG_TAGS = {
    "svg",
    "g",
    "path",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "title",
    "desc",
}
SVG_ATTRS = {
    "viewBox",
    "width",
    "height",
    "x",
    "y",
    "x1",
    "x2",
    "y1",
    "y2",
    "cx",
    "cy",
    "r",
    "rx",
    "ry",
    "d",
    "points",
    "fill",
    "stroke",
    "stroke-width",
    "fill-rule",
    "clip-rule",
    "stroke-linecap",
    "stroke-linejoin",
    "opacity",
    "fill-opacity",
    "stroke-opacity",
    "transform",
    "role",
    "aria-label",
}


class Metadata(Input):
    campus: str = Field(min_length=1, max_length=80)
    tribe: str = Field(min_length=1, max_length=80)
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    svg: str = Field(max_length=32768)

    @field_validator("svg")
    @classmethod
    def inert_svg(cls, value):
        if not value:
            return value
        if "<!" in value or "<?" in value:
            raise ValueError("SVG declarations are forbidden")
        try:
            root = ElementTree.fromstring(value)
        except ElementTree.ParseError:
            raise ValueError("Invalid SVG") from None
        if root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
            raise ValueError("Expected SVG")
        nodes = list(root.iter())
        if len(nodes) > 256:
            raise ValueError("SVG is too complex")
        for node in nodes:
            tag = node.tag.removeprefix("{http://www.w3.org/2000/svg}")
            if tag not in SVG_TAGS:
                raise ValueError("Unsafe SVG element")
            for key, content in node.attrib.items():
                if key not in SVG_ATTRS or len(content) > 16384:
                    raise ValueError("Unsafe SVG attribute")
                if key in {"fill", "stroke"} and not re.fullmatch(
                    r"(?:#[0-9a-fA-F]{3,8}|none|currentColor|[a-zA-Z]{1,24})", content
                ):
                    raise ValueError("Unsafe SVG paint")
                if any(
                    token in content.lower()
                    for token in ("url", ":", "&", "<", ">", "\\")
                ):
                    raise ValueError("Unsafe SVG value")
        return value


def resolve(request, user):
    """Never infer access from editable web_tribes.members or stale cache rows."""
    from .school import call

    db = request.app.state.db
    campus = (user.get("campus") or {}).get("short_name", "")
    if not user.get("is_verified") or not campus:
        return None
    cached = db.web_school_tribe_memberships.find_one(
        {"_id": user["_id"], "campus": campus, "expires_at": {"$gt": now()}}
    )
    if cached:
        return cached
    login = user.get("nickname", "")
    if not re.fullmatch(r"[A-Za-z]{1,8}", login):
        return None
    try:
        data = call(
            request, f"/v1/participants/{login.lower()}/coalition", actor=user["_id"]
        )
    except HTTPException:
        return None
    if not isinstance(data, dict):
        return None
    identifier = data.get("coalitionId")
    name = data.get("name")
    if (
        type(identifier) is not int
        or identifier < 1
        or not isinstance(name, str)
        or not 1 <= len(name.strip()) <= 80
    ):
        return None
    row = dict(
        _id=user["_id"],
        campus=campus,
        tribe_id=str(identifier),
        tribe_name=name.strip(),
        expires_at=now() + TTL,
    )
    db.web_school_tribe_memberships.replace_one({"_id": user["_id"]}, row, upsert=True)
    return row


@router.get("")
def listing(request: Request):
    state, _ = operator(request)
    campuses = set(state.db.user.distinct("campus.short_name", {"is_verified": True}))
    rows = []
    for row in state.db.web_tribes.find().sort([("campus", 1), ("name", 1)]):
        campuses.add(row["campus"])
        rows.append(
            dict(
                campus=row["campus"],
                tribe=row["name"],
                color=row.get("color", ""),
                svg=row.get("svg", ""),
                logo=row.get("logo", ""),
            )
        )
    # Labels come only from fresh School API cache records, never editable artwork.
    # Group before limiting so repeated student memberships cannot crowd out IDs.
    school_tribes = list(
        state.db.web_school_tribe_memberships.aggregate(
            [
                {
                    "$match": {
                        "expires_at": {"$gt": now()},
                        "campus": {"$type": "string", "$ne": ""},
                        "tribe_id": {"$type": "string", "$regex": r"^[1-9][0-9]*$"},
                        "tribe_name": {"$type": "string", "$ne": ""},
                    }
                },
                {"$sort": {"expires_at": -1}},
                {
                    "$group": {
                        "_id": {"campus": "$campus", "tribe_id": "$tribe_id"},
                        "tribe": {"$first": "$tribe_name"},
                    }
                },
                {"$sort": {"_id.campus": 1, "_id.tribe_id": 1}},
                {"$limit": 201},
                {
                    "$project": {
                        "_id": 0,
                        "campus": "$_id.campus",
                        "tribe_id": "$_id.tribe_id",
                        "tribe": 1,
                    }
                },
            ]
        )
    )
    return dict(
        campuses=sorted(c for c in campuses if isinstance(c, str) and c),
        tribes=rows,
        school_tribes=school_tribes[:200],
        school_tribes_truncated=len(school_tribes) > 200,
    )


@router.patch("")
def update(payload: Metadata, request: Request):
    state, actor = operator(request)
    if not state.db.user.find_one(
        {"is_verified": True, "campus.short_name": payload.campus}, {"_id": 1}
    ):
        raise HTTPException(404, "Unknown campus")
    before = (
        state.db.web_tribes.find_one_and_update(
            {"campus": payload.campus, "name": payload.tribe},
            {"$set": {"color": payload.color, "svg": payload.svg}},
            upsert=True,
        )
        or {}
    )
    audit(
        state,
        actor,
        "tribes.metadata",
        payload.campus,
        tribe=payload.tribe,
        artwork_changed=before.get("svg", "") != payload.svg,
        **changes({"color": before.get("color", "")}, {"color": payload.color}),
    )
    return dict(
        campus=payload.campus, tribe=payload.tribe, color=payload.color, svg=payload.svg
    )
