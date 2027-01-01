"""One app for administrators: review queue, permissions, history, messages, reports.

Global administrators only. Managers of an app use the routes of `administration`,
and nothing here, least of all the refusal numbers, is ever shown to developers.
"""

import re
from datetime import timedelta
from typing import Literal
from uuid import UUID

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import Field

from . import (
    app_notifications,
    app_stats,
    app_visits,
    delegated_messages,
    developers,
)
from .admin_reviews import active_pauses, nicknames
from .administration import audit, next_offset, offset, operator
from .review_items import difference, pending
from .sessions import now

router = APIRouter(prefix="/api/admin")
# Opening a page and starting a decision are written down too, but change nothing.
NOT_HISTORY = [
    "app.view",
    *(
        "app.request." + action
        for action in (
            "approve",
            "reject",
            "suspend",
            "restore",
            "accept-change",
            "reject-change",
            "reviewed",
            "unreviewed",
        )
    ),
]
SPECIAL = ("school:students:read", "messages:moderated", "messages:images")
BASIC = frozenset({"openid", "profile", "offline_access"})
Kind = Literal[
    "app", "app_change", "mini", "mini_change", "action", "widget", "template", "device"
]


async def create_indexes(db):
    app_stats.create_indexes(db)
    app_visits.create_indexes(db)
    db.admin_audit.create_index(
        [("app_id", 1), ("at", -1)],
        partialFilterExpression={"app_id": {"$exists": True}},
    )


def opened(request, key, section):
    """(state, app row) for a global administrator; every look is written down."""
    state, actor = operator(request)
    row = state.db.web_apps.find_one({"_id": str(key)})
    if not row:
        raise HTTPException(404, "Application not found")
    audit(state, actor, "app.view", key, section=section)
    return state, row


@router.get("/review-queue")
def review_queue(
    request: Request,
    kind: Kind | None = None,
    after: str = "",
    limit: int = Query(40, ge=1, le=100),
):
    """Everything that waits for a decision, longest waiting first."""
    state, actor = operator(request)
    db = state.db
    start = offset(after)
    rows = [item for item in pending(db) if kind in (None, item["kind"])]
    page = rows[start : start + limit + 1]
    found = {
        app["_id"]: app
        for app in db.web_apps.find(
            {"_id": {"$in": [item["app_id"] for item in page]}}, {"name": 1, "owner": 1}
        )
    }
    names = nicknames(db, {app.get("owner") for app in found.values()})
    audit(state, actor, "review_queue.view", "review_queue")

    def present(item):
        app = found.get(item["app_id"], {})
        return {
            **item,
            "app_name": app.get("name", ""),
            "owner": names.get(app.get("owner"), ""),
        }

    return {
        "items": [present(item) for item in page[:limit]],
        "next": next_offset(start, limit, page),
        "total": len(rows),
    }


# History


def plain(value):
    """Ids become text, inside lists and dictionaries too."""
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [plain(item) for item in value]
    return value


def sides(row, names):
    """`before` and `after`; entries of earlier releases kept them in other fields."""
    if "before" in row or "after" in row:
        return row.get("before"), row.get("after")
    if row["action"].endswith("_manager"):
        value = {"managers": names.get(row.get("manager"), "")}
        added = row["action"].endswith(".add_manager")
        return (None, value) if added else (value, None)
    before = {
        k.removeprefix("before_"): v for k, v in row.items() if k.startswith("before_")
    }
    after = {
        k.removeprefix("after_"): v for k, v in row.items() if k.startswith("after_")
    }
    if row["action"] == "mini_app.special_scopes":
        after = {"special_scopes": row.get("scopes", [])}
    elif row["action"] == "mini_app.change":
        after = {k: row[k] for k in ("hidden", "position") if row.get(k) is not None}
    return before or None, after or None


