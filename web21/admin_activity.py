"""What administrators may read about students: history, access, content counts."""

import csv
import io
import time
from datetime import timedelta

from bson import ObjectId
from fastapi import APIRouter, Query, Request, Response
from pydantic import AwareDatetime

from . import sessions
from .admin_students import shown_campuses, student
from .administration import audit, global_role, operator, problem
from .apps import grants
from .cards import display_card
from .directory import parallel_kind, parallel_query
from .security_events import _clean
from .sessions import now

router = APIRouter(prefix="/api/admin")
From = Query(None, alias="from")
To = Query(None, alias="to")
Limit = Query(50, ge=1, le=100)
CSV_ROWS = 5000


async def indexes(db):
    events = db.security_events
    events.create_index([("action", 1), ("outcome", 1), ("at", -1)])
    events.create_index([("action", 1), ("method", 1), ("at", -1)])
    db.auth_attempt.create_index([("user_id", 1), ("created_at", -1)])
    db.auth_attempt.create_index([("status", 1), ("created_at", -1)])
    db.delegated_messages.create_index([("from_user_id", 1), ("created_at", -1)])
    db.delegated_messages.create_index([("to_user_id", 1), ("created_at", -1)])
    db.peer_actions.create_index([("from_user_id", 1), ("created_at", -1)])
    db.peer_actions.create_index([("to_user_id", 1), ("created_at", -1)])
    db.web_delivery_outbox.create_index([("subject", 1), ("created_at", -1)])
    db.peer_reports.create_index([("sender_id", 1), ("created_at", -1)])
    db.peer_reports.create_index([("reporter_id", 1), ("created_at", -1)])
    db.admin_notes.create_index([("subject", 1), ("at", -1)])


def viewed(request, key, what):
    """The administrator and the student; every read of personal data is audited."""
    state, actor = operator(request)
    user = student(state.db, key)
    audit(state, actor, "student.view." + what, user["_id"], subject=user["_id"])
    return state, user


def cursor(after):
    """`<milliseconds>.<id>` as the Mongo filter for older rows."""
    if not after:
        return None
    millis, _, key = after.partition(".")
    if not millis.isdigit() or len(millis) > 14 or not key:
        raise problem(422, "invalid_cursor", "after: invalid")
    stamp = sessions.datetime.fromtimestamp(int(millis) / 1000, sessions.UTC)
    return stamp, ObjectId(key) if ObjectId.is_valid(key) else key


def window(field, start, end, after):
    """Filters on the time field for a date range and a page cursor."""
    clauses = []
    span = {}
    if start:
        span["$gte"] = start
    if end:
        span["$lte"] = end
    if span:
        clauses.append({field: span})
    if after:
        stamp, key = after
        clauses.append(
            {"$or": [{field: {"$lt": stamp}}, {field: stamp, "_id": {"$lt": key}}]}
        )
    return clauses


def page(rows, limit, field="at"):
    """Rows of one page, newest first, and the cursor of the next."""
    rows = sorted(rows, key=lambda r: (r[field], str(r["_id"])), reverse=True)
    last = rows[limit - 1] if len(rows) > limit else None
    token = f"{round(last[field].timestamp() * 1000)}.{last['_id']}" if last else None
    return rows[:limit], token


def fetch(collection, clauses, limit, field="at"):
    query = {"$and": clauses} if len(clauses) > 1 else (clauses[0] if clauses else {})
    return list(
        collection.find(query).sort([(field, -1), ("_id", -1)]).limit(limit + 1)
    )


def ids_of(uid):
    # auth-api and the bot may store the id as a string.
    return [uid, str(uid)]


def people(db, ids):
    wanted = [ObjectId(i) for i in ids if i and ObjectId.is_valid(str(i))]
    return {
        str(u["_id"]): u
        for u in db.user.find(
            {"_id": {"$in": wanted}}, {"nickname": 1, "campus.short_name": 1}
        )
    }


def event_item(state, row, names):
    meta = _clean(row.get("meta"))
    actor = str(row["actor_id"]) if row.get("actor_id") else None
    agent = row.get("user_agent") or ""
    return {
        "id": str(row["_id"]),
        "at": row["at"],
        "action": row["action"],
        "outcome": row.get("outcome", "ok"),
        "service": row.get("service"),
        "method": row.get("method"),
        "reason": meta.get("reason") or meta.get("reason_code"),
        "app": meta.get("client_name") or meta.get("app_name") or meta.get("client_id"),
        "ip": row.get("ip"),
        "device": sessions.device_label(agent) if agent else None,
        "user_agent": agent or None,
        "place": ", ".join(str(meta[k]) for k in ("city", "country") if meta.get(k))
        or None,
        "actor": {
            "id": actor,
            "nickname": names.get(actor, {}).get("nickname", ""),
            "admin": global_role(state, actor),
        }
        if actor
        else None,
        "meta": meta,
    }


