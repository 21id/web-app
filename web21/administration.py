"""Shared, server-side resource authorization and audit trails."""

import hashlib
import json
import re
from collections import Counter
from contextvars import ContextVar
from datetime import UTC, date, datetime, time, timedelta
from itertools import islice
from typing import Annotated, Literal
from uuid import UUID, uuid4

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from . import apps, cards, developers, review_items, security_events, sessions
from .mini_state import end_mini
from .review_items import difference
from .sessions import current, now

router = APIRouter(prefix="/api/admin")
# Set by `operator`, so every audit entry carries the address and browser.
REQUEST: ContextVar[Request | None] = ContextVar("admin_request", default=None)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Reason(Input):
    reason: str = Field(min_length=4, max_length=240)


def global_role(state, actor):
    return str(actor) in getattr(state.settings, "global_admin_ids", "").replace(
        " ", ""
    ).split(",")


def operator(request, *, required=True):
    state = request.app.state
    actor = current(request)[2]["_id"]
    REQUEST.set(request)
    if required and not global_role(state, actor):
        security_events.write(
            state.db,
            action="admin.access",
            outcome="denied",
            actor_id=actor,
            request=request,
            meta={"path": request.url.path},
        )
        raise HTTPException(403, "Global administrator access required")
    return state, actor


def problem(status, code, message):
    """An error the interface translates by its code."""
    return HTTPException(status, {"code": code, "message": message})


def reason_required():
    return problem(422, "reason_required", "Write why, at least 4 characters.")


def action_unavailable():
    return problem(409, "action_unavailable", "This review action is unavailable.")


def revision(row, fields):
    """Names the content a reviewer saw; a decision must send it back."""
    content = json.dumps([row.get(f) for f in fields], sort_keys=True, default=str)
    return hashlib.sha256(content.encode()).hexdigest()[:32]


def matching(row, fields):
    """Keeps the reviewed content unchanged in the update that decides on it."""
    return {f: row.get(f) for f in fields}


def revision_changed():
    return problem(
        409, "revision_changed", "This changed after you opened it. Reload and check."
    )


def audit(state, actor, action, target, *, subject=None, **details):
    """Per-record history plus the shared security trail.

    Details must never hold personal or secret values. Dictionaries, such as `before`
    and `after`, stay in the record's own history: the trail keeps only plain values.
    """
    review_items.note(
        state.db,
        actor,
        action,
        target,
        **({} if subject is None else {"subject": subject}),
        **details,
    )
    name = action
    if global_role(state, actor) and not action.startswith("admin."):
        name = "admin." + action
    security_events.write(
        state.db,
        action=name,
        actor_id=actor,
        subject_id=subject,
        request=REQUEST.get(),
        meta={"target": str(target), **details},
    )


def changes(before, after):
    """Flat before/after values of the fields that differ."""
    result = {}
    for field in after:
        if before.get(field) != after[field]:
            result["before_" + field] = before.get(field)
            result["after_" + field] = after[field]
    return result


def offset(after):
    """Opaque list cursor of the small administrative lists."""
    if not after:
        return 0
    if not after.isdigit() or len(after) > 9:
        raise HTTPException(422, "after: invalid")
    return int(after)


def next_offset(start, limit, rows):
    """`rows` was read with `limit + 1`."""
    return str(start + limit) if len(rows) > limit else None


def student_search(db, term):
    """A `user` query matching nickname, names, Telegram username or id."""
    term = term.strip()[:64]
    if not term:
        return {}
    search = {"$regex": re.escape(term.lstrip("@")), "$options": "i"}
    profiles = [
        r["_id"]
        for r in db.web_profiles.find(
            {"$or": [{"name": search}, {"surname": search}]}, {"_id": 1}
        ).limit(500)
    ]
    conditions: list[dict] = [
        {k: search} for k in ("nickname", "name", "surname", "telegram_username")
    ] + [{"_id": {"$in": profiles}}]
    if term.isdigit() and len(term) <= 16:
        conditions.append({"telegram_id": int(term)})
    return {"$or": conditions}


def day_range(start: date | None, end: date | None) -> dict:
    """A closed range of whole UTC days, either end optional."""
    span = {}
    if start:
        span["$gte"] = datetime.combine(start, time.min, UTC)
    if end:
        span["$lt"] = datetime.combine(end + timedelta(days=1), time.min, UTC)
    return span


