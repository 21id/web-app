"""Shared, server-side resource authorization and audit trails."""

from itertools import islice
from typing import Literal
from uuid import UUID

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from . import apps, cards, developers
from .sessions import current, now

router = APIRouter(prefix="/api/admin")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def global_role(state, actor):
    return str(actor) in getattr(state.settings, "global_admin_ids", "").replace(
        " ", ""
    ).split(",")


def operator(request, *, required=True):
    state = request.app.state
    actor = current(request)[2]["_id"]
    if required and not global_role(state, actor):
        raise HTTPException(403, "Global administrator access required")
    return state, actor


def audit(state, actor, action, target, **details):
    state.db.admin_audit.insert_one(
        dict(actor=actor, action=action, target=str(target), at=now(), **details)
    )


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
    number: int = Field(ge=0, le=999, strict=True)


@router.get("/card-settings")
def card_settings(request: Request):
    state, _ = operator(request)
    db = state.db
    return dict(
        campuses=[
            dict(name=row["_id"], number=row["number"], code=row["code"])
            for row in db.web_campuses.find().sort("number", 1)
        ],
        waves=list(
            db.web_waves.find({}, {"_id": 0, "campus": 1, "wave": 1, "number": 1}).sort(
                [("campus", 1), ("number", 1)]
            )
        ),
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
    if not db.user.find_one(
        {"campus.short_name": payload.campus, "wave_name": payload.wave}, {"_id": 1}
    ):
        raise HTTPException(
            404, "Campus and wave not found in School 21 student records"
        )
    try:
        cards.configure(db, payload.campus, payload.code, payload.wave, payload.number)
    except ValueError:
        raise HTTPException(409, "Campus already has a different code") from None
    except DuplicateKeyError:
        raise HTTPException(
            409, "Campus code or wave number is already assigned"
        ) from None
    audit(state, actor, "cards.configure_wave", payload.campus, wave=payload.wave)


@router.get("/audit")
def recent(request: Request):
    state, _ = operator(request)
    return [
        dict(actor=str(r["actor"]), action=r["action"], target=r["target"], at=r["at"])
        for r in state.db.admin_audit.find().sort("at", -1).limit(80)
    ]


@router.get("/students")
def students(request: Request, q: str = "", after: str = ""):
    state, actor = operator(request)
    db = state.db
    import re

    query: dict = {}
    term = q.strip()[:64]
    if term:
        search = {"$regex": re.escape(term.lstrip("@")), "$options": "i"}
        profiles = [
            r["_id"]
            for r in db.web_profiles.find(
                {"$or": [{"name": search}, {"surname": search}]}
            ).limit(500)
        ]
        conditions: list[dict] = [
            {k: search} for k in ("nickname", "name", "surname", "telegram_username")
        ] + [{"_id": {"$in": profiles}}]
        if term.isdigit() and len(term) <= 16:
            conditions.append({"telegram_id": int(term)})
        query["$or"] = conditions
    if after:
        query["_id"] = {"$gt": oid(after)}
    audit(state, actor, "directory.search", "students")
    result = []
    for u in db.user.find(query).sort("_id", 1).limit(40):
        uid = u["_id"]
        p = db.web_profiles.find_one({"_id": uid}) or {}
        result.append(
            dict(
                id=str(uid),
                nickname=u["nickname"],
                verified=u.get("is_verified", False),
                campus=(u.get("campus") or {}).get("short_name", ""),
                memberships=[
                    c.get("title") or c["community_id"]
                    for c in db.chat.find(
                        {"community_id": {"$in": u.get("communities", [])}}
                    )
                ],
                telegram_id=u.get("telegram_id"),
                photo=photo(state, p.get("photo")),
                **{
                    k: p.get(k) or u.get(k) or ""
                    for k in ("name", "surname", "phone_number", "personal_email")
                },
            )
        )
    return result


@router.get("/students/{key}")
def activity(key: str, request: Request):
    state, actor = operator(request)
    db = state.db
    uid = oid(key)
    u = db.user.find_one({"_id": uid})
    if not u:
        raise HTTPException(404, "Unknown student")
    audit(state, actor, "student.view", uid)
    return dict(
        events=events(db.student_events.find({"subject": uid}).sort("at", -1))
        + events(db.audit.find({"user_id": key}).sort("at", -1))
        + events(db.admin_audit.find({"target": key}).sort("at", -1)),
        pending=[
            dict(method=r["method"], expires_at=r["expires_at"])
            for r in db.web_logins.find(
                {"nickname": u["nickname"], "expires_at": {"$gt": now()}}
            )
        ],
        attempts=[
            {
                k: r.get(k)
                for k in ("method", "status", "created_at", "delivered", "fail_reason")
            }
            for r in db.auth_attempt.find({"user_id": key})
            .sort("created_at", -1)
            .limit(30)
        ],
        migration=bool(
            db.student_pending_migrations.find_one(
                {"subject": uid, "status": "pending", "expires_at": {"$gt": now()}}
            )
        ),
    )


class StudentChange(Input):
    action: Literal[
        "telegram", "verify", "invalidate", "cancel_auth", "cancel_migration"
    ]
    telegram_id: int | None = Field(None, strict=True, gt=0, lt=2**52)
    reason: str = Field(min_length=4, max_length=240)


@router.post("/students/{key}")
def change(key: str, payload: StudentChange, request: Request):
    state, actor = operator(request)
    db = state.db
    uid = oid(key)
    user = db.user.find_one({"_id": uid})
    if not user:
        raise HTTPException(404, "Unknown student")
    action = payload.action
    if action in ("telegram", "invalidate", "verify") and global_role(state, uid):
        raise HTTPException(
            403, "Manage administrator identities through deployment settings"
        )
    audit(state, actor, "student.request." + action, uid, reason=payload.reason)
    if action == "telegram":
        prior = user.get("telegram_id")
        try:
            updated = db.user.update_one(
                {"_id": uid, "telegram_id": prior},
                {
                    "$set": {"telegram_id": payload.telegram_id},
                    "$unset": {"telegram_username": ""},
                },
            )
        except DuplicateKeyError:
            raise HTTPException(409, "Telegram account already linked") from None
        if not updated.matched_count:
            raise HTTPException(409, "Student changed. Reload.")
        db.community_id_refresh.update_one(
            {"_id": uid},
            {
                "$set": {"status": "pending", "updated_at": now()},
                "$inc": {"revision": 1},
                "$unset": {"claim": "", "claimed_at": ""},
            },
            upsert=True,
        )
    if action in ("verify", "invalidate"):
        db.user.update_one(
            {"_id": uid},
            {
                "$set": {"is_verified": action == "verify", "verified_at": now()},
                "$unset": {"invite_otp": "", "invite_expires_at": ""},
            },
        )
    if action in ("cancel_auth", "invalidate", "telegram"):
        db.auth_attempt.update_many(
            {
                "user_id": key,
                "completed": False,
                "status": {"$in": ["pending", "approved"]},
            },
            {
                "$set": {
                    "status": "locked",
                    "fail_reason": "not_me",
                    "completed": True,
                    "tries_left": 0,
                }
            },
        )
        db.web_logins.delete_many({"nickname": user["nickname"]})
        db.web_handoffs.delete_many({"subject": uid})
        db.web_links.delete_many({"subject": uid})
        db.web_onboarding.delete_many(
            {"nickname": user["nickname"], "status": "pending"}
        )
        db.auth_qr.update_many(
            {"subject": key, "state": "approved"}, {"$set": {"state": "denied"}}
        )
    if action in ("telegram", "invalidate"):
        db.web_devices.update_many(
            {"members." + key: {"$exists": True}}, {"$unset": {"members." + key: ""}}
        )
    if action != "verify":
        for kind in (
            ["auth", "migration"]
            if action in ("telegram", "invalidate")
            else [action.removeprefix("cancel_")]
        ):
            db.student_cancellations.insert_one(
                dict(subject=uid, kind=kind, status="pending", created_at=now())
            )
    audit(state, actor, "student." + action, uid)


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
        manager=target,
    )