def attempt_item(row):
    """An unfinished sign-in: expired attempts leave no security event."""
    context = row.get("context") or {}
    return {
        "id": str(row["_id"]),
        "at": row["at"],
        "action": "auth.signin",
        "outcome": "expired",
        "service": "auth",
        "method": row.get("method"),
        "reason": row.get("fail_reason") or "timeout",
        "app": row.get("client_id") or None,
        "ip": context.get("ip") or None,
        "device": context.get("device") or None,
        "user_agent": None,
        "place": ", ".join(context[k] for k in ("city", "country") if context.get(k))
        or None,
        "actor": None,
        "meta": {},
    }


def sign_in_page(state, *, subjects, outcome, method, start, end, after, limit):
    """Security events merged with attempts that timed out."""
    db = state.db
    token = cursor(after)
    rows: list = []
    if outcome != "expired":
        clauses: list = [{"action": "auth.signin"}]
        if subjects is not None:
            clauses.append({"subject_id": {"$in": subjects}})
        if outcome:
            clauses.append({"outcome": outcome})
        if method:
            clauses.append({"method": method})
        clauses += window("at", start, end, token)
        rows = fetch(db.security_events, clauses, limit)
    if outcome in (None, "expired"):
        clauses = [
            {
                "$or": [
                    {"status": "expired"},
                    {"status": "pending", "expires_at": {"$lte": now()}},
                ]
            }
        ]
        if subjects is not None:
            clauses.append({"user_id": {"$in": [str(s) for s in subjects]}})
        if method:
            clauses.append({"method": method})
        clauses += window("created_at", start, end, token)
        rows += [
            {**r, "at": r["created_at"], "attempt": True}
            for r in fetch(db.auth_attempt, clauses, limit, "created_at")
        ]
    rows, next_token = page(rows, limit)
    names = people(
        db,
        {r.get("actor_id") for r in rows}
        | {r.get("subject_id") or r.get("user_id") for r in rows},
    )

    def present(row):
        item = (
            attempt_item(row) if row.get("attempt") else event_item(state, row, names)
        )
        subject = str(row.get("subject_id") or row.get("user_id") or "")
        who = names.get(subject)
        item["student"] = (
            {
                "id": subject,
                "nickname": who.get("nickname", ""),
                "campus": (who.get("campus") or {}).get("short_name", ""),
            }
            if who
            else None
        )
        return item

    return {"items": [present(r) for r in rows], "next": next_token}


Outcome = Query(None, pattern="^(ok|failed|denied|expired)$")
Method = Query(None, max_length=40)


@router.get("/sign-ins")
def all_sign_ins(
    request: Request,
    outcome: str | None = Outcome,
    method: str | None = Method,
    campus: str | None = Query(None, max_length=80),
    start: AwareDatetime | None = From,
    end: AwareDatetime | None = To,
    after: str = Query("", max_length=80),
    limit: int = Limit,
):
    state, actor = operator(request)
    subjects = None
    if campus:
        ids = [
            u["_id"]
            for u in state.db.user.find({"campus.short_name": campus}, {"_id": 1})
        ]
        subjects = ids + [str(i) for i in ids]
    audit(state, actor, "sign_ins.list", "sign_ins")
    return sign_in_page(
        state,
        subjects=subjects,
        outcome=outcome,
        method=method,
        start=start,
        end=end,
        after=after,
        limit=limit,
    )


@router.get("/students/{key}/sign-ins")
def sign_ins(
    key: str,
    request: Request,
    outcome: str | None = Outcome,
    method: str | None = Method,
    start: AwareDatetime | None = From,
    end: AwareDatetime | None = To,
    after: str = Query("", max_length=80),
    limit: int = Limit,
):
    state, user = viewed(request, key, "sign_ins")
    return sign_in_page(
        state,
        subjects=ids_of(user["_id"]),
        outcome=outcome,
        method=method,
        start=start,
        end=end,
        after=after,
        limit=limit,
    )