@router.get("/apps/{key}/history")
def history(
    key: UUID,
    request: Request,
    after: str = "",
    limit: int = Query(40, ge=1, le=100),
):
    """Submissions and decisions of an app and of everything that belongs to it."""
    state, row = opened(request, key, "history")
    db = state.db
    targets = [row["_id"]]
    for collection in (db.app_actions, db.web_widgets, db.web_app_notice_templates):
        targets += collection.distinct("_id", {"app_id": row["_id"]})
    start = offset(after)
    entries = list(
        db.admin_audit.find(
            {
                "$or": [{"app_id": row["_id"]}, {"target": {"$in": targets}}],
                "action": {"$nin": NOT_HISTORY},
            }
        )
        .sort([("at", -1), ("_id", -1)])
        .skip(start)
        .limit(limit + 1)
    )
    names = nicknames(
        db,
        {
            value
            for entry in entries
            for value in (entry.get("actor"), entry.get("manager"))
            if value
        },
    )
    items = []
    for entry in entries[:limit]:
        before, changed = sides(entry, names)
        items.append(
            {
                "at": entry["at"],
                "actor": names.get(entry.get("actor")) or None,
                "action": entry["action"],
                "target": entry["target"],
                "reason": entry.get("reason") or None,
                "before": plain(before),
                "after": plain(changed),
            }
        )
    return {"items": items, "next": next_offset(start, limit, entries)}


# Permissions


def connected(db, row):
    """What each student who signed in with the app allowed last, by user id."""
    client = row["_id"]
    removed = {
        entry["_id"]: entry["at"]
        for entry in db.web_disconnected.find(
            {"_id": {"$regex": ":" + re.escape(client) + "$"}}
        )
    }
    latest: dict = {}
    for event in db.audit.find(
        {"event": "consent.granted", "client_id": client},
        {"user_id": 1, "scopes": 1, "at": 1},
    ).sort("at", -1):
        latest.setdefault(event.get("user_id"), event)
    result = {}
    for user, event in latest.items():
        ended = removed.get(f"{user}:{client}")
        if user and not (ended and (not event.get("at") or event["at"] <= ended)):
            result[user] = set(event.get("scopes") or ())
    return result


def grants_of(db, app_id):
    """Who switched each special permission on, when and why, from the history."""
    found: dict = {}
    entries = db.admin_audit.find(
        {
            "target": app_id,
            "action": {"$in": ["mini_app.special_scopes", "mini_app.approve"]},
        }
    ).sort("at", 1)
    for entry in entries:
        if entry["action"] == "mini_app.special_scopes":
            scopes = entry.get("scopes", [])
        elif "special_scopes" in (entry.get("after") or {}):
            scopes = entry["after"]["special_scopes"]
        else:
            continue
        found = {scope: found.get(scope, entry) for scope in scopes}
    return found


def said(reason):
    """A reason of only punctuation, such as a dash, explains nothing."""
    return reason if re.search(r"\w", reason or "") else ""


