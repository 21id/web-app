"""Administrator review of mini-apps: listing, hiding, order and special access."""

from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Request
from pydantic import Field
from pymongo.errors import DuplicateKeyError

from . import mini_apps, sessions, sync_clients
from .administration import (
    Input,
    Reason,
    action_unavailable,
    audit,
    difference,
    next_offset,
    offset,
    operator,
    problem,
    reason_required,
    revision,
    revision_changed,
)
from .developers import Problem
from .mini_state import end_mini
from .sessions import now

router = APIRouter(prefix="/api/admin/mini-apps")


def app_or_404(db, key):
    row = mini_apps.mini_app(db, key)
    if not row:
        raise Problem(404, "app_not_found", "Application not found")
    return row


def actions(row):
    waiting = row["mini"]["status"] == "pending" or row["mini"].get("change")
    if not waiting or row["status"] in ("suspended", "rejected"):
        return []
    return ["approve", "reject"] if row["status"] == "approved" else ["reject"]


@router.get("")
def review_list(
    request: Request,
    status: Literal["draft", "pending", "approved", "rejected"] | None = None,
    app: UUID | None = None,
    after: str = "",
    limit: int = Query(40, ge=1, le=100),
):
    state, actor = operator(request)
    db = state.db
    query: dict = {"mini": {"$exists": True}}
    if app:
        query["_id"] = str(app)
    if status == "pending":
        query["$or"] = [
            {"mini.status": "pending"},
            {"mini.change": {"$exists": True}},
        ]
    elif status:
        query["mini.status"] = status
    start = offset(after)
    rows = list(
        db.web_apps.find(query)
        .sort([("mini.position", 1), ("created_at", 1), ("_id", 1)])
        .skip(start)
        .limit(limit + 1)
    )
    page = rows[:limit]
    owners = {
        u["_id"]: u.get("nickname", "")
        for u in db.user.find(
            {"_id": {"$in": [r["owner"] for r in page]}}, {"nickname": 1}
        )
    }
    audit(state, actor, "mini_apps.list", "mini_apps")
    return {
        "items": [
            {
                "id": row["_id"],
                "name": row["name"],
                "icon_url": mini_apps.icon(row),
                "owner": owners.get(row["owner"], ""),
                "app_status": row["status"],
                "mini": mini_apps.view(row["mini"]),
                "special_scopes": row.get("special_scopes", []),
                "actions": actions(row),
                "reports_open": db.mini_reports.count_documents(
                    {"app_id": row["_id"], "open": True}
                ),
            }
            for row in page
        ],
        "next": next_offset(start, limit, rows),
        "total": db.web_apps.count_documents(query),
    }


class Decision(Input):
    decision: Literal["approve", "reject"]
    reason: str = Field("", max_length=500)
    revision: str = Field("", max_length=64)


@router.post("/{key}/decision", status_code=204)
def decide(key: UUID, payload: Decision, request: Request):
    state, actor = operator(request)
    db = state.db
    row = app_or_404(db, key)
    if payload.decision not in actions(row):
        raise action_unavailable()
    mini = row["mini"]
    change = mini.get("change")
    reviewed = change or mini
    if payload.revision != revision(reviewed, mini_apps.CONTENT):
        raise revision_changed()
    approve = payload.decision == "approve"
    if not approve and len(payload.reason) < 4:
        raise reason_required()
    values: dict = {
        "mini.review_reason": payload.reason,
        "mini.reviewed_at": now(),
    }
    if approve:
        # Saved with the decision, so a Hydra failure cannot lose it.
        values["client_sync"] = str(uuid4())
    unset = {}
    moved = False
    if change:
        unset["mini.change"] = ""
        if approve:
            values |= {"mini." + k: v for k, v in mini_apps.content_of(change).items()}
            # The administrator trusted the code behind one address, not a new one.
            moved = (mini["source"], mini["url"]) != (change["source"], change["url"])
            if moved:
                unset["special_scopes"] = ""
    else:
        values["mini.status"] = "approved" if approve else "rejected"
        if approve and mini.get("position") is None:
            last = db.web_apps.find_one(
                {"mini.position": {"$type": "number"}}, sort=[("mini.position", -1)]
            )
            values["mini.position"] = last["mini"]["position"] + 1 if last else 0
    # The reviewed content must still be the stored content.
    prefix = "mini.change." if change else "mini."
    query = {
        "_id": row["_id"],
        "mini.status": mini["status"],
        **{prefix + k: reviewed.get(k) for k in mini_apps.CONTENT},
    }
    try:
        if not db.web_apps.update_one(
            query, {"$set": values, **({"$unset": unset} if unset else {})}
        ).matched_count:
            raise revision_changed()
    except DuplicateKeyError:
        raise problem(409, "slug_taken", "This short name is taken") from None
    if approve:
        sync_clients.sync_client(state, row["_id"])
    if moved:
        end_mini(db, app_id=row["_id"])
    if change:
        live, asked = mini_apps.content_of(mini), mini_apps.content_of(change)
        # A refused edit leaves the live settings as they were.
        diff = difference(live, asked) if approve else difference(asked, live)
        if moved and row.get("special_scopes"):
            diff["before"]["special_scopes"] = row["special_scopes"]
            diff["after"]["special_scopes"] = []
    else:
        diff = difference({"status": mini["status"]}, {"status": values["mini.status"]})
    audit(
        state,
        actor,
        "mini_app." + payload.decision,
        key,
        subject=row["owner"],
        app_id=row["_id"],
        change=bool(change),
        reason=payload.reason,
        **diff,
    )
    mini_apps.notify_host(state)