@router.get("/students/{key}/activity")
def activity(
    key: str,
    request: Request,
    action: str | None = Query(None, pattern=r"^[a-z0-9_.]{1,80}$"),
    outcome: str | None = Outcome,
    side: str | None = Query(None, pattern="^(by|to)$"),
    start: AwareDatetime | None = From,
    end: AwareDatetime | None = To,
    after: str = Query("", max_length=80),
    limit: int = Limit,
):
    state, user = viewed(request, key, "activity")
    ids = ids_of(user["_id"])
    done_by = {"actor_id": {"$in": ids}}
    done_to = {"subject_id": {"$in": ids}}
    clauses: list = [
        done_by
        if side == "by"
        else done_to
        if side == "to"
        else {"$or": [done_by, done_to]}
    ]
    if action:
        # A prefix: "auth" covers every auth.* event.
        prefix = action.rstrip(".")
        clauses.append(
            {"$or": [{"action": prefix}, {"action": {"$regex": f"^{prefix}\\."}}]}
        )
    if outcome:
        clauses.append({"outcome": outcome})
    clauses += window("at", start, end, cursor(after))
    rows, token = page(fetch(state.db.security_events, clauses, limit), limit)
    names = people(state.db, {r.get("actor_id") for r in rows})
    return {"items": [event_item(state, r, names) for r in rows], "next": token}


@router.get("/students/{key}/sessions")
def device_sessions(key: str, request: Request):
    state, user = viewed(request, key, "sessions")
    uid = str(user["_id"])
    return {
        "items": [
            {
                "id": d["_id"],
                "label": d.get("label", ""),
                "device": sessions.device_label(d.get("label", "")),
                "method": sessions._method(d["members"][uid]),
                "last_seen": d["last_seen"],
                "expires": d["expires"],
            }
            for d in state.db.web_devices.find(sessions.device_filter(user))
            if uid in d["members"]
        ]
    }


@router.get("/students/{key}/factors")
def factors(key: str, request: Request):
    """Passkeys, ID cards and Face ID. Never key material."""
    state, user = viewed(request, key, "factors")
    db = state.db
    profile = db.web_profiles.find_one({"_id": user["_id"]}) or {}
    return {
        "passkeys": [
            {
                "id": p["_id"],
                "name": p.get("name") or p.get("label") or "",
                "created_at": p.get("created_at"),
                "last_used_at": p.get("last_used_at"),
            }
            for p in db.auth_passkeys.find(
                {"subject": str(user["_id"]), "revoked_at": None}
            )
        ],
        "id_cards": [
            {
                "id": str(c["_id"]),
                "status": c.get("status"),
                "card_type": c.get("card_type"),
                "technology": c.get("technology"),
            }
            for c in db.physical_cards.find(
                {"subject": user["_id"], "key_ref": {"$type": "string", "$ne": ""}}
            )
        ],
        "face": bool(profile.get("face_consent_at")),
    }


@router.get("/students/{key}/grants")
def access(key: str, request: Request):
    """OAuth grants and mini-app consents."""
    state, user = viewed(request, key, "grants")
    db = state.db
    consents = list(db.mini_consents.find({"user_id": user["_id"]}))
    apps = {
        a["_id"]: a.get("name", "")
        for a in db.web_apps.find(
            {"_id": {"$in": [c["app_id"] for c in consents]}}, {"name": 1}
        )
    }
    return {
        "grants": grants(state.hydra, str(user["_id"])),
        "mini_consents": [
            {
                "app_id": c["app_id"],
                "name": apps.get(c["app_id"], ""),
                "scopes": c["scopes"],
                "granted_at": c.get("granted_at"),
            }
            for c in consents
        ],
    }


@router.get("/students/{key}/communities")
def communities(key: str, request: Request):
    state, user = viewed(request, key, "communities")
    return {
        "items": [
            {"id": str(c["community_id"]), "title": c.get("title") or ""}
            for c in state.db.chat.find(
                {"community_id": {"$in": user.get("communities", [])}}
            )
        ]
    }


@router.get("/students/{key}/cards")
def cards(key: str, request: Request):
    state, user = viewed(request, key, "cards")
    db = state.db
    digital = display_card(db.web_cards.find_one({"_id": user["_id"]}))
    return {
        "digital": {k: digital.get(k) for k in ("student_id", "document", "issued_at")}
        if digital
        else None,
        "physical": [
            {
                "id": str(c["_id"]),
                "status": c.get("status"),
                "card_type": c.get("card_type"),
                "created_at": c.get("created_at"),
            }
            for c in db.physical_cards.find({"subject": user["_id"]})
        ],
        "adm": bool(db.web_adm.find_one({"_id": user["_id"], "adm": True})),
    }


