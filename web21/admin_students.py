"""Student directory for global administrators and School 21 re-sync requests."""

from datetime import date
from typing import Annotated, Literal
from uuid import uuid4

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from . import campuses_public, face, sessions
from .administration import (
    Input,
    Reason,
    audit,
    changes,
    day_range,
    events,
    global_role,
    oid,
    operator,
    photo,
    problem,
    student_search,
)
from .cards import is_staff, parallel_kind, parallel_query
from .directory import tribe_condition
from .mini_state import end_mini
from .sessions import now

router = APIRouter(prefix="/api/admin")
ACTIVE = ["pending", "processing"]


async def indexes(db):
    db.student_sync_jobs.create_index(
        "user_id",
        unique=True,
        partialFilterExpression={"status": {"$in": ACTIVE}},
        name="one_active_job_per_user",
    )
    db.student_sync_jobs.create_index([("status", 1), ("created_at", 1)])
    db.invitation_requests.create_index([("user_id", 1), ("created_at", -1)])
    db.user.create_index([("campus.short_name", 1), ("wave_name", 1), ("_id", 1)])
    for field in ("wave_name", "parallel", "verified_at"):
        db.user.create_index([(field, 1), ("_id", 1)])
    db.web_school_tribe_memberships.create_index("tribe_name")
    db.web_tribes.create_index("name")


YesNo = Literal["yes", "no"] | None


def object_ids(values):
    return [ObjectId(v) for v in values if ObjectId.is_valid(v)]


class StudentSearch(BaseModel):
    """Every filter narrows the others."""

    q: str = ""
    campus: str = Field("", max_length=80)
    wave: str = Field("", max_length=80)
    parallel: Literal["intensive", "core"] | None = None
    tribe: str = Field("", max_length=120)
    status: Literal["verified", "unverified", "bot_blocked"] | None = None
    telegram: YesNo = None
    passkey: YesNo = None
    face: YesNo = None
    card: YesNo = None
    owner: YesNo = None
    community: YesNo = None
    registered_from: date | None = None
    registered_to: date | None = None
    after: str = ""
    limit: int = Field(40, ge=1, le=100)


def student_query(db, search: StudentSearch) -> dict:
    conditions: list[dict] = []
    if search.q.strip():
        conditions.append(student_search(db, search.q))
    if search.campus:
        conditions.append({"campus.short_name": search.campus})
    if search.wave:
        conditions.append({"wave_name": search.wave})
    if search.parallel:
        conditions.append({"parallel": parallel_query(search.parallel)})
    if search.tribe:
        conditions.append(tribe_condition(db, search.tribe))
    if search.status == "bot_blocked":
        conditions.append({"bot_blocked_at": {"$ne": None}})
    elif search.status:
        verified = search.status == "verified"
        conditions.append({"is_verified": True if verified else {"$ne": True}})
    if search.telegram:
        linked = search.telegram == "yes"
        conditions.append({"telegram_id": {"$ne": None} if linked else None})
    if search.community:
        member = search.community == "yes"
        conditions.append({"communities.0": {"$exists": member}})
    # Facts kept in other collections, read only when asked for.
    held = {
        "passkey": lambda: object_ids(
            db.auth_passkeys.distinct("subject", {"revoked_at": None})
        ),
        "face": lambda: db.web_profiles.distinct(
            "_id", {"face_reference": {"$exists": True}}
        ),
        "card": lambda: db.web_cards.distinct("_id"),
        "owner": lambda: db.web_apps.distinct("owner"),
    }
    for name, holders in held.items():
        if wanted := getattr(search, name):
            conditions.append(
                {"_id": {"$in" if wanted == "yes" else "$nin": holders()}}
            )
    if span := day_range(search.registered_from, search.registered_to):
        conditions.append({"verified_at": span})
    return {"$and": conditions} if conditions else {}


def summary(user, profile):
    return dict(
        id=str(user["_id"]),
        nickname=user.get("nickname", ""),
        account_type=user.get("account_type"),
        name=profile.get("name") or user.get("name") or "",
        surname=profile.get("surname") or user.get("surname") or "",
        verified=user.get("is_verified", False),
        telegram_linked=bool(user.get("telegram_id")),
        telegram_username=user.get("telegram_username") or "",
        campus=(user.get("campus") or {}).get("short_name", ""),
        wave=user.get("wave_name") or "",
        parallel=parallel_kind(user.get("parallel")),
        school_synced_at=user.get("school_synced_at"),
    )


@router.get("/students")
def students(request: Request, search: Annotated[StudentSearch, Query()]):
    state, actor = operator(request)
    db = state.db
    query = student_query(db, search)
    after, limit = search.after, search.limit
    total = db.user.count_documents(query)
    page = {"$and": [query, {"_id": {"$gt": oid(after)}}]} if after else query
    rows = list(db.user.find(page).sort("_id", 1).limit(limit + 1))
    more = len(rows) > limit
    rows = rows[:limit]
    profiles = {
        p["_id"]: p
        for p in db.web_profiles.find(
            {"_id": {"$in": [u["_id"] for u in rows]}}, {"name": 1, "surname": 1}
        )
    }
    audit(state, actor, "students.list", "students")
    return dict(
        items=[summary(u, profiles.get(u["_id"], {})) for u in rows],
        next=str(rows[-1]["_id"]) if more else None,
        total=total,
    )


