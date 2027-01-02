"""Students an administrator lists by CSV before they have signed in.

A listed person is not a student of 21ID: they are kept in `web_roster`, never in `user`,
so no service can sign them in, find them or message them. The School 21 platform is
asked about every one of them in the background. `no_code` lets the personal link of
their invitation stand for the emailed code; see `roster_join`.
"""

import asyncio
import csv
import io
import logging
import re
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from pydantic import Field
from pymongo.errors import BulkWriteError, PyMongoError

from . import school, spreadsheet
from .administration import Reason, audit, operator, problem, reason_required
from .app_mail import one_line
from .onboarding import SCHOOL_DOMAIN
from .sessions import now, require_recent

router = APIRouter(prefix="/api/admin/roster")
log = logging.getLogger(__name__)

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
BATCH = 500
# How long the rows of an import are kept.
KEEP = timedelta(days=30)
# A listed person who never joins is forgotten.
UNJOINED = timedelta(days=180)
RETRY = timedelta(minutes=10)
CHECK_LEASE = timedelta(minutes=5)
# The platform allows few requests a second.
CHECK_EVERY = 0.5
OUTAGE_PAUSE = 60
EDITABLE = ("campus", "name", "surname", "wave")
NICKNAME = re.compile(r"[a-z]{1,8}")
COLUMNS = {
    "nickname": "nickname",
    "login": "nickname",
    "school_email": "email",
    "school email": "email",
    "email": "email",
    "campus": "campus",
    "name": "name",
    "surname": "surname",
    "wave": "wave",
}
LENGTHS = {"name": 60, "surname": 60, "wave": 40}
FIELDS = ("nickname", "email", "campus", "name", "surname", "wave")


async def indexes(db):
    """The API starts without these: a missing right only stops the import."""
    try:
        db.web_roster.create_index([("joined_at", 1), ("_id", 1)])
        db.web_roster.create_index("next_check_at")
        db.web_roster.create_index("link.hash", sparse=True)
        db.web_roster_imports.create_index("delete_at", expireAfterSeconds=0)
    except PyMongoError:
        log.exception("Indexes of the roster were not created; check the Mongo rights")


def chunks(values):
    for start in range(0, len(values), BATCH):
        yield values[start : start + BATCH]


def bad_file(code, message):
    return problem(422, code, message)