@router.get("/students/{key}/apps")
def apps(key: str, request: Request):
    state, user = viewed(request, key, "apps")
    uid = user["_id"]
    return {
        "items": [
            {
                "id": a["_id"],
                "name": a.get("name", ""),
                "status": a.get("status"),
                "role": "owner" if a.get("owner") == uid else "manager",
                "mini_slug": (a.get("mini") or {}).get("slug"),
            }
            for a in state.db.web_apps.find(
                {"$or": [{"owner": uid}, {"manager_ids": uid}]}
            )
        ]
    }


@router.get("/students/{key}/messages")
def messages(
    key: str,
    request: Request,
    after: str = Query("", max_length=80),
    limit: int = Limit,
):
    """Who, which app, when and whether delivered. Never a text or a value."""
    state, user = viewed(request, key, "messages")
    db = state.db
    uid = user["_id"]
    token = cursor(after)
    rows: list = []
    for source, collection, field in (
        ("app", db.delegated_messages, "from_user_id"),
        ("app", db.delegated_messages, "to_user_id"),
        ("student", db.peer_actions, "from_user_id"),
        ("student", db.peer_actions, "to_user_id"),
        ("notice", db.web_delivery_outbox, "subject"),
    ):
        clauses = [{field: uid}, *window("created_at", None, None, token)]
        rows += [
            {**r, "at": r["created_at"], "source": source}
            for r in fetch(collection, clauses, limit, "created_at")
        ]
    rows = list({(r["source"], r["_id"]): r for r in rows}.values())
    rows, next_token = page(rows, limit)
    names = people(db, {r.get(k) for r in rows for k in ("from_user_id", "to_user_id")})
    app_names = {
        a["_id"]: a.get("name", "")
        for a in db.web_apps.find(
            {"_id": {"$in": [r["app_id"] for r in rows if r.get("app_id")]}},
            {"name": 1},
        )
    }

    def nickname(value):
        return names.get(str(value), {}).get("nickname") if value else None

    return {
        "items": [
            {
                "id": str(r["_id"]),
                "source": r["source"],
                "kind": r.get("kind"),
                "from": nickname(r.get("from_user_id")),
                "to": nickname(r.get("to_user_id")),
                "app": app_names.get(r.get("app_id")) or r.get("app_name"),
                "at": r["at"],
                "status": r.get("status"),
            }
            for r in rows
        ],
        "next": next_token,
    }


@router.get("/students/{key}/reports")
def reports(key: str, request: Request):
    state, user = viewed(request, key, "reports")
    db = state.db
    uid = user["_id"]
    against = list(db.peer_reports.find({"sender_id": uid}).limit(200))
    made = list(db.peer_reports.find({"reporter_id": uid}).limit(200))
    names = people(
        db, {r["reporter_id"] for r in against} | {r["sender_id"] for r in made}
    )

    def item(row, other):
        return {
            "id": str(row["_id"]),
            "nickname": names.get(str(row[other]), {}).get("nickname", ""),
            "created_at": row.get("created_at"),
            "resolved_at": row.get("resolved_at"),
        }

    return {
        "against": [item(r, "reporter_id") for r in against],
        "made": [item(r, "sender_id") for r in made],
    }


@router.get("/students/{key}/notes")
def notes(key: str, request: Request):
    state, user = viewed(request, key, "notes")
    rows = list(
        state.db.admin_notes.find({"subject": user["_id"]}).sort("at", -1).limit(200)
    )
    names = people(state.db, {r["author"] for r in rows})
    return {
        "items": [
            {
                "id": r["_id"],
                "text": r["text"],
                "author": names.get(str(r["author"]), {}).get("nickname", ""),
                "at": r["at"],
            }
            for r in rows
        ]
    }


def daily(collection, field, match, extra=None):
    """Counts per day (and per `extra` value) of the last 30 days."""
    group: dict = {
        "day": {"$dateToString": {"format": "%Y-%m-%d", "date": "$" + field}}
    }
    if extra:
        group["extra"] = "$" + extra
    return collection.aggregate(
        [
            {"$match": {**match, field: {"$gte": now() - timedelta(days=30)}}},
            {"$group": {"_id": group, "count": {"$sum": 1}}},
        ]
    )