@router.get("/apps")
def applications(request: Request, scope: Literal["assigned", "global"] | None = None):
    state, actor = operator(request, required=scope == "global")
    db = state.db
    query = (
        {}
        if scope != "assigned" and global_role(state, actor)
        else {"$or": [{"owner": actor}, {"manager_ids": actor}]}
    )
    return [present_application(db, actor, row) for row in db.web_apps.find(query)]


def present_application(db, actor, row):
    item = developers.present(db, row)
    item.update(
        managers=names(db, row.get("manager_ids", [])),
        owner=actor == row.get("owner"),
        change=row.get("change"),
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
    return present_application(state.db, actor, row)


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
    if row["status"] != "approved":
        raise HTTPException(409, "Edit pending applications on the student apps page")
    state.db.web_apps.update_one(
        {"_id": str(key), "status": "approved"},
        {"$set": {"change": payload.model_dump()}},
    )
    audit(state, actor, "app.change_request", key)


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
):
    state, actor = operator(request)
    row = app_row(state, actor, key)
    status = row["status"]
    path = "/admin/clients/" + str(key)
    audit(state, actor, "app.request." + action, key)
    query = {"_id": str(key), "status": status}
    update = {}
    try:
        if action == "approve" and status in ("pending", "approving"):
            developers.check_scopes(state, row["scopes"])
            apps.approve(state.db, state.hydra, str(key))
        elif action in ("reviewed", "unreviewed") and status == "approved":
            apps.set_security_review(state.hydra, str(key), action == "reviewed")
            update = {"$set": {"security_reviewed": action == "reviewed"}}
        elif action == "reject" and status == "pending":
            update = {"$set": {"status": "rejected", "test_enabled": False}}
        elif action == "suspend" and status == "approved":
            state.hydra.delete(path).raise_for_status()
            update = {
                "$set": {
                    "status": "suspended",
                    "test_enabled": False,
                    "security_reviewed": False,
                }
            }
        elif action == "restore" and status == "suspended":
            state.hydra.post(
                "/admin/clients", json=apps.client_definition(row, str(key))
            ).raise_for_status()
            update = {
                "$set": {
                    "status": "approved",
                    "test_enabled": bool(row.get("test_client_id")),
                }
            }
        elif (
            action in ("accept-change", "reject-change")
            and status == "approved"
            and row.get("change")
        ):
            query["change"] = row["change"]
            update = {"$unset": {"change": ""}}
            if action == "accept-change":
                developers.check_scopes(state, row["change"]["scopes"])
                state.hydra.put(
                    path, json=apps.client_definition(row["change"], str(key))
                ).raise_for_status()
                update["$set"] = {**row["change"], "security_reviewed": False}
        else:
            raise HTTPException(409, "This review action is unavailable")
    except ValueError, apps.httpx.HTTPError:
        raise HTTPException(
            502, "OAuth registration failed. Check the client in Hydra."
        ) from None
    if update and not state.db.web_apps.update_one(query, update).matched_count:
        raise HTTPException(409, "Application changed. Reload before reviewing.")
    if action in ("reject", "suspend", "accept-change"):
        state.db.web_test_tokens.delete_one({"_id": str(key)})
    audit(state, actor, "app." + action, key)