def oid(key):
    if not ObjectId.is_valid(key):
        raise HTTPException(404, "Unknown record")
    return ObjectId(key)


def person(db, name):
    field = "telegram_username" if name.startswith("@") else "nickname"
    matches = list(
        db.user.find({field: name.lstrip("@").lower(), "is_verified": True}).limit(2)
    )
    if len(matches) != 1:
        raise HTTPException(
            404, "Verified student not found. Try their school nickname."
        )
    return matches[0]["_id"]


def names(db, ids):
    return sorted(
        u["nickname"] for u in db.user.find({"_id": {"$in": ids}}, {"nickname": 1})
    )


def photo(state, key):
    if not key:
        return ""
    return state.s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": state.settings.s3_bucket, "Key": key},
        ExpiresIn=180,
    )


def events(cursor):
    return [
        {
            k: r[k]
            for k in (
                "event",
                "at",
                "outcome",
                "action",
                "status",
                "created_at",
                "device_hint",
                "client_id",
                "reason",
                "sent_count",
                "failed_count",
                "error",
            )
            if k in r
        }
        for r in islice(cursor, 50)
    ]


class WaveConfiguration(Input):
    campus: str = Field(min_length=1, max_length=80)
    code: str = Field(pattern=r"^[A-Z]{3}$")
    wave: str = Field(min_length=1, max_length=80)
    number: int = Field(ge=1, le=999, strict=True)


# Core-programme or not yet known: the only students whose waves are numbered.
NUMBERED = {"$in": [None, "", cards.CORE]}


def wave_prefix(campus_number, wave_number):
    return f"{campus_number:02} {wave_number:03} "


def issued_per_prefix(db):
    """Cards per campus and wave, read from the card numbers in one pass."""
    return Counter(
        row["student_id"][:7]
        for row in db.web_cards.find({}, {"_id": 0, "student_id": 1})
        if row.get("student_id")
    )


@router.get("/card-settings")
def card_settings(request: Request):
    state, _ = operator(request)
    db = state.db
    campuses = list(db.web_campuses.find().sort("number", 1))
    numbers = {row["_id"]: row["number"] for row in campuses}
    issued = issued_per_prefix(db)
    waves = []
    for row in db.web_waves.find().sort([("campus", 1), ("number", 1)]):
        cards_count = issued[wave_prefix(numbers.get(row["campus"], 0), row["number"])]
        waves.append(
            dict(
                campus=row["campus"],
                wave=row["wave"],
                number=row["number"],
                cards=cards_count,
                editable=not cards_count,
            )
        )
    configured = {(row["campus"], row["wave"]) for row in waves}
    detected = db.user.aggregate(
        [
            {
                "$match": {
                    "campus.short_name": {"$type": "string", "$ne": ""},
                    "wave_name": {"$type": "string", "$ne": ""},
                    "parallel": NUMBERED,
                }
            },
            {
                "$group": {
                    "_id": {"campus": "$campus.short_name", "wave": "$wave_name"},
                    "students": {"$sum": 1},
                }
            },
        ]
    )
    missing = sorted(
        (
            dict(**row["_id"], students=row["students"])
            for row in detected
            if (row["_id"]["campus"], row["_id"]["wave"]) not in configured
        ),
        key=lambda row: (row["campus"], row["wave"]),
    )
    return dict(
        campuses=[
            dict(name=row["_id"], number=row["number"], code=row["code"])
            for row in campuses
        ],
        waves=waves,
        missing=missing,
        tribes=[
            dict(
                campus=row["campus"],
                name=row["name"],
                members=len(row.get("members", [])),
            )
            for row in db.web_tribes.find().sort([("campus", 1), ("name", 1)])
        ],
    )