@router.get("/overview")
def overview(request: Request):
    state, _ = operator(request)
    db = state.db
    campuses: dict = {}
    for row in db.user.aggregate(
        [
            {"$match": {"is_verified": True}},
            {
                "$group": {
                    "_id": {"campus": "$campus.short_name", "wave": "$wave_name"},
                    "count": {"$sum": 1},
                }
            },
        ]
    ):
        entry = campuses.setdefault(row["_id"].get("campus") or "", {})
        wave = row["_id"].get("wave") or ""
        entry[wave] = entry.get(wave, 0) + row["count"]
    shown = shown_campuses(db, campuses)
    days: dict = {}
    for row in daily(db.security_events, "at", {"action": "auth.signin"}, "outcome"):
        entry = days.setdefault(row["_id"]["day"], {"ok": 0, "failed": 0})
        entry["ok" if row["_id"]["extra"] == "ok" else "failed"] += row["count"]
    settings = state.settings
    session_ready = bool(getattr(state, "school_session", None))
    return {
        "students": {
            "total": sum(sum(w.values()) for w in campuses.values()),
            "by_campus": [
                {
                    "campus": campus,
                    "total": sum(waves.values()),
                    "waves": [
                        {"wave": w, "count": c} for w, c in sorted(waves.items())
                    ],
                }
                for campus, waves in sorted(campuses.items())
                if campus in shown
            ],
        },
        "registrations": [
            {"day": row["_id"]["day"], "count": row["count"]}
            for row in sorted(
                daily(db.user, "verified_at", {"is_verified": True}),
                key=lambda r: r["_id"]["day"],
            )
        ],
        "sign_ins": [{"day": day, **days[day]} for day in sorted(days)],
        "bot_blocked": db.user.count_documents({"bot_blocked_at": {"$ne": None}}),
        "queues": {
            "notifications": db.web_delivery_outbox.count_documents(
                {"status": "pending"}
            ),
            "peer_actions": db.peer_actions.count_documents({"status": "pending"}),
            "sync_jobs": db.student_sync_jobs.count_documents(
                {"status": {"$in": ["pending", "processing"]}}
            ),
            "broadcast_deliveries": db.broadcast_deliveries.count_documents(
                {"status": {"$in": ["pending", "processing"]}}
            ),
        },
        "school21": {
            "configured": bool(
                getattr(settings, "s21api_login", "")
                and getattr(settings, "s21api_password", "")
            ),
            "signed_in": session_ready,
            "login_failing": time.monotonic() < getattr(state, "school_login_after", 0),
            "privileged_reads": bool(
                getattr(settings, "school_privileged_reads", False)
            ),
        },
        "hosting": {
            "configured": bool(
                getattr(settings, "mini_host_url", "")
                and getattr(settings, "host_internal_token", "")
            ),
            "hosted_apps": db.web_apps.count_documents({"mini.source": "hosted"}),
        },
    }


@router.get("/export/students.csv")
def export_students(
    request: Request,
    campus: str = Query("", max_length=80),
    wave: str = Query("", max_length=80),
    parallel: str = Query("", pattern="^(core|intensive)?$"),
):
    """No contacts, addresses or sign-in attempts."""
    state, actor = operator(request)
    query: dict = {"is_verified": True}
    if campus:
        query["campus.short_name"] = campus
    if wave:
        query["wave_name"] = wave
    if parallel:
        query.update(parallel_query(parallel))
    if state.db.user.count_documents(query) > CSV_ROWS:
        raise problem(422, "too_many_rows", "Narrow the filters: at most 5000 rows")
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["nickname", "campus", "wave", "parallel", "registered_at"])

    def safe(value):
        # A spreadsheet must not read a cell as a formula.
        text = str(value or "")
        return "'" + text if text[:1] in ("=", "+", "-", "@") else text

    for user in state.db.user.find(query).sort("nickname", 1).limit(CSV_ROWS):
        registered = user.get("verified_at")
        writer.writerow(
            [
                safe(user.get("nickname")),
                safe((user.get("campus") or {}).get("short_name")),
                safe(user.get("wave_name")),
                parallel_kind(user.get("parallel")) or "",
                registered.date().isoformat() if registered else "",
            ]
        )
    audit(state, actor, "students.export", "students", filters=[campus, wave, parallel])
    return Response(
        out.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="students.csv"'},
    )