class Change(Input):
    hidden: bool | None = None
    reason: str = Field("", max_length=500)
    position: int | None = Field(None, ge=0, le=100000)


@router.patch("/{key}", status_code=204)
def change(key: UUID, payload: Change, request: Request):
    state, actor = operator(request)
    row = app_or_404(state.db, key)
    values: dict = {}
    if payload.hidden is not None:
        if payload.hidden and len(payload.reason) < 4:
            raise reason_required()
        values["mini.hidden"] = payload.hidden
        values["mini.hidden_reason"] = payload.reason if payload.hidden else ""
    if payload.position is not None:
        values["mini.position"] = payload.position
    if not values:
        raise problem(422, "nothing_to_change", "Nothing to change")
    state.db.web_apps.update_one({"_id": row["_id"]}, {"$set": values})
    fields = {name.removeprefix("mini."): value for name, value in values.items()}
    audit(
        state,
        actor,
        "mini_app.change",
        key,
        subject=row["owner"],
        app_id=row["_id"],
        reason=payload.reason,
        **difference({"hidden": False, "hidden_reason": "", **row["mini"]}, fields),
    )
    mini_apps.notify_host(state)


class Special(Reason):
    scopes: list[
        Literal["school:students:read", "messages:moderated", "messages:images"]
    ] = Field(max_length=3)


@router.put("/{key}/special-scopes", status_code=204)
def special_scopes(key: UUID, payload: Special, request: Request):
    state, actor = operator(request)
    sessions.require_recent(request)
    row = state.db.web_apps.find_one({"_id": str(key)})
    if not row:
        raise Problem(404, "app_not_found", "Application not found")
    scopes = list(dict.fromkeys(payload.scopes))
    before = row.get("special_scopes", [])
    # Every app may send messages; the other two work only inside a mini-app.
    if not row.get("mini") and set(scopes) - set(before) - {"messages:images"}:
        raise problem(
            409, "mini_app_required", "Only a mini-app can use this permission."
        )
    state.db.web_apps.update_one(
        {"_id": row["_id"]}, {"$set": {"special_scopes": scopes}}
    )
    # Sessions carry their scopes; a removed grant must not survive in one.
    if set(before) - set(scopes):
        end_mini(state.db, app_id=row["_id"])
    audit(
        state,
        actor,
        "mini_app.special_scopes",
        key,
        subject=row["owner"],
        app_id=row["_id"],
        scopes=scopes,
        reason=payload.reason,
        before={"special_scopes": before},
        after={"special_scopes": scopes},
    )


@router.post("/{key}/reports/resolve", status_code=204)
def resolve_reports(key: UUID, payload: Reason, request: Request):
    state, actor = operator(request)
    closed = state.db.mini_reports.update_many(
        {"app_id": str(key), "open": True},
        {"$set": {"open": False, "resolved_by": actor, "resolved_at": now()}},
    ).modified_count
    if not closed:
        raise problem(409, "nothing_to_resolve", "Nothing is waiting for review.")
    audit(
        state,
        actor,
        "mini_app.reports.resolve",
        key,
        app_id=str(key),
        reason=payload.reason,
        reports=closed,
    )
