"""Administrator queues: counters, community suggestions, reports and app actions."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import Field

from . import sessions
from .administration import (
    Input,
    Reason,
    action_unavailable,
    audit,
    matching,
    next_offset,
    offset,
    oid,
    operator,
    problem,
    reason_required,
    revision,
    revision_changed,
)
from .sessions import now

router = APIRouter(prefix="/api/admin")
Status = Literal["pending", "approved", "rejected"]


class Decision(Input):
    decision: Literal["approve", "reject"]
    reason: str = Field("", max_length=500)


class ActionDecision(Decision):
    revision: str = Field("", max_length=64)


ACTION_FIELDS = ("app_id", "name", "titles", "descriptions", "sensitive")


def decided(payload):
    """The status a decision leads to; a rejection must say why."""
    if payload.decision == "reject" and len(payload.reason) < 4:
        raise reason_required()
    return "approved" if payload.decision == "approve" else "rejected"


def nicknames(db, ids):
    return {
        u["_id"]: u.get("nickname", "")
        for u in db.user.find({"_id": {"$in": list(ids)}}, {"nickname": 1})
    }


@router.get("/counts")
def counts(request: Request):
    state, _ = operator(request)
    db = state.db
    return dict(
        card_applications=db.physical_cards.count_documents({"status": "submitted"}),
        apps=db.web_apps.count_documents({"status": {"$in": ["pending", "approving"]}}),
        app_changes=db.web_apps.count_documents(
            {"status": "approved", "change": {"$exists": True}}
        ),
        app_actions=db.app_actions.count_documents({"status": "pending"}),
        notification_templates=db.web_app_notice_templates.count_documents(
            {"status": "pending"}
        ),
        community_suggestions=db.community_suggestions.count_documents(
            {"status": "pending"}
        ),
        reports=len(db.peer_reports.distinct("sender_id", {"resolved_at": None}))
        + len(db.mini_reports.distinct("app_id", {"open": True})),
    )


def suggestion_view(row, names):
    return dict(
        id=row["_id"],
        user_id=str(row["user_id"]),
        nickname=names.get(row["user_id"], ""),
        **{
            k: row.get(k)
            for k in (
                "title",
                "link",
                "note",
                "status",
                "reason",
                "created_at",
                "reviewed_at",
            )
        },
    )


@router.get("/community-suggestions")
def suggestions(
    request: Request,
    status: Status = "pending",
    after: str = "",
    limit: int = Query(40, ge=1, le=100),
):
    state, actor = operator(request)
    db = state.db
    start = offset(after)
    rows = list(
        db.community_suggestions.find({"status": status})
        .sort([("created_at", 1), ("_id", 1)])
        .skip(start)
        .limit(limit + 1)
    )
    names = nicknames(db, {r["user_id"] for r in rows})
    audit(state, actor, "community_suggestions.list", "suggestions")
    return dict(
        items=[suggestion_view(r, names) for r in rows[:limit]],
        next=next_offset(start, limit, rows),
    )


@router.post("/community-suggestions/{key}")
def decide_suggestion(key: str, payload: Decision, request: Request):
    state, actor = operator(request)
    status = decided(payload)
    row = state.db.community_suggestions.find_one_and_update(
        {"_id": key, "status": "pending"},
        {
            "$set": {
                "status": status,
                "reason": payload.reason,
                "reviewed_by": actor,
                "reviewed_at": now(),
            }
        },
    )
    if not row:
        raise action_unavailable()
    audit(
        state,
        actor,
        "community_suggestion." + payload.decision,
        key,
        subject=row["user_id"],
        before_status="pending",
        after_status=status,
    )


def active_pauses(db):
    return {
        row["_id"]: row
        for row in db.notification_pauses.find({"resolved_by": None})
        if not row.get("until") or row["until"] > now()
    }


@router.get("/reports")
def reports(request: Request, after: str = "", limit: int = Query(40, ge=1, le=100)):
    """Senders with open reports or an open pause."""
    state, actor = operator(request)
    db = state.db
    grouped: dict = {}
    for row in db.peer_reports.find({"resolved_at": None}).sort("created_at", -1):
        grouped.setdefault(row["sender_id"], []).append(row)
    pauses = active_pauses(db)
    senders = list(grouped) + [key for key in pauses if key not in grouped]
    start = offset(after)
    page = senders[start : start + limit + 1]
    entries = [r for key in page[:limit] for r in grouped.get(key, [])[:20]]
    names = nicknames(db, set(page) | {r["reporter_id"] for r in entries})
    app_names = {
        row["_id"]: row.get("name", "")
        for row in db.web_apps.find(
            {"_id": {"$in": [r["app_id"] for r in entries if r.get("app_id")]}},
            {"name": 1},
        )
    }

    def present(key):
        rows = grouped.get(key, [])
        pause = pauses.get(key)
        return dict(
            sender_id=str(key),
            nickname=names.get(key, ""),
            count=len(rows),
            reporters=len({r["reporter_id"] for r in rows}),
            last_report_at=rows[0]["created_at"] if rows else None,
            paused={k: pause.get(k) for k in ("reason", "created_at", "until")}
            if pause
            else None,
            entries=[
                dict(
                    id=str(r["_id"]),
                    reporter=names.get(r["reporter_id"], ""),
                    source=r.get("source"),
                    app=app_names.get(r.get("app_id")),
                    created_at=r["created_at"],
                )
                for r in rows[:20]
            ],
        )

    audit(state, actor, "reports.view", "reports")
    return dict(
        items=[present(key) for key in page[:limit]],
        next=next_offset(start, limit, page),
        mini_apps=mini_app_reports(db),
    )


def mini_app_reports(db):
    """Open reports of mini-apps, grouped by app."""
    grouped: dict = {}
    for row in db.mini_reports.find({"open": True}).sort("created_at", -1).limit(500):
        grouped.setdefault(row["app_id"], []).append(row)
    names = nicknames(db, {r["user_id"] for rows in grouped.values() for r in rows})
    apps = {
        a["_id"]: a.get("name", "")
        for a in db.web_apps.find({"_id": {"$in": list(grouped)}}, {"name": 1})
    }
    return [
        {
            "app_id": app_id,
            "name": apps.get(app_id, ""),
            "count": len(rows),
            "entries": [
                {
                    "id": r["_id"],
                    "reporter": names.get(r["user_id"], ""),
                    "reason": r["reason"],
                    "created_at": r["created_at"],
                }
                for r in rows[:20]
            ],
        }
        for app_id, rows in grouped.items()
    ]


@router.post("/reports/{sender_id}/resolve")
def resolve(sender_id: str, payload: Reason, request: Request):
    state, actor = operator(request)
    db = state.db
    sender = oid(sender_id)
    lifted = db.notification_pauses.update_many(
        {"_id": sender, "resolved_by": None}, {"$set": {"resolved_by": actor}}
    ).modified_count
    closed = db.peer_reports.update_many(
        {"sender_id": sender, "resolved_at": None}, {"$set": {"resolved_at": now()}}
    ).modified_count
    if not lifted and not closed:
        raise problem(409, "nothing_to_resolve", "Nothing is waiting for review.")
    audit(
        state,
        actor,
        "reports.resolve",
        sender,
        subject=sender,
        reason=payload.reason,
        reports=closed,
        pause_lifted=bool(lifted),
    )


def action_view(row, app_names):
    return dict(
        id=row["_id"],
        app_id=row["app_id"],
        app_name=app_names.get(row["app_id"], ""),
        actions=decisions(row),
        revision=revision(row, ACTION_FIELDS),
        **{
            k: row.get(k)
            for k in (
                "name",
                "titles",
                "descriptions",
                "sensitive",
                "status",
                "review_reason",
                "created_at",
                "reviewed_at",
            )
        },
    )


def decisions(row):
    """Rejecting an approved action withdraws it for good."""
    if row["status"] == "pending" and not row.get("withdrawn_at"):
        return ["approve", "reject"]
    return ["reject"] if row["status"] in ("pending", "approved") else []


@router.get("/app-actions")
def app_actions(
    request: Request,
    status: Status = "pending",
    after: str = "",
    limit: int = Query(40, ge=1, le=100),
):
    state, _ = operator(request)
    db = state.db
    start = offset(after)
    rows = list(
        db.app_actions.find({"status": status})
        .sort([("created_at", 1), ("_id", 1)])
        .skip(start)
        .limit(limit + 1)
    )
    app_names = {
        a["_id"]: a.get("name", "")
        for a in db.web_apps.find(
            {"_id": {"$in": [r["app_id"] for r in rows]}}, {"name": 1}
        )
    }
    return dict(
        items=[action_view(r, app_names) for r in rows[:limit]],
        next=next_offset(start, limit, rows),
    )


@router.post("/app-actions/{scope}")
def decide_action(scope: str, payload: ActionDecision, request: Request):
    state, actor = operator(request)
    db = state.db
    status = decided(payload)
    row = db.app_actions.find_one({"_id": scope})
    if not row:
        raise HTTPException(404, "Unknown action")
    if payload.decision not in decisions(row):
        raise action_unavailable()
    if payload.revision != revision(row, ACTION_FIELDS):
        raise revision_changed()
    values = {"status": status, "review_reason": payload.reason, "reviewed_at": now()}
    if row["status"] == "approved":
        sessions.require_recent(request)
        # The scope id stays reserved: earlier grants must not gain a new meaning.
        values["withdrawn_at"] = now()
    if not db.app_actions.update_one(
        {"_id": scope, "status": row["status"], **matching(row, ACTION_FIELDS)},
        {"$set": values},
    ).matched_count:
        raise revision_changed()
    audit(
        state,
        actor,
        "app_action." + payload.decision,
        scope,
        before_status=row["status"],
        after_status=status,
    )
