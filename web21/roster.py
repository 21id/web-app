"""Students an administrator lists by CSV before they have signed in.

A listed person is not a student of 21ID: they are kept in `web_roster`, never in `user`,
so no service can sign them in, find them or message them. The record is used only when
they prove their school email. The administrator may vouch for them; the account is then
created as verified at that proof, without asking the School 21 platform first.
"""

import csv
import io
import logging
import re
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from pymongo.errors import BulkWriteError, PyMongoError

from . import spreadsheet
from .administration import audit, operator, problem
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
        for row in db.web_roster.find(
            {"_id": {"$in": chunk}}, {"joined_at": 1, "vouched": 1, "import_id": 1}
        ):
            listed[row["_id"]] = row
    return accounts, listed


def classify(db, rows, vouch, import_id=None):
    """Give every row a `status`: new, exists, verify (a listed person gets the mark) or
    wrong with its `reason`. Rows already added by `import_id` count as new again, so a
    repeated request answers as the first one would have."""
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
            entry = listed.get(nick)
            if entry and import_id and entry.get("import_id") == import_id:
                row["status"] = "new"
            elif nick in accounts:
                row["status"] = "exists"
            elif not entry:
                row["status"] = "new"
            elif vouch and not entry.get("vouched") and not entry.get("joined_at"):
                row["status"] = "verify"
            else:
                row["status"] = "exists"
    return rows


def clean(row, field):
    try:
        row[field] = one_line(row[field])
    except ValueError:
        return False
    return len(row[field]) <= LENGTHS[field]


def counts(rows):
    found = dict.fromkeys(("new", "exists", "verify", "wrong"), 0)
    for row in rows:
        found[row["status"]] += 1
    return found


def read(file: UploadFile):
    return parse(file.file.read(MAX_BYTES + 1))


Upload = Annotated[UploadFile, File()]


@router.post("/check")
def check(request: Request, file: Upload, verified: Annotated[bool, Form()] = False):
    """What an import of this file would do. Nothing is written."""
    state, _ = operator(request)
    rows = classify(state.db, read(file), verified)
    return {
        "counts": counts(rows),
        "rows": rows,
        "campuses": sorted(campuses(state.db).values()),
    }


def add(db, rows, import_id, actor, vouch):
    stamp = now()
    for chunk in chunks([r for r in rows if r["status"] == "new"]):
        documents = [
            {
                "_id": r["nickname"],
                **{f: r[f] for f in ("campus", "name", "surname", "wave")},
                "vouched": vouch,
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
    for chunk in chunks([r["nickname"] for r in rows if r["status"] == "verify"]):
        db.web_roster.update_many(
            {"_id": {"$in": chunk}, "joined_at": None, "vouched": {"$ne": True}},
            {"$set": {"vouched": True, "vouched_by": actor}},
        )


def perform(request, request_id: UUID, file: UploadFile, vouch: bool):
    state, actor = operator(request)
    db, key = state.db, str(request_id)
    done = db.web_roster_imports.find_one({"_id": key})
    if done and (done["created_by"] != actor or done["verified"] != vouch):
        raise problem(409, "import_changed", "Check the file again.")
    if done and done["state"] == "done":
        return result(done)
    rows = classify(db, read(file), vouch, key)
    stamp = now()
    db.web_roster_imports.update_one(
        {"_id": key},
        {
            "$setOnInsert": {
                "created_by": actor,
                "created_at": stamp,
                "delete_at": stamp + KEEP,
                "verified": vouch,
                "state": "running",
            }
        },
        upsert=True,
    )
    add(db, rows, key, actor, vouch)
    finished = {"state": "done", "counts": counts(rows), "rows": rows}
    first = db.web_roster_imports.update_one(
        {"_id": key, "state": "running"}, {"$set": finished}
    ).modified_count
    if first:
        audit(
            state,
            actor,
            "students.import",
            key,
            verified=vouch,
            **finished["counts"],
        )
    return result(db.web_roster_imports.find_one({"_id": key}))


def result(row):
    return {"id": row["_id"], **{k: row[k] for k in ("verified", "counts", "rows")}}


@router.post("/import")
def import_students(
    request: Request, file: Upload, request_id: Annotated[UUID, Form()]
):
    return perform(request, request_id, file, False)


@router.post("/import-verified")
def import_verified(
    request: Request, file: Upload, request_id: Annotated[UUID, Form()]
):
    """The administrator vouches for these people; a critical action."""
    operator(request)
    require_recent(request)
    return perform(request, request_id, file, True)


@router.post("/imports/{key}/csv")
def download(key: UUID, request: Request):
    state, actor = operator(request)
    row = state.db.web_roster_imports.find_one({"_id": str(key), "state": "done"})
    if not row:
        raise problem(404, "import_not_found", "This import is no longer kept.")
    output = io.StringIO()
    writer = csv.writer(output)
    header = ["line", "nickname", "school_email", "campus", "name", "surname", "wave"]
    writer.writerow([*header, "status", "reason"])
    for item in row["rows"]:
        writer.writerow(
            [item["line"]]
            + [spreadsheet.cell(item[f]) for f in FIELDS]
            + [item["status"], item.get("reason", "")]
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
                {"$set": {"joined_at": now(), "vouched": False}},
            )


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
    page = {**query, "_id": {"$gt": after}} if after else query
    if after and "$or" in query:
        page = {"$and": [query, {"_id": {"$gt": after}}]}
    rows = list(db.web_roster.find(page).sort("_id", 1).limit(limit + 1))
    more = len(rows) > limit
    rows = rows[:limit]
    invites: dict[str, list] = {}
    for row in db.web_invites.find(
        {"nickname": {"$in": [r["_id"] for r in rows]}},
        {"nickname": 1, "status": 1, "sent_at": 1},
    ).sort("_id", 1):
        invites.setdefault(row["nickname"], []).append(row)
    audit(state, actor, "students.not_joined", "students")
    return {
        "items": [
            {
                "nickname": r["_id"],
                "email": f"{r['_id']}@{SCHOOL_DOMAIN}",
                **{f: r.get(f, "") for f in ("campus", "name", "surname", "wave")},
                "verified": bool(r.get("vouched")),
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