def parse(raw: bytes) -> list[dict]:
    """The rows of a CSV file as typed, each with its line number."""
    if len(raw) > MAX_BYTES:
        raise bad_file("file_too_large", "The file is larger than 2 MB.")
    if b"\0" in raw:
        raise bad_file("not_text", "This is not a CSV text file.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("cp1251")
        except UnicodeDecodeError:
            raise bad_file("not_text", "This is not a CSV text file.") from None
    head = text.lstrip().partition("\n")[0]
    delimiter = max(";,\t", key=head.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    rows: list[dict] = []
    try:
        header = next((row for row in reader if any(c.strip() for c in row)), None)
        if header is None:
            raise bad_file("empty_file", "The file is empty.")
        names = [COLUMNS.get(c.strip().lower()) for c in header]
        if not {"nickname", "email", "campus"} <= set(names):
            raise bad_file(
                "missing_columns",
                "The first line must name the columns nickname, school_email and campus.",
            )
        for row in reader:
            if not any(c.strip() for c in row):
                continue
            if len(rows) == MAX_ROWS:
                raise bad_file("too_many_rows", "At most 5000 rows at once.")
            values = dict.fromkeys(FIELDS, "")
            for name, value in zip(names, row, strict=False):
                if name:
                    values[name] = value.strip()
            rows.append({"line": reader.line_num, **values})
    except csv.Error:
        raise bad_file("not_text", "This is not a CSV text file.") from None
    if not rows:
        raise bad_file("empty_file", "The file is empty.")
    return rows


def campuses(db) -> dict[str, str]:
    return {
        name.casefold(): name
        for name in db.user.distinct("campus.short_name")
        if isinstance(name, str) and name
    }


def known(db, nicknames):
    """(nicknames with an account, roster entries by nickname)."""
    accounts: set[str] = set()
    listed: dict[str, dict] = {}
    for chunk in chunks(sorted(nicknames)):
        accounts.update(db.user.distinct("nickname", {"nickname": {"$in": chunk}}))
        for row in db.web_roster.find({"_id": {"$in": chunk}}):
            listed[row["_id"]] = row
    return accounts, listed


def classify(db, rows, no_code, import_id=None):
    """Give every row a `status`: new, exists, differs (a listed person whose data is
    not the file's), enable (the same data, the code is no longer needed) or wrong with
    its `reason`. What `import_id` already did counts again, so a repeated request
    answers as the first one would have."""
    offered = campuses(db)
    addresses = []
    for row in rows:
        row["nickname"] = row["nickname"].lower()
        row["email"] = row["email"].lower()
        local, _, domain = row["email"].rpartition("@")
        addresses.append((local, domain))
    accounts, listed = known(
        db,
        {r["nickname"] for r in rows if NICKNAME.fullmatch(r["nickname"])}
        | {local for local, _ in addresses if NICKNAME.fullmatch(local)},
    )
    seen: set[str] = set()
    for row, (local, domain) in zip(rows, addresses, strict=True):
        nick = row["nickname"]
        row["status"] = "wrong"
        if not nick:
            row["reason"] = "missing_nickname"
        elif not NICKNAME.fullmatch(nick):
            row["reason"] = "bad_nickname"
        elif not row["email"]:
            row["reason"] = "missing_email"
        elif domain != SCHOOL_DOMAIN:
            row["reason"] = "bad_email_domain"
        elif local != nick:
            ours = accounts | listed.keys()
            row["reason"] = (
                "conflict" if nick in ours or local in ours else "email_mismatch"
            )
        elif not row["campus"]:
            row["reason"] = "missing_campus"
        elif row["campus"].casefold() not in offered:
            row["reason"] = "unknown_campus"
        elif not all(clean(row, field) for field in LENGTHS):
            row["reason"] = "bad_text"
        elif nick in seen:
            row["reason"] = "duplicate_in_file"
        else:
            seen.add(nick)
            row["campus"] = offered[row["campus"].casefold()]
            row["status"] = status_of(
                row, listed.get(nick), nick in accounts, no_code, import_id
            )
    return rows


def status_of(row, entry, has_account, no_code, import_id):
    ours = entry and import_id
    if ours and entry.get("import_id") == import_id:
        return "new"
    if ours and entry.get("replaced_by") == import_id:
        return "differs"
    if ours and entry.get("enabled_by") == import_id:
        return "enable"
    if has_account:
        return "exists"
    if not entry:
        return "new"
    if entry.get("joined_at"):
        return "exists"
    stored = {f: entry.get(f, "") for f in EDITABLE}
    if any(row[f] != stored[f] for f in EDITABLE):
        row["stored"] = stored
        return "differs"
    return "enable" if no_code and not entry.get("no_code") else "exists"


def clean(row, field):
    try:
        row[field] = one_line(row[field])
    except ValueError:
        return False
    return len(row[field]) <= LENGTHS[field]


def counts(rows):
    found = dict.fromkeys(("new", "exists", "differs", "enable", "wrong"), 0)
    for row in rows:
        found[row["status"]] += 1
    return found


def read(file: UploadFile):
    return parse(file.file.read(MAX_BYTES + 1))


Upload = Annotated[UploadFile, File()]


@router.post("/check")
def check(request: Request, file: Upload, no_code: Annotated[bool, Form()] = False):
    """What an import of this file would do. Nothing is written."""
    state, _ = operator(request)
    rows = classify(state.db, read(file), no_code)
    return {
        "counts": counts(rows),
        "rows": rows,
        "campuses": sorted(campuses(state.db).values()),
    }


def unchecked(stamp):
    return {"check": "waiting", "next_check_at": stamp}


def add(db, rows, import_id, actor, no_code, replace):
    stamp = now()
    by = {"no_code": True, "no_code_by": actor} if no_code else {"no_code": False}
    for chunk in chunks([r for r in rows if r["status"] == "new"]):
        documents = [
            {
                "_id": r["nickname"],
                **{f: r[f] for f in EDITABLE},
                **by,
                **unchecked(stamp),
                "import_id": import_id,
                "added_at": stamp,
                "added_by": actor,
                "joined_at": None,
            }
            for r in chunk
        ]
        try:
            db.web_roster.insert_many(documents, ordered=False)
        except BulkWriteError as error:
            failures = error.details["writeErrors"]
            if any(f["code"] != 11000 for f in failures):
                raise
            # Another administrator, or this same import running twice.
            taken = [documents[f["index"]]["_id"] for f in failures]
            ours = set(
                db.web_roster.distinct(
                    "_id", {"_id": {"$in": taken}, "import_id": import_id}
                )
            )
            for row in chunk:
                if row["nickname"] in taken and row["nickname"] not in ours:
                    row["status"] = "exists"
    for row in rows:
        if replace and row["status"] == "differs":
            # New data: checked again, and no older vouch or link holds for it.
            db.web_roster.update_one(
                {"_id": row["nickname"], "joined_at": None},
                {
                    "$set": {
                        **{f: row[f] for f in EDITABLE},
                        **by,
                        **unchecked(stamp),
                        "replaced_by": import_id,
                    },
                    "$unset": {"link": ""},
                },
            )
    for chunk in chunks([r["nickname"] for r in rows if r["status"] == "enable"]):
        db.web_roster.update_many(
            {"_id": {"$in": chunk}, "joined_at": None, "no_code": {"$ne": True}},
            {"$set": {**by, "enabled_by": import_id}},
        )


def perform(request, request_id: UUID, file: UploadFile, no_code, replace, reason):
    state, actor = operator(request)
    db, key = state.db, str(request_id)
    if replace and len(reason.strip()) < 4:
        raise reason_required()
    done = db.web_roster_imports.find_one({"_id": key})
    if done and (done["created_by"] != actor or done["no_code"] != no_code):
        raise problem(409, "import_changed", "Check the file again.")
    if done and done["state"] == "done":
        return result(done)
    rows = classify(db, read(file), no_code, key)
    stamp = now()
    db.web_roster_imports.update_one(
        {"_id": key},
        {
            "$setOnInsert": {
                "created_by": actor,
                "created_at": stamp,
                "delete_at": stamp + KEEP,
                "no_code": no_code,
                "state": "running",
            }
        },
        upsert=True,
    )
    add(db, rows, key, actor, no_code, replace)
    finished = {
        "state": "done",
        "replaced": replace,
        "counts": counts(rows),
        "rows": rows,
    }
    first = db.web_roster_imports.update_one(
        {"_id": key, "state": "running"}, {"$set": finished}
    ).modified_count
    if first:
        audit(
            state,
            actor,
            "students.import",
            key,
            no_code=no_code,
            replaced=replace,
            **({"reason": reason} if replace else {}),
            **finished["counts"],
        )
    return result(db.web_roster_imports.find_one({"_id": key}))


def result(row):
    kept = ("no_code", "replaced", "counts", "rows")
    return {"id": row["_id"], **{k: row[k] for k in kept}}


Reasoned = Annotated[str, Form(max_length=240)]


@router.post("/import")
def import_students(
    request: Request,
    file: Upload,
    request_id: Annotated[UUID, Form()],
    replace: Annotated[bool, Form()] = False,
    reason: Reasoned = "",
):
    return perform(request, request_id, file, False, replace, reason)


@router.post("/import-no-code")
def import_no_code(
    request: Request,
    file: Upload,
    request_id: Annotated[UUID, Form()],
    replace: Annotated[bool, Form()] = False,
    reason: Reasoned = "",
):
    """The invitation link will stand for the emailed code; a critical action."""
    operator(request)
    require_recent(request)
    return perform(request, request_id, file, True, replace, reason)


@router.post("/imports/{key}/csv")
def download(key: UUID, request: Request):
    state, actor = operator(request)
    row = state.db.web_roster_imports.find_one({"_id": str(key), "state": "done"})
    if not row:
        raise problem(404, "import_not_found", "This import is no longer kept.")
    output = io.StringIO()
    writer = csv.writer(output)
    header = ["line", "nickname", "school_email", "campus", "name", "surname", "wave"]
    writer.writerow([*header, "status", "reason", "school_check"])
    listed = known(state.db, {r["nickname"] for r in row["rows"]})[1]
    for item in row["rows"]:
        writer.writerow(
            [item["line"]]
            + [spreadsheet.cell(item[f]) for f in FIELDS]
            + [item["status"], item.get("reason", "")]
            + [listed.get(item["nickname"], {}).get("check", "")]
        )
    audit(state, actor, "students.import_download", str(key))
    return Response(
        "\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="import-result.csv"'},
    )


def reconcile(db):
    """Notice who has joined since: the bot creates accounts without telling us."""
    waiting = [r["_id"] for r in db.web_roster.find({"joined_at": None}, {"_id": 1})]
    for chunk in chunks(waiting):
        joined = db.user.distinct(
            "nickname", {"nickname": {"$in": chunk}, "is_verified": True}
        )
        if joined:
            db.web_roster.update_many(
                {"_id": {"$in": joined}, "joined_at": None},
                {
                    "$set": {"joined_at": now(), "no_code": False},
                    "$unset": {"link": "", "name": "", "surname": ""},
                },
            )


def expire(db):
    """Forget who was listed half a year ago and never joined."""
    old = {"joined_at": None, "added_at": {"$lte": now() - UNJOINED}}
    if gone_ := db.web_roster.distinct("_id", old):
        db.web_invites.delete_many({"nickname": {"$in": gone_}})
        db.web_roster.delete_many({"_id": {"$in": gone_}, "joined_at": None})


# The School 21 check


def verdict(state, nickname, campus):
    """(outcome, the platform's data of a confirmed student). An outage is "waiting"."""
    try:
        data = school.fetch(state, f"/v1/participants/{nickname}")
    except HTTPException as error:
        return ("not_found" if error.status_code == 404 else "waiting"), None
    try:
        if data["login"].lower() != nickname:
            return "not_found", None
        if data["status"] != "ACTIVE":
            return "blocked", None
        there = data["campus"]
        found = {
            "campus": {"uuid": there["id"], "short_name": there["shortName"]},
            "wave_name": data.get("className"),
            "parallel": data.get("parallelName"),
        }
    except KeyError, TypeError, AttributeError:
        return "waiting", None
    if found["campus"]["short_name"].casefold() != campus.casefold():
        return "campus_differs", None
    return "confirmed", found


def check_entry(state, entry):
    """Ask the platform about one listed person and keep the answer."""
    outcome, found = verdict(state, entry["_id"], entry["campus"])
    stamp = now()
    if outcome == "waiting" and entry.get("check") == "confirmed":
        # An outage takes nothing back: the last answer stands with its own time.
        retry = {"next_check_at": stamp + RETRY}
        state.db.web_roster.update_one({"_id": entry["_id"]}, {"$set": retry})
        return {**entry, **retry, "outage": True}
    values = {
        "check": outcome,
        "checked_at": stamp,
        "next_check_at": stamp + RETRY if outcome == "waiting" else None,
    }
    if found:
        values["school"] = found
    if outcome == "waiting":
        values["outage"] = True
    # An entry corrected meanwhile is checked again.
    outage = values.pop("outage", False)
    state.db.web_roster.update_one(
        {"_id": entry["_id"], "campus": entry["campus"]}, {"$set": values}
    )
    return {**entry, **values, "outage": outage}


def check_one(state):
    """Check the next person who is due; None when nobody is."""
    stamp = now()
    entry = state.db.web_roster.find_one_and_update(
        {"joined_at": None, "next_check_at": {"$lte": stamp}},
        {"$set": {"next_check_at": stamp + CHECK_LEASE}},
        sort=[("next_check_at", 1)],
    )
    return entry and check_entry(state, entry)


async def loop(state, stopped):
    while not stopped.is_set():
        pause = CHECK_EVERY
        try:
            entry = await asyncio.to_thread(check_one, state)
            if not entry:
                pause = 5
            elif entry["outage"]:
                pause = OUTAGE_PAUSE
        except Exception as error:
            log.warning("The School 21 check failed: %s", type(error).__name__)
            pause = OUTAGE_PAUSE
        try:
            await asyncio.wait_for(stopped.wait(), timeout=pause)
        except TimeoutError:
            pass


# The list


@router.get("")
def not_joined(
    request: Request,
    q: str = Query("", max_length=64),
    after: str = Query("", max_length=8),
    limit: int = Query(50, ge=1, le=100),
):
    state, actor = operator(request)
    db = state.db
    reconcile(db)
    query: dict = {"joined_at": None}
    if term := q.strip():
        search = {"$regex": re.escape(term), "$options": "i"}
        query["$or"] = [{k: search} for k in ("_id", "name", "surname", "campus")]
    total = db.web_roster.count_documents(query)
    page = {"$and": [query, {"_id": {"$gt": after}}]} if after else query
    rows = list(db.web_roster.find(page).sort("_id", 1).limit(limit + 1))
    more = len(rows) > limit
    rows = rows[:limit]
    invites: dict[str, list] = {}
    for row in db.web_invites.find(
        {"nickname": {"$in": [r["_id"] for r in rows]}},
        {"nickname": 1, "status": 1, "unsure": 1},
    ).sort("_id", 1):
        invites.setdefault(row["nickname"], []).append(row)
    audit(state, actor, "students.not_joined", "students")
    return {
        "items": [
            {
                "nickname": r["_id"],
                "email": f"{r['_id']}@{SCHOOL_DOMAIN}",
                **{f: r.get(f, "") for f in EDITABLE},
                "no_code": bool(r.get("no_code")),
                "check": r.get("check", "waiting"),
                "added_at": r["added_at"],
                "invite": invites[r["_id"]][-1]["status"]
                if r["_id"] in invites
                else None,
            }
            for r in rows
        ],
        "next": rows[-1]["_id"] if more else None,
        "total": total,
    }


# Corrections, only of people who have not joined


class People(Reason):
    nicknames: list[str] = Field(min_length=1, max_length=500)


class Correction(Reason):
    campus: str = Field(min_length=1, max_length=80)
    name: str = Field("", max_length=60)
    surname: str = Field("", max_length=60)
    wave: str = Field("", max_length=40)


def changed(state, actor, action, query, change, reason):
    """Apply `change` to the entries of `query`, each with its audit entry."""
    db = state.db
    nicknames = db.web_roster.distinct("_id", query)
    for nickname in nicknames:
        if change is None:
            db.web_roster.delete_one({"_id": nickname, "joined_at": None})
            db.web_invites.delete_many({"nickname": nickname})
        else:
            db.web_roster.update_one({"_id": nickname, "joined_at": None}, change)
        # The name in a field of its own, which account deletion erases.
        audit(state, actor, action, "students", nickname=nickname, reason=reason)
    return {"changed": len(nicknames)}


def unjoined(nicknames):
    return {"_id": {"$in": nicknames}, "joined_at": None}


@router.post("/remove")
def remove(payload: People, request: Request):
    state, actor = operator(request)
    reconcile(state.db)
    query = unjoined(payload.nicknames)
    return changed(state, actor, "students.remove", query, None, payload.reason)


@router.post("/require-code")
def require_code(payload: People, request: Request):
    """Take back that the link is enough; the link of a mail already sent dies."""
    state, actor = operator(request)
    query = {**unjoined(payload.nicknames), "no_code": True}
    change = {"$set": {"no_code": False}, "$unset": {"link": ""}}
    return changed(state, actor, "students.require_code", query, change, payload.reason)


@router.post("/recheck")
def recheck(payload: People, request: Request):
    state, actor = operator(request)
    query = unjoined(payload.nicknames)
    # The answer it has stands until the next one.
    change = {"$set": {"next_check_at": now()}}
    return changed(state, actor, "students.recheck", query, change, payload.reason)


@router.patch("/{nickname}")
def correct(nickname: str, payload: Correction, request: Request):
    state, actor = operator(request)
    offered = campuses(state.db)
    values = payload.model_dump(include=set(EDITABLE))
    if payload.campus.casefold() not in offered:
        raise problem(422, "unknown_campus", "Unknown campus")
    values["campus"] = offered[payload.campus.casefold()]
    if not all(clean(values, field) for field in LENGTHS):
        raise problem(422, "bad_text", "Unreadable characters")
    query = unjoined([nickname])
    change = {
        "$set": {**values, **unchecked(now()), "no_code": False},
        "$unset": {"link": ""},
    }
    done = changed(state, actor, "students.correct", query, change, payload.reason)
    if not done["changed"]:
        raise problem(404, "not_listed", "This person is not waiting to join.")
    return done