@router.post("/card-settings/waves")
def configure_wave(payload: WaveConfiguration, request: Request):
    state, actor = operator(request)
    db = state.db
    members = {"campus.short_name": payload.campus, "wave_name": payload.wave}
    if not db.user.find_one({**members, "parallel": NUMBERED}, {"_id": 1}):
        if db.user.find_one(members, {"_id": 1}):
            raise problem(
                409, "wave_is_intensive", "Only core-programme waves get a number."
            )
        raise HTTPException(
            404, "Campus and wave not found in School 21 student records"
        )
    # Checked first: configuring takes a campus serial before the insert.
    if db.web_campuses.find_one({"code": payload.code, "_id": {"$ne": payload.campus}}):
        raise problem(409, "campus_code_taken", "Campus code is already assigned.")
    site = db.web_campuses.find_one({"_id": payload.campus})
    if site and site["code"] != payload.code:
        raise problem(
            409, "campus_code_differs", "Campus already has a different code."
        )
    wave = db.web_waves.find_one({"campus": payload.campus, "wave": payload.wave})
    try:
        if wave and wave["number"] != payload.number:
            prefix = wave_prefix(site["number"], wave["number"])
            if db.web_counters.find_one(
                {"_id": f"wave:{wave['_id']}"}
            ) or db.web_cards.find_one({"student_id": {"$regex": "^" + prefix}}):
                raise problem(409, "wave_in_use", "Cards already use this wave number.")
            db.web_waves.update_one(
                {"_id": wave["_id"]}, {"$set": {"number": payload.number}}
            )
        else:
            cards.configure(
                db, payload.campus, payload.code, payload.wave, payload.number
            )
    except DuplicateKeyError:
        raise problem(
            409, "wave_number_taken", "Wave number is already assigned."
        ) from None
    audit(
        state,
        actor,
        "cards.configure_wave",
        payload.campus,
        wave=payload.wave,
        **changes(
            {"number": wave["number"] if wave else None}, {"number": payload.number}
        ),
    )


class Manager(Input):
    nickname: str = Field(pattern=r"^@?[a-zA-Z0-9_]{1,32}$")
    remove: bool = False


def set_manager(state, actor, collection, row, payload):
    target = person(state.db, payload.nickname)
    if target in (row.get("owner"), row.get("owner_id")):
        raise HTTPException(409, "Owner access is already assigned")
    collection.update_one(
        {"_id": row["_id"]},
        {"$pull" if payload.remove else "$addToSet": {"manager_ids": target}},
    )
    audit(
        state,
        actor,
        collection.name + (".remove_manager" if payload.remove else ".add_manager"),
        row["_id"],
        subject=target,
        manager=target,
    )


SORTS = {
    "oldest": [("created_at", 1), ("_id", 1)],
    "newest": [("created_at", -1), ("_id", -1)],
    "name": [("name", 1), ("_id", 1)],
}


@router.get("/apps")
def applications(
    request: Request,
    scope: Literal["assigned", "global"] | None = None,
    status: Literal["pending", "approved", "rejected", "suspended", "changes"]
    | None = None,
    sort: Literal["oldest", "newest", "name"] = "oldest",
    q: str = Query("", max_length=64),
    owner: str = Query("", max_length=33),
    reviewed: Literal["yes", "no"] | None = None,
    created_from: date | None = None,
    created_to: date | None = None,
    kind: Annotated[
        Literal["login", "mini", "widgets"] | None, Query(alias="type")
    ] = None,
    waiting: Literal["yes"] | None = None,
    reports: Literal["yes"] | None = None,
    permission: Literal["sensitive", "special"] | None = None,
    after: str = "",
    limit: int = Query(40, ge=1, le=100),
):
    state, actor = operator(request, required=scope == "global")
    db = state.db
    reviewer = global_role(state, actor)
    everything = reviewer and scope != "assigned"
    if (waiting or reports or permission) and not everything:
        raise HTTPException(403, "Global administrator access required")
    query: dict = (
        {} if everything else {"$or": [{"owner": actor}, {"manager_ids": actor}]}
    )
    if status == "changes":
        query.update(status="approved", change={"$exists": True})
    elif status:
        query["status"] = (
            {"$in": ["pending", "approving"]} if status == "pending" else status
        )
    narrow: list[dict] = []
    if q.strip():
        narrow.append({"name": {"$regex": re.escape(q.strip()), "$options": "i"}})
    if owner.strip().lstrip("@"):
        start_of = "^" + re.escape(owner.strip().lstrip("@").lower())
        found = db.user.distinct("_id", {"nickname": {"$regex": start_of}})
        narrow.append({"owner": {"$in": found}})
    if reviewed:
        secure = reviewed == "yes"
        narrow.append({"security_reviewed": True if secure else {"$ne": True}})
    if span := day_range(created_from, created_to):
        narrow.append({"created_at": span})
    if kind:
        with_widgets = db.web_widgets.distinct("app_id")
        narrow.append(
            {
                "login": {"mini": None, "_id": {"$nin": with_widgets}},
                "mini": {"mini": {"$ne": None}},
                "widgets": {"_id": {"$in": with_widgets}},
            }[kind]
        )
    queued = (
        Counter(item["app_id"] for item in review_items.pending(db))
        if everything
        else Counter()
    )
    if waiting:
        narrow.append({"_id": {"$in": list(queued)}})
    if reports:
        narrow.append({"_id": {"$in": reported_apps(db)}})
    if permission == "special":
        special = list(developers.SPECIAL_SCOPES)
        narrow.append({"special_scopes": {"$in": special}})
    elif permission:
        sensitive = [
            key
            for key, entry in developers.catalog(state).items()
            if entry.get("sensitive")
        ]
        narrow.append(
            {
                "$or": [
                    {field: {"$in": sensitive}}
                    for field in ("scopes", "mini.scopes", "special_scopes")
                ]
            }
        )
    if narrow:
        query = {"$and": [query, *narrow]}
    start = offset(after)
    rows = list(db.web_apps.find(query).sort(SORTS[sort]).skip(start).limit(limit + 1))
    if everything:
        audit(state, actor, "apps.list", "apps")
    return dict(
        items=[
            {
                **present_application(state, actor, row, reviewer),
                **(global_view(db, row, queued[row["_id"]]) if everything else {}),
            }
            for row in rows[:limit]
        ],
        next=next_offset(start, limit, rows),
        total=db.web_apps.count_documents(query),
    )