def shown_campuses(db, names):
    """The stored campus names admin lists offer: the publicly shown campuses,
    or every name when the data holds none of them."""
    resolve = campuses_public._resolver(db)
    shown = set()
    for name in names:
        index = resolve(name)
        if (
            index is not None
            and campuses_public.STATIC[index]["slug"] in campuses_public.SHOWN
        ):
            shown.add(name)
    return shown or set(names)


@router.get("/students/facets")
def facets(request: Request):
    state, _ = operator(request)
    users = state.db.user

    def count(**group):
        return users.aggregate(
            [{"$group": {"_id": group, "count": {"$sum": 1}}}, {"$sort": {"_id": 1}}]
        )

    waves = [
        dict(value=r["_id"]["wave"], campus=r["_id"].get("campus"), count=r["count"])
        for r in count(campus="$campus.short_name", wave="$wave_name")
        if r["_id"].get("wave")
    ]
    campuses = [
        dict(value=r["_id"]["campus"], count=r["count"])
        for r in count(campus="$campus.short_name")
        if r["_id"].get("campus")
    ]
    shown = shown_campuses(state.db, [r["value"] for r in campuses])
    tribes = {
        *state.db.web_tribes.distinct("name"),
        *state.db.web_school_tribe_memberships.distinct(
            "tribe_name", {"expires_at": {"$gt": now()}}
        ),
    }
    return dict(
        tribes=sorted(t for t in tribes if t),
        campuses=sorted(
            (r for r in campuses if r["value"] in shown), key=lambda r: r["value"]
        ),
        waves=sorted(
            (r for r in waves if r["campus"] in shown),
            key=lambda r: (r["campus"] or "", r["value"]),
        ),
        parallels=[
            dict(
                value=kind,
                count=users.count_documents({"parallel": parallel_query(kind)}),
            )
            for kind in ("intensive", "core")
        ],
    )


def student_actions(state, db, user):
    """The `StudentChange` actions that make sense for this account now."""
    uid = user["_id"]
    migration = db.student_pending_migrations.find_one(
        {"subject": uid, "status": "pending", "expires_at": {"$gt": now()}}, {"_id": 1}
    )
    result = ["cancel_auth"] + (["cancel_migration"] if migration else [])
    # Administrator identities are managed through deployment settings.
    if not global_role(state, uid):
        verified = user.get("is_verified")
        result += ["telegram", "invalidate" if verified else "verify"]
    return result


def job_view(row):
    return dict(
        id=row["_id"],
        user_id=str(row["user_id"]),
        **{
            k: row.get(k)
            for k in (
                "reason",
                "status",
                "created_at",
                "started_at",
                "finished_at",
                "error_code",
                "before",
                "after",
            )
        },
    )


def student(db, key):
    user = db.user.find_one({"_id": oid(key)})
    if not user:
        raise HTTPException(404, "Unknown student")
    return user