@router.get("/apps/{key}/permissions")
def permissions(key: UUID, request: Request):
    """Everything the app can reach, where each permission comes from and why."""
    state, row = opened(request, key, "permissions")
    db = state.db
    catalog = developers.catalog(state)
    mini = row.get("mini") or {}
    special = row.get("special_scopes", [])
    widgets = list(db.web_widgets.find({"app_id": row["_id"]}).sort("key", 1))
    used = {
        scope
        for scope in (*row.get("scopes", []), *mini.get("scopes", []))
        if scope.startswith("app.")
    }
    actions = {
        action["_id"]: action
        for action in db.app_actions.find({"_id": {"$in": list(used)}})
    }
    providers = {
        app["_id"]: app.get("name", "")
        for app in db.web_apps.find(
            {"_id": {"$in": [action["app_id"] for action in actions.values()]}},
            {"name": 1},
        )
    }
    allowed = list(connected(db, row).values())

    def item(scope, source, reason="", *, optional=False, count=None, origin=None):
        action = actions.get(scope)
        entry = catalog.get(scope) or action or {}
        if action:
            origin = origin or providers.get(action["app_id"])
            source = "action" if source == "login" else source
        return {
            "scope": scope,
            "source": source,
            "reason": said(reason),
            # Nobody has to explain the sign-in itself.
            "basic": scope in BASIC,
            "optional": optional,
            "sensitive": bool(entry.get("sensitive")) or source == "special",
            "titles": entry.get("titles"),
            "granted_count": count,
            "origin": origin,
        }

    declined = set(mini.get("optional_scopes") or ())
    # The sign-in screen locks what the mini-app cannot work without.
    locked = {k for k, entry in catalog.items() if entry.get("locked")}
    locked |= set(mini.get("scopes", ())) - {"s21:campus"} - declined
    reasons = row.get("scope_reasons") or {}
    items = [
        item(
            scope,
            "login",
            reasons.get(scope, ""),
            optional=scope not in locked,
            count=sum(scope in scopes for scopes in allowed),
        )
        for scope in row.get("scopes", [])
    ]
    mini_reasons = mini.get("scope_reasons") or {}
    items += [
        item(
            scope,
            "mini",
            mini_reasons.get(scope, ""),
            optional=scope in declined,
            # These come with every launch and are not asked about.
            count=None
            if scope in ("openid", "s21:campus")
            else db.mini_consents.count_documents(
                {"app_id": row["_id"], "scopes": scope}
            ),
        )
        for scope in mini.get("scopes", [])
    ]
    for widget in widgets:
        content = (widget.get("live") or widget)["content"]
        items += [
            item(
                scope,
                "widget",
                mini_reasons.get(scope, ""),
                optional=scope in declined,
                origin=(content.get("title") or {}).get("en"),
            )
            for scope in content["scopes"]
            if scope != "openid"
        ]
    given = grants_of(db, row["_id"])
    names = nicknames(db, {entry["actor"] for entry in given.values()})
    for scope in SPECIAL:
        entry = given.get(scope) if scope in special else None
        items.append(
            {
                **item(scope, "special", (entry or {}).get("reason", "")),
                "granted": scope in special,
                "granted_by": (names.get(entry["actor"]) or None) if entry else None,
                "granted_at": entry["at"] if entry else None,
            }
        )
    return {"items": items, "special_scopes": special, "has_mini": bool(mini)}


# Message texts


@router.get("/apps/{key}/templates")
def templates(
    key: UUID,
    request: Request,
    status: Literal["pending", "approved", "rejected", "revoked"] | None = None,
    after: str = "",
    limit: int = Query(40, ge=1, le=100),
):
    state, app = opened(request, key, "templates")
    start = offset(after)
    query = {"app_id": app["_id"], **({"status": status} if status else {})}
    rows = list(
        state.db.web_app_notice_templates.find(query)
        .sort([("created_at", -1), ("_id", -1)])
        .skip(start)
        .limit(limit + 1)
    )
    return {
        "items": [
            app_notifications.reviewed_view(state.db, row) for row in rows[:limit]
        ],
        "next": next_offset(start, limit, rows),
    }


class NewTemplate(app_notifications.TemplateCreate):
    reason: str = Field(min_length=4, max_length=240)


@router.post("/apps/{key}/templates", status_code=201)
def create_template(key: UUID, payload: NewTemplate, request: Request):
    """A text written by an administrator needs no second look: approved at once."""
    state, actor = operator(request)
    db = state.db
    app = db.web_apps.find_one({"_id": str(key), "status": "approved"})
    if not app:
        raise HTTPException(404, "Application not found")
    content = payload.model_dump(mode="json", exclude={"reason"})
    row = app_notifications.template_row(
        key,
        app["owner"],
        content,
        status="approved",
        created_by_admin=True,
        reviewed_by=actor,
        reviewed_at=now(),
        review_reason=payload.reason,
    )
    db.web_app_notice_templates.insert_one(row)
    audit(
        state,
        actor,
        "app_notice.create",
        row["_id"],
        subject=app["owner"],
        app_id=app["_id"],
        reason=payload.reason,
        **difference({}, content),
    )
    return app_notifications.reviewed_view(db, row)