REVIEWED = (*apps.Application.model_fields, "change")
# Decisions on content, as opposed to switching a live app off and on.
NEEDS_REVISION = (
    "approve",
    "reject",
    "accept-change",
    "reject-change",
    "reviewed",
    "unreviewed",
)


def review_actions(row):
    """Only what is valid for the current state."""
    status = row.get("status")
    if status == "pending":
        return ["approve", "reject"]
    if status == "approving":
        return ["approve"]
    if status == "suspended":
        return ["restore"]
    if status != "approved":
        return []
    result = [
        "suspend",
        "unreviewed" if row.get("security_reviewed") else "reviewed",
    ]
    if row.get("change"):
        result += ["accept-change", "reject-change"]
    return result


def reported_apps(db):
    """Apps with an open report, about the app itself or about a message through it."""
    found = set(db.mini_reports.distinct("app_id", {"open": True}))
    found |= set(db.peer_reports.distinct("app_id", {"resolved_at": None}))
    return [key for key in found if key]


def global_view(db, row, waiting):
    """What only a global administrator sees beside an application."""
    owner = db.user.find_one({"_id": row.get("owner")}, {"nickname": 1}) or {}
    key = row["_id"]
    types = ["login"]
    if row.get("mini"):
        types.append("mini")
    if db.web_widgets.find_one({"app_id": key}, {"_id": 1}):
        types.append("widgets")
    return dict(
        owner_name=owner.get("nickname", ""),
        types=types,
        waiting=waiting,
        reports_open=db.mini_reports.count_documents({"app_id": key, "open": True})
        + db.peer_reports.count_documents({"app_id": key, "resolved_at": None}),
        special_scopes=row.get("special_scopes", []),
    )


def present_application(state, actor, row, reviewer):
    db = state.db
    item = developers.present(state, row)
    change = row.get("change")
    item.update(
        managers=names(db, row.get("manager_ids", [])),
        owner=actor == row.get("owner"),
        change=change,
        changes=[
            dict(field=field, old=row.get(field), new=value)
            for field, value in (change or {}).items()
            # A field older records lack is not a change to empty.
            if row.get(field) != value and (row.get(field), value) != (None, "")
        ],
        actions=review_actions(row) if reviewer else [],
        revision=revision(row, REVIEWED),
        created_at=row.get("created_at"),
        change_submitted_at=row.get("change_submitted_at"),
        review_reason=row.get("review_reason", ""),
        security_reviewed=row.get("security_reviewed", False),
        activity=events(
            db.audit.find(
                {
                    "client_id": {
                        "$in": [row["_id"], row.get("test_client_id") or row["_id"]]
                    }
                }
            ).sort("at", -1)
        ),
    )
    return item