@router.get("/students/{key}")
def detail(key: str, request: Request):
    state, actor = operator(request)
    db = state.db
    user = student(db, key)
    uid = user["_id"]
    profile = db.web_profiles.find_one({"_id": uid}) or {}
    job = next(
        iter(
            db.student_sync_jobs.find({"user_id": uid}).sort("created_at", -1).limit(1)
        ),
        None,
    )
    audit(state, actor, "student.view", uid, subject=uid)
    return dict(
        **summary(user, profile),
        telegram_id=user.get("telegram_id"),
        phone_number=profile.get("phone_number") or user.get("phone_number") or "",
        personal_email=profile.get("personal_email")
        or user.get("personal_email")
        or "",
        photo=photo(state, profile.get("photo")),
        memberships=[
            c.get("title") or c["community_id"]
            for c in db.chat.find(
                {"community_id": {"$in": user.get("communities", [])}}
            )
        ],
        sync_job=job_view(job) if job else None,
        actions=student_actions(state, db, user),
        events=events(db.student_events.find({"subject": uid}).sort("at", -1))
        + events(db.audit.find({"user_id": key}).sort("at", -1))
        + events(db.admin_audit.find({"target": key}).sort("at", -1)),
        pending=[
            dict(method=r["method"], expires_at=r["expires_at"])
            for r in db.web_logins.find(
                {"nickname": user["nickname"], "expires_at": {"$gt": now()}}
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


@router.post("/students/{key}/sync", status_code=202)
def sync(key: str, payload: Reason, request: Request):
    """Ask the bot to refresh campus, wave, parallel and status from School 21."""
    state, actor = operator(request)
    db = state.db
    user = student(db, key)
    if is_staff(user):
        raise problem(409, "not_a_student", "Staff accounts have no School 21 data.")
    uid = user["_id"]
    active = {"user_id": uid, "status": {"$in": ACTIVE}}
    job = db.student_sync_jobs.find_one(active)
    if not job:
        job = {
            "_id": str(uuid4()),
            "user_id": uid,
            "requested_by": actor,
            "reason": payload.reason,
            "status": "pending",
            "created_at": now(),
            "started_at": None,
            "finished_at": None,
            "error_code": None,
            "before": None,
            "after": None,
        }
        try:
            db.student_sync_jobs.insert_one(job)
        except DuplicateKeyError:
            job = db.student_sync_jobs.find_one(active)
            if not job:
                raise HTTPException(409, "Student changed. Reload.") from None
        else:
            audit(state, actor, "student.sync", uid, subject=uid, job=job["_id"])
    return dict(job_id=job["_id"])


@router.get("/sync-jobs/{key}")
def sync_job(key: str, request: Request):
    state, _ = operator(request)
    row = state.db.student_sync_jobs.find_one({"_id": key})
    if not row:
        raise HTTPException(404, "Unknown sync job")
    return job_view(row)


class StudentChange(Input):
    action: Literal[
        "telegram", "verify", "invalidate", "cancel_auth", "cancel_migration"
    ]
    telegram_id: int | None = Field(None, strict=True, gt=0, lt=2**52)
    reason: str = Field(min_length=4, max_length=240)


def revoke_factors(state, user, request: Request, actor):
    """No other sign-in method may outlive the Telegram link it came with."""
    db = state.db
    uid = user["_id"]
    if db.auth_passkeys.find_one(
        {"subject": str(uid), "revoked_at": None}, {"_id": 1}
    ) or db.physical_cards.find_one(
        {"subject": uid, "key_ref": {"$type": "string", "$ne": ""}}, {"_id": 1}
    ):
        from .hardware import call

        call(
            state,
            "factors/revoke",
            origin=request,
            actor=actor,
            subject=str(uid),
        )
    face.revoke(db, user)


def refresh_communities(db, uid):
    """Ask the bot to match the memberships with the changed Telegram account."""
    db.community_id_refresh.update_one(
        {"_id": uid},
        {
            "$set": {"status": "pending", "updated_at": now()},
            "$inc": {"revision": 1},
            "$unset": {"claim": "", "claimed_at": ""},
        },
        upsert=True,
    )


def cancel_requests(db, user, kinds):
    """End every pending sign-in and ask the bot to drop its own of these kinds."""
    uid = user["_id"]
    key = str(uid)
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
    end_mini(db, user_id=uid)
    db.web_onboarding.delete_many({"nickname": user["nickname"], "status": "pending"})
    db.auth_qr.update_many(
        {"subject": key, "state": "approved"}, {"$set": {"state": "denied"}}
    )
    request_cancellation(db, uid, kinds)


def request_cancellation(db, uid, kinds):
    for kind in kinds:
        db.student_cancellations.insert_one(
            dict(subject=uid, kind=kind, status="pending", created_at=now())
        )


@router.post("/students/{key}")
def change(key: str, payload: StudentChange, request: Request):
    state, actor = operator(request)
    db = state.db
    user = student(db, key)
    uid = user["_id"]
    action = payload.action
    if action in ("telegram", "invalidate", "verify") and global_role(state, uid):
        raise HTTPException(
            403, "Manage administrator identities through deployment settings"
        )
    if action in ("telegram", "invalidate"):
        sessions.require_recent(request)
    audit(
        state,
        actor,
        "student.request." + action,
        uid,
        subject=uid,
        reason=payload.reason,
    )
    if action in ("telegram", "invalidate"):
        # Before the identity changes: a failure here or in revocation leaves the
        # account as it was, so the administrator can simply retry.
        sessions.end_all(state, user, apps=True)
        revoke_factors(state, user, request, actor)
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
        refresh_communities(db, uid)
    if action in ("verify", "invalidate"):
        db.user.update_one(
            {"_id": uid},
            {
                "$set": {"is_verified": action == "verify", "verified_at": now()},
                "$unset": {"invite_otp": "", "invite_expires_at": ""},
            },
        )
    if action in ("telegram", "invalidate"):
        cancel_requests(db, user, ["auth", "migration"])
    elif action == "cancel_auth":
        cancel_requests(db, user, ["auth"])
    elif action == "cancel_migration":
        request_cancellation(db, uid, ["migration"])
    after = db.user.find_one({"_id": uid}) or {}
    audit(
        state,
        actor,
        "student." + action,
        uid,
        subject=uid,
        **changes(
            {
                "verified": user.get("is_verified", False),
                "telegram_linked": bool(user.get("telegram_id")),
            },
            {
                "verified": after.get("is_verified", False),
                "telegram_linked": bool(after.get("telegram_id")),
            },
        ),
    )