# Use and reports


def deliveries(db, app_id, since):
    """What the bot did with the messages of the app, per day: {day: {status: n}}."""
    result: dict = {}
    for row in db.web_delivery_outbox.find(
        {
            "app_id": app_id,
            "created_at": {"$gte": since},
            "status": {"$in": ["delivered", "suppressed"]},
        },
        {"created_at": 1, "status": 1},
    ):
        day = result.setdefault(row["created_at"].strftime("%Y-%m-%d"), {})
        day[row["status"]] = day.get(row["status"], 0) + 1
    return result


@router.get("/apps/{key}/usage")
def usage(key: UUID, request: Request, days: int = Query(30, ge=1, le=180)):
    """Numbers only, without the students behind them."""
    state, row = opened(request, key, "usage")
    db = state.db
    app_id = row["_id"]
    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    since = today - timedelta(days=days - 1)
    table: dict = {}

    def add(day, name, value):
        empty = dict.fromkeys(
            ("accepted", "refused", "blocked", "delivered", "suppressed"), 0
        )
        table.setdefault(day, empty)[name] += value

    for counted in db.app_message_stats.find(
        {"app_id": app_id, "day": {"$gte": since.strftime("%Y-%m-%d")}}
    ):
        for name in ("accepted", "refused", "blocked"):
            add(counted["day"], name, counted.get(name, 0))
    for day, statuses in deliveries(db, app_id, since).items():
        for name, value in statuses.items():
            add(day, name, value)
    people = set(connected(db, row))
    people |= {
        str(user) for user in db.mini_consents.distinct("user_id", {"app_id": app_id})
    }
    return {
        "consents": len(people),
        "testers": db.web_test_invites.count_documents(
            {"app_id": app_id, "status": "accepted"}
        ),
        "blocks": db.user_blocks.count_documents(
            {"blocked_kind": "app", "blocked_id": app_id}
        ),
        "limits": {
            **delegated_messages.LIMITS,
            "notices_per_app": app_notifications.PER_APP,
            "notices_per_recipient": app_notifications.PER_RECIPIENT,
        },
        "days": [{"day": day, **table[day]} for day in sorted(table, reverse=True)],
    }


@router.get("/apps/{key}/statistics", response_model=app_visits.Statistics)
def statistics(
    key: UUID,
    request: Request,
    days: app_visits.Period = app_visits.Period.month,
):
    """Visits of the app, with exact numbers."""
    state, row = opened(request, key, "statistics")
    return app_visits.statistics(state.db, row["_id"], days, exact=True)


@router.get("/apps/{key}/reports")
def reports(key: UUID, request: Request):
    """Open reports about the app, and about students who wrote through it."""
    state, row = opened(request, key, "reports")
    db = state.db
    mini = list(
        db.mini_reports.find({"app_id": row["_id"], "open": True})
        .sort("created_at", -1)
        .limit(200)
    )
    grouped: dict = {}
    for entry in db.peer_reports.find({"app_id": row["_id"], "resolved_at": None}):
        grouped.setdefault(entry["sender_id"], []).append(entry)
    pauses = active_pauses(db)
    names = nicknames(db, {*grouped, *(entry["user_id"] for entry in mini)})
    return {
        "mini": [
            {
                "id": str(entry["_id"]),
                "reporter": names.get(entry["user_id"], ""),
                "reason": entry["reason"],
                "created_at": entry["created_at"],
            }
            for entry in mini
        ],
        "senders": [
            {
                "sender_id": str(sender),
                "nickname": names.get(sender, ""),
                "count": len(entries),
                "reporters": len({entry["reporter_id"] for entry in entries}),
                "paused": sender in pauses,
            }
            for sender, entries in grouped.items()
        ],
    }