@router.get("/apps/{key}")
def application(
    key: UUID, request: Request, scope: Literal["assigned", "global"] | None = None
):
    state, actor = operator(request, required=scope == "global")
    row = app_row(state, actor, key, assigned=scope == "assigned")
    reviewer = global_role(state, actor)
    audit(state, actor, "app.view", key)
    item = present_application(state, actor, row, reviewer)
    if reviewer and scope != "assigned":
        waiting = [entry["kind"] for entry in review_items.pending(state.db, str(key))]
        item.update(
            global_view(state.db, row, len(waiting)),
            waiting_kinds=waiting,
        )
    return item


def app_row(state, actor, key, owner=False, *, assigned=False):
    row = state.db.web_apps.find_one({"_id": str(key)})
    if not row or not (
        (not assigned and global_role(state, actor))
        or row.get("owner") == actor
        or (not owner and actor in row.get("manager_ids", []))
    ):
        raise HTTPException(403, "Application access required")
    return row


@router.post("/apps/{key}/manager")
def app_manager(key: UUID, payload: Manager, request: Request):
    state, actor = operator(request, required=False)
    set_manager(
        state, actor, state.db.web_apps, app_row(state, actor, key, True), payload
    )


@router.post("/apps/{key}/change")
def request_change(key: UUID, payload: apps.Application, request: Request):
    state, actor = operator(request, required=False)
    row = app_row(state, actor, key)
    developers.check_scopes(state, payload.scopes)
    developers.refuse_hosted_address(state, payload.domain, row)
    if row["status"] != "approved":
        raise HTTPException(409, "Edit pending applications on the student apps page")
    asked = developers.keep_login_url(payload, {**row, **(row.get("change") or {})})
    # Correcting an edit that already waits keeps its place in the queue.
    since = row.get("change_submitted_at") if row.get("change") else None
    if not state.db.web_apps.update_one(
        {"_id": str(key), "status": "approved", **unheld()},
        {"$set": {"change": asked, "change_submitted_at": since or now()}},
    ).matched_count:
        raise revision_changed()
    audit(
        state,
        actor,
        "app.change_request",
        key,
        app_id=str(key),
        **difference(row, asked),
    )


# Decisions that change Hydra hold the row first, so it cannot move under them.
HYDRA_ACTIONS = ("reviewed", "unreviewed", "suspend", "restore", "accept-change")


def unheld():
    return {"review_hold.until": {"$not": {"$gt": now()}}}


class Review(Input):
    reason: str = Field("", max_length=500)
    revision: str = Field("", max_length=64)


@router.post("/apps/{key}/{action}")
def review(
    key: UUID,
    action: Literal[
        "approve",
        "reject",
        "suspend",
        "restore",
        "accept-change",
        "reject-change",
        "reviewed",
        "unreviewed",
    ],
    request: Request,
    payload: Review | None = None,
):
    state, actor = operator(request)
    row = app_row(state, actor, key)
    status = row["status"]
    reason = payload.reason if payload else ""
    if action not in review_actions(row):
        raise action_unavailable()
    seen = payload.revision if payload else ""
    if action in NEEDS_REVISION and seen != revision(row, REVIEWED):
        raise revision_changed()
    if action in ("reject", "reject-change", "suspend") and len(reason) < 4:
        raise reason_required()
    if action == "suspend":
        sessions.require_recent(request)
    path = "/admin/clients/" + str(key)
    audit(state, actor, "app.request." + action, key)
    query = {"_id": str(key), "status": status}
    if action in NEEDS_REVISION:
        query.update(matching(row, REVIEWED))
    update: dict = {}
    hold = None
    if action in HYDRA_ACTIONS:
        hold = str(uuid4())
        # Expires, so a crashed worker cannot block reviews for good.
        if not state.db.web_apps.update_one(
            {**query, **matching(row, REVIEWED), **unheld()},
            {
                "$set": {
                    "review_hold": {"id": hold, "until": now() + timedelta(minutes=2)}
                }
            },
        ).matched_count:
            raise revision_changed()
        query["review_hold.id"] = hold
    elif action != "approve":
        query.update(unheld())
    applied = False

    def definition(app):
        domains = apps.active_domains(state.db, str(key))
        return apps.client_definition(app, str(key), state.settings, domains)

    try:
        if action == "approve":
            developers.check_scopes(state, row["scopes"])
            apps.approve(
                state.db,
                state.hydra,
                str(key),
                match=matching(row, REVIEWED),
                settings=state.settings,
            )
            state.db.web_apps.update_one(
                {"_id": str(key)},
                {"$unset": {"review_reason": ""}, "$set": {"reviewed_at": now()}},
            )
        elif action in ("reviewed", "unreviewed"):
            apps.set_security_review(state.hydra, str(key), action == "reviewed")
            update = {"$set": {"security_reviewed": action == "reviewed"}}
        elif action == "reject":
            update = {
                "$set": {
                    "status": "rejected",
                    "test_enabled": False,
                    "review_reason": reason,
                }
            }
        elif action == "suspend":
            removed = state.hydra.delete(path)
            # Already gone means an earlier attempt stopped half way.
            if removed.status_code != 404:
                removed.raise_for_status()
            update = {
                "$set": {
                    "status": "suspended",
                    "test_enabled": False,
                    "security_reviewed": False,
                    "review_reason": reason,
                }
            }
        elif action == "restore":
            client = definition(row)
            state.hydra.post("/admin/clients", json=client).raise_for_status()
            update = {
                "$set": {
                    "status": "approved",
                    "test_enabled": bool(row.get("test_client_id")),
                    # The suspension deleted the client together with its secret.
                    "secret_rotation_required": row.get("client_type")
                    == "confidential",
                    **apps.recorded("live", client),
                },
                "$unset": {"review_reason": ""},
            }
        elif action == "reject-change":
            update = {
                "$unset": {"change": "", "change_submitted_at": ""},
                "$set": {"review_reason": reason},
            }
        else:
            updated = {**row, **row["change"]}
            developers.check_scopes(state, updated["scopes"])
            client = definition(updated)
            state.hydra.put(path, json=client).raise_for_status()
            # Before the record changes, so a failure leaves the change retryable.
            if row.get("test_client_id"):
                developers.sync_test_client(state, updated)
            update = {
                "$set": {
                    **row["change"],
                    "security_reviewed": False,
                    **apps.recorded("live", client),
                },
                "$unset": {
                    "change": "",
                    "change_submitted_at": "",
                    "review_reason": "",
                },
            }
    except apps.Stale:
        raise revision_changed() from None
    except ValueError, apps.httpx.HTTPError:
        raise HTTPException(
            502, "OAuth registration failed. Check the client in Hydra."
        ) from None
    else:
        applied = True
    finally:
        if hold and not applied:
            state.db.web_apps.update_one(
                {"_id": str(key), "review_hold.id": hold},
                {"$unset": {"review_hold": ""}},
            )
    if hold:
        update.setdefault("$unset", {})["review_hold"] = ""
    if update and action not in ("reviewed", "unreviewed"):
        update.setdefault("$set", {})["reviewed_at"] = now()
    if update and not state.db.web_apps.update_one(query, update).matched_count:
        raise revision_changed()
    if action in ("reject", "suspend", "accept-change"):
        state.db.web_test_tokens.delete_one({"_id": str(key)})
    if action in ("reject", "suspend"):
        end_mini(state.db, app_id=str(key))
    if row.get("mini") and action in ("reject", "suspend", "restore"):
        from .mini_apps import notify_host  # it imports this module

        # The host stops serving the app and its widgets now, not at its next poll.
        notify_host(state)
    after = state.db.web_apps.find_one({"_id": str(key)}) or {}
    if action == "reject-change":
        # The live settings did not change; what was asked for is what went away.
        diff = difference(row["change"], {f: row.get(f) for f in row["change"]})
    else:
        fields = ("status", "security_reviewed", *apps.Application.model_fields)
        diff = difference(row, {f: after[f] for f in fields if f in after})
    audit(
        state,
        actor,
        "app." + action,
        key,
        subject=row.get("owner"),
        app_id=str(key),
        reason=reason,
        fields=sorted(diff["after"]),
        **diff,
    )
