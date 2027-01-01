"""Files for hosted apps, in one private bucket.

Every object of an app lies under `apps/<app_id>/` with a random name; the app's paths live
only in Mongo, so no path can reach another folder. Apps never get credentials: they get
short signed addresses for one object, one method, one type and one exact size.

Quota is reserved before an upload (one atomic update, so parallel uploads cannot pass it),
settled once the real object has been checked, and released when the reservation expires.
"""

import hashlib
import logging
import re
import unicodedata
from datetime import timedelta
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import api_schemas as shape
from . import mini_apps, mini_hosting
from .administration import audit, operator
from .developers import Problem
from .platform_auth import docs_client
from .sessions import now, require_recent

log = logging.getLogger(__name__)

MB = 1024 * 1024
GB = 1024 * MB
DEFAULT_LIMITS = {
    "total_bytes": 200 * MB,
    "file_bytes": 100 * MB,
    "download_bytes": 5 * GB,
    "files": 10_000,
}
# Above this an upload goes in parts.
MULTIPART_ABOVE = 50 * MB
PART_SIZE = 16 * MB
MAX_LINK = 3600
# A large upload may still be running when its address expires.
GRACE = timedelta(hours=1)
# A temporary object this old has no working address and no check under way.
STALE_AFTER = timedelta(seconds=MAX_LINK) + 2 * GRACE
RETIRED_FOR = timedelta(days=30)
PAGE = 100

# Everything else is always downloaded, never shown by a browser.
INLINE = re.compile(
    r"image/(png|jpeg|gif|webp|avif)|audio/[\w.+-]+|video/[\w.+-]+"
    r"|application/pdf|text/plain"
)
TYPE = re.compile(r"[a-z0-9][a-z0-9.+-]{0,63}/[a-z0-9][a-z0-9.+-]{0,127}")


def indexes_sync(db):
    db.app_files.create_index([("app_id", 1), ("path", 1)], unique=True)
    db.app_files.create_index("user_id", sparse=True)
    db.app_file_uploads.create_index("reservation_expires")
    db.app_file_uploads.create_index("app_id")


async def indexes(db):
    indexes_sync(db)


def bucket(state):
    name = getattr(state.settings, "app_files_bucket", "")
    if not name:
        raise Problem(503, "files_unavailable", "File storage is not configured")
    return name


def storage(state):
    """An S3 client of its own: signature v4, and no checksum that a browser lacks."""
    client = getattr(state, "app_files_s3", None)
    if client is None:
        client = state.app_files_s3 = boto3.client(
            "s3",
            endpoint_url=state.settings.s3_endpoint,
            region_name=state.settings.s3_region,
            config=Config(
                signature_version="s3v4",
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
    return client


def unavailable():
    log.exception("File storage failed")
    return Problem(503, "storage_unavailable", "File storage is unavailable")


def clean_path(value: str) -> str:
    """1..512 characters, relative, without `.`, `..`, empty parts or control characters."""
    value = unicodedata.normalize("NFC", value)
    if (
        not 1 <= len(value) <= 512
        or "\\" in value
        or any(unicodedata.category(c)[0] == "C" for c in value)
        or any(part in ("", ".", "..") for part in value.split("/"))
    ):
        raise ValueError(
            "Use a relative path without empty parts, . or .. or control characters"
        )
    return value


Path = Annotated[str, Field(min_length=1, max_length=1024)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OnePath(Strict):
    path: Path

    @field_validator("path")
    @classmethod
    def _path(cls, value):
        return clean_path(value)


class Upload(OnePath):
    type: str = Field(max_length=192, description="MIME type without parameters")
    size: int = Field(ge=0, le=5 * GB, description="Exact size in bytes")
    sha256: str | None = Field(None, pattern="^[a-f0-9]{64}$")
    max_age: int = Field(
        900, ge=1, le=MAX_LINK, description="Seconds the address works"
    )
    user_id: str | None = Field(
        None,
        max_length=24,
        description="`sub` of the student the file belongs to; their deletion removes it",
    )

    @field_validator("type")
    @classmethod
    def _type(cls, value):
        value = value.strip().lower()
        if not TYPE.fullmatch(value):
            raise ValueError("Use a MIME type such as audio/mpeg")
        return value


class Complete(Strict):
    upload_id: UUID


class Link(OnePath):
    expires: int = Field(300, ge=1, le=MAX_LINK, description="Seconds the link works")
    download: str | bool | None = Field(
        None, description="true or a file name: the browser saves the file"
    )

    @field_validator("download")
    @classmethod
    def _download(cls, value):
        if isinstance(value, str) and (
            not 1 <= len(value) <= 200
            or "/" in value
            or "\\" in value
            or any(unicodedata.category(c)[0] == "C" for c in value)
        ):
            raise ValueError("Use a plain file name")
        return value


class Listing(Strict):
    prefix: str = Field("", max_length=512)
    cursor: str | None = Field(None, max_length=512)


class Nothing(Strict):
    pass


def defaults(app_id):
    return {
        "_id": app_id,
        "enabled": False,
        "limits": dict(DEFAULT_LIMITS),
        "bytes": 0,
        "count": 0,
        "month": "",
        "downloaded": 0,
    }


def app_row(db, app_id):
    return db.app_file_apps.find_one({"_id": app_id}) or defaults(app_id)


def enabled_row(db, app_id):
    row = app_row(db, app_id)
    if not row["enabled"]:
        raise Problem(403, "files_disabled", "Files are not enabled for this app")
    return row


def file_view(row):
    return {
        "path": row["path"],
        "size": row["size"],
        "type": row["type"],
        "updated_at": row["updated_at"],
        "user_id": str(row["user_id"]) if row.get("user_id") else None,
    }


def usage_view(db, app_id):
    row = app_row(db, app_id)
    return {
        "enabled": row["enabled"],
        "bytes": row["bytes"],
        "files": row["count"],
        "downloaded_bytes": row["downloaded"] if row["month"] == month() else 0,
        "month": month(),
        "limits": row["limits"],
    }


def month():
    return f"{now():%Y-%m}"


def release(db, app_id, size):
    db.app_file_apps.update_one(
        {"_id": app_id}, {"$inc": {"bytes": -size, "count": -1}}
    )


def discard(state, key):
    storage(state).delete_object(Bucket=bucket(state), Key=key)


def final_key(key):
    """Where a checked copy lives. No upload address is ever signed for it."""
    return "apps/" + key.removeprefix("tmp/")


def abort(state, upload):
    """Forget an unfinished upload and give its quota back, exactly once."""
    db = state.db
    if upload.get("multipart"):
        try:
            storage(state).abort_multipart_upload(
                Bucket=bucket(state), Key=upload["key"], UploadId=upload["multipart"]
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "NoSuchUpload":
                raise
    discard(state, upload["key"])
    copy = final_key(upload["key"])
    # A check that died after publishing left the copy in use, and its quota too.
    if db.app_files.find_one({"key": copy}, {"_id": 1}):
        db.app_file_uploads.delete_one({"_id": upload["_id"]})
        return
    discard(state, copy)
    if db.app_file_uploads.delete_one({"_id": upload["_id"]}).deleted_count:
        release(db, upload["app_id"], upload["size"])


def owner_of_file(db, app_id, value):
    """A file may belong only to a student who uses the app."""
    try:
        uid = ObjectId(value)
    except InvalidId:
        uid = None
    query = {"app_id": app_id, "user_id": uid}
    if not uid or not (
        db.mini_consents.find_one(query, {"_id": 1})
        or db.mini_sessions.find_one(query, {"_id": 1})
    ):
        raise Problem(422, "unknown_user", "This student does not use the app")
    return uid


def reserve(db, app_id, size):
    row = enabled_row(db, app_id)
    limits = row["limits"]
    if size > limits["file_bytes"]:
        raise Problem(413, "file_too_large", "The file is over the limit for one file")
    taken = db.app_file_apps.find_one_and_update(
        {
            "_id": app_id,
            "enabled": True,
            "bytes": {"$lte": limits["total_bytes"] - size},
            "count": {"$lt": limits["files"]},
        },
        {"$inc": {"bytes": size, "count": 1}},
    )
    if not taken:
        raise Problem(409, "quota_exceeded", "The app's file storage is full")


def disposition(name):
    ascii_name = re.sub(r'[^\x20-\x7e]|["\\]', "_", name)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


def base_name(path):
    return path.rsplit("/", 1)[-1][:200]


def upload(state, app_id, payload: Upload):
    db = state.db
    name = bucket(state)
    enabled_row(db, app_id)
    uid = owner_of_file(db, app_id, payload.user_id) if payload.user_id else None
    reserve(db, app_id, payload.size)
    upload_id = str(uuid4())
    key = f"tmp/{app_id}/{uuid4().hex}"
    stamp = now()
    multipart = payload.size > MULTIPART_ABOVE
    age = MAX_LINK if multipart else payload.max_age
    row = {
        "_id": upload_id,
        "app_id": app_id,
        "path": payload.path,
        "key": key,
        "size": payload.size,
        "type": payload.type,
        "sha256": payload.sha256,
        "created_at": stamp,
        "url_expires": stamp + timedelta(seconds=age),
        "reservation_expires": stamp + timedelta(seconds=age) + GRACE,
        **({"user_id": uid} if uid else {}),
    }
    attached = (
        {}
        if INLINE.fullmatch(payload.type)
        else {"ContentDisposition": disposition(base_name(payload.path))}
    )
    headers = {"Content-Type": payload.type}
    if attached:
        headers["Content-Disposition"] = attached["ContentDisposition"]
    try:
        db.app_file_uploads.insert_one(row)
        client = storage(state)
        answer = {"upload_id": upload_id, "expires_at": row["url_expires"]}
        if not multipart:
            url = client.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": name,
                    "Key": key,
                    "ContentType": payload.type,
                    "ContentLength": payload.size,
                    **attached,
                },
                ExpiresIn=age,
            )
            return {**answer, "method": "PUT", "url": url, "headers": headers}
        started = client.create_multipart_upload(
            Bucket=name, Key=key, ContentType=payload.type, **attached
        )["UploadId"]
        db.app_file_uploads.update_one(
            {"_id": upload_id}, {"$set": {"multipart": started}}
        )
        parts = []
        for number, start in enumerate(range(0, payload.size, PART_SIZE), 1):
            url = client.generate_presigned_url(
                "upload_part",
                Params={
                    "Bucket": name,
                    "Key": key,
                    "UploadId": started,
                    "PartNumber": number,
                    "ContentLength": min(PART_SIZE, payload.size - start),
                },
                ExpiresIn=age,
            )
            parts.append({"number": number, "url": url})
        return {**answer, "method": "PUT", "part_size": PART_SIZE, "parts": parts}
    except BotoCoreError, ClientError:
        db.app_file_uploads.delete_one({"_id": upload_id})
        release(db, app_id, payload.size)
        raise unavailable() from None


def join_parts(state, row):
    """The browser need not read ETags: 21ID asks the storage which parts arrived."""
    client, name = storage(state), bucket(state)
    found = client.list_parts(
        Bucket=name, Key=row["key"], UploadId=row["multipart"]
    ).get("Parts", [])
    count = -(-row["size"] // PART_SIZE)
    if [p["PartNumber"] for p in found] != list(range(1, count + 1)) or sum(
        p["Size"] for p in found
    ) != row["size"]:
        return False
    client.complete_multipart_upload(
        Bucket=name,
        Key=row["key"],
        UploadId=row["multipart"],
        MultipartUpload={
            "Parts": [{"PartNumber": p["PartNumber"], "ETag": p["ETag"]} for p in found]
        },
    )
    state.db.app_file_uploads.update_one(
        {"_id": row["_id"]}, {"$unset": {"multipart": ""}}
    )
    return True


def not_arrived():
    return Problem(409, "upload_incomplete", "The file has not arrived yet")


def checked(state, row):
    """Copy the upload out of the address's reach, then check that the copy is the one
    that was announced."""
    client, name = storage(state), bucket(state)
    if row.get("multipart") and not join_parts(state, row):
        raise not_arrived()
    key = final_key(row["key"])
    try:
        client.copy_object(
            Bucket=name, Key=key, CopySource={"Bucket": name, "Key": row["key"]}
        )
        head = client.head_object(Bucket=name, Key=key)
    except ClientError as error:
        if error.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            raise not_arrived() from None
        raise
    if head["ContentLength"] != row["size"] or head.get("ContentType") != row["type"]:
        return False
    if row["sha256"]:
        digest = hashlib.sha256()
        body = client.get_object(Bucket=name, Key=key)["Body"]
        while chunk := body.read(MB):
            digest.update(chunk)
        return digest.hexdigest() == row["sha256"]
    return True


def complete(state, app_id, payload: Complete):
    db = state.db
    upload_id = str(payload.upload_id)
    row = db.app_file_uploads.find_one_and_update(
        {"_id": upload_id, "app_id": app_id, "claimed_at": None},
        {"$set": {"claimed_at": now()}},
    )
    if not row:
        # A repeated call after success answers the same.
        done = db.app_files.find_one({"app_id": app_id, "upload_id": upload_id})
        if done:
            return file_view(done)
        raise Problem(404, "upload_not_found", "No such upload, or it is being checked")
    finished = False
    try:
        enabled_row(db, app_id)
        if now() > row["reservation_expires"]:
            abort(state, row)
            finished = True
            raise Problem(
                410, "upload_expired", "The upload took too long; start again"
            )
        if not checked(state, row):
            abort(state, row)
            finished = True
            raise Problem(
                422,
                "upload_mismatch",
                "The file is not the announced type, size or hash",
            )
        stored = {
            "_id": f"{app_id}/{row['path']}",
            "app_id": app_id,
            "upload_id": upload_id,
            **{k: row[k] for k in ("path", "size", "type")},
            "key": final_key(row["key"]),
            **({"user_id": row["user_id"]} if "user_id" in row else {}),
            "updated_at": now(),
        }
        old = db.app_files.find_one_and_replace(
            {"_id": stored["_id"]}, stored, upsert=True
        )
        db.app_file_uploads.delete_one({"_id": upload_id})
        finished = True
        if old:
            release(db, app_id, old["size"])
            discard(state, old["key"])
        discard(state, row["key"])
        return file_view(stored)
    except BotoCoreError, ClientError:
        raise unavailable() from None
    finally:
        if not finished:
            db.app_file_uploads.update_one(
                {"_id": upload_id}, {"$unset": {"claimed_at": ""}}
            )


def find(db, app_id, path):
    row = db.app_files.find_one({"_id": f"{app_id}/{path}"})
    if not row:
        raise Problem(404, "file_not_found", "No such file")
    return row


def link(state, app_id, payload: Link):
    db = state.db
    name = bucket(state)
    limit = enabled_row(db, app_id)["limits"]["download_bytes"]
    row = find(db, app_id, payload.path)
    params = {"Bucket": name, "Key": row["key"]}
    if payload.download or not INLINE.fullmatch(row["type"]):
        chosen = payload.download if isinstance(payload.download, str) else None
        params["ResponseContentDisposition"] = disposition(
            chosen or base_name(row["path"])
        )
    # A new month starts from zero; then the link is counted in one atomic step.
    db.app_file_apps.update_one(
        {"_id": app_id, "month": {"$ne": month()}},
        {"$set": {"month": month(), "downloaded": 0}},
    )
    if not db.app_file_apps.find_one_and_update(
        {"_id": app_id, "downloaded": {"$lte": limit - row["size"]}},
        {"$inc": {"downloaded": row["size"]}},
    ):
        raise Problem(
            429, "download_limit", "The app's downloads for this month are used up"
        )
    url = storage(state).generate_presigned_url(
        "get_object", Params=params, ExpiresIn=payload.expires
    )
    return {"url": url, "expires_at": now() + timedelta(seconds=payload.expires)}


def listing(state, app_id, payload: Listing):
    enabled_row(state.db, app_id)
    return page(state.db, app_id, payload)


def page(db, app_id, payload: Listing):
    path = {"$regex": "^" + re.escape(payload.prefix)}
    if payload.cursor is not None:
        path["$gt"] = payload.cursor
    rows = list(
        db.app_files.find({"app_id": app_id, "path": path})
        .sort("path", 1)
        .limit(PAGE + 1)
    )
    return {
        "items": [file_view(r) for r in rows[:PAGE]],
        "next": rows[PAGE - 1]["path"] if len(rows) > PAGE else None,
    }


def info(state, app_id, payload: OnePath):
    enabled_row(state.db, app_id)
    return file_view(find(state.db, app_id, payload.path))


def forget(state, row):
    """The object goes first: a failure leaves a row to try again."""
    discard(state, row["key"])
    if state.db.app_files.delete_one(
        {"_id": row["_id"], "key": row["key"]}
    ).deleted_count:
        release(state.db, row["app_id"], row["size"])


def remove(state, app_id, payload: OnePath):
    enabled_row(state.db, app_id)
    try:
        forget(state, find(state.db, app_id, payload.path))
    except BotoCoreError, ClientError:
        raise unavailable() from None
    return {"removed": payload.path}


def usage(state, app_id, _=None):
    enabled_row(state.db, app_id)
    return usage_view(state.db, app_id)


# What the app's server may call through the runtime.
METHODS = {
    "upload": (Upload, upload),
    "complete": (Complete, complete),
    "link": (Link, link),
    "list": (Listing, listing),
    "info": (OnePath, info),
    "remove": (OnePath, remove),
    "usage": (Nothing, usage),
}


# Lifecycle


def erase_user(state, ids):
    """Files an app keeps for a deleted student."""
    query = {"user_id": {"$in": ids}}
    for row in list(state.db.app_file_uploads.find(query)):
        abort(state, row)
    for row in list(state.db.app_files.find(query)):
        forget(state, row)


def retire(db, app_id):
    """A deleted app keeps its folder for thirty days, unreachable."""
    if db.app_file_apps.find_one({"_id": app_id}, {"_id": 1}):
        db.app_file_apps.update_one({"_id": app_id}, {"$set": {"enabled": False}})
        db.app_file_retired.update_one(
            {"_id": app_id},
            {"$setOnInsert": {"delete_at": now() + RETIRED_FOR}},
            upsert=True,
        )


def listed(state, operation, field, prefix):
    pages = storage(state).get_paginator(operation)
    for found in pages.paginate(Bucket=bucket(state), Prefix=prefix):
        yield from found.get(field, [])


def sweep(state):
    """The bucket has no lifecycle rule, so temporary objects and unfinished parts
    are removed here, once no upload address or check can still need them."""
    before = now() - STALE_AFTER
    for item in listed(state, "list_objects_v2", "Contents", "tmp/"):
        if item["LastModified"] < before:
            discard(state, item["Key"])
    for item in listed(state, "list_multipart_uploads", "Uploads", "tmp/"):
        if item["Initiated"] < before:
            storage(state).abort_multipart_upload(
                Bucket=bucket(state), Key=item["Key"], UploadId=item["UploadId"]
            )


def erase_folder(state, app_id):
    db = state.db
    for row in list(db.app_file_uploads.find({"app_id": app_id})):
        abort(state, row)
    for prefix in (f"apps/{app_id}/", f"tmp/{app_id}/"):
        for item in listed(state, "list_objects_v2", "Contents", prefix):
            discard(state, item["Key"])
    db.app_files.delete_many({"app_id": app_id})
    db.app_file_apps.delete_one({"_id": app_id})
    db.app_file_retired.delete_one({"_id": app_id})


def cleanup(state):
    """Expired reservations, leftovers of uploads and deleted apps."""
    db = state.db
    stamp = now()
    for row in list(
        db.app_file_uploads.find({"reservation_expires": {"$lt": stamp}}).limit(100)
    ):
        # A check that died half way leaves its claim; after an hour it is over.
        claimed = row.get("claimed_at")
        if not claimed or claimed < stamp - GRACE:
            abort(state, row)
    if getattr(state.settings, "app_files_bucket", ""):
        sweep(state)
    for row in list(db.app_file_retired.find({"delete_at": {"$lt": stamp}}).limit(5)):
        erase_folder(state, row["_id"])


# Console: owners, managers and administrators


class Limits(Strict):
    total_bytes: int = Field(ge=0, le=100 * GB)
    file_bytes: int = Field(ge=0, le=5 * GB)
    download_bytes: int = Field(ge=0, le=1024 * GB)
    files: int = Field(ge=0, le=100_000)


Shape = shape.Shape


class Usage(Shape):
    enabled: bool
    bytes: int = Field(description="Stored and reserved")
    files: int
    downloaded_bytes: int = Field(description="Links issued this month times size")
    month: str
    limits: Limits


class File(Shape):
    path: str
    size: int
    type: str
    updated_at: str
    user_id: str | None


class Files(Shape):
    items: list[File]
    next: str | None = Field(description="Pass it as `cursor` for the next page")


class Part(Shape):
    number: int
    url: str


class Started(Shape):
    upload_id: str
    expires_at: str
    method: Literal["PUT"]
    url: str | None = None
    headers: dict[str, str] | None = None
    part_size: int | None = None
    parts: list[Part] | None = None


class Signed(Shape):
    url: str
    expires_at: str


class Removed(Shape):
    removed: str


_LIMITS = {
    "total_bytes": 209715200,
    "file_bytes": 104857600,
    "download_bytes": 5368709120,
    "files": 10000,
}
_FILE = {
    "path": "tracks/song.mp3",
    "size": 7340032,
    "type": "audio/mpeg",
    "updated_at": "2027-01-01T10:00:00Z",
    "user_id": None,
}
_UUID = "3f0c1b8e-7a0d-4f55-9a4e-2f6f3c1f9d10"
shape.EXAMPLES.update(
    {
        Usage: {
            "enabled": True,
            "bytes": 7340032,
            "files": 1,
            "downloaded_bytes": 0,
            "month": "2027-01",
            "limits": _LIMITS,
        },
        File: _FILE,
        Files: {"items": [_FILE], "next": None},
        Started: {
            "upload_id": _UUID,
            "expires_at": "2027-01-01T10:15:00Z",
            "method": "PUT",
            "url": "https://storage.example/signed",
            "headers": {"Content-Type": "audio/mpeg"},
        },
        Signed: {
            "url": "https://storage.example/signed",
            "expires_at": "2027-01-01T10:05:00Z",
        },
        Removed: {"removed": "tracks/song.mp3"},
    }
)


def answers(model):
    return {
        **shape.ok(model),
        **shape.console({409: [("not_hosted", "Files need 21ID hosting")]}),
    }


def managed(state, key, uid):
    row = mini_apps.mini_app(state.db, key)
    if not row or not (uid == row.get("owner") or uid in row.get("manager_ids", [])):
        raise Problem(404, "app_not_found", "Application not found")
    if row["mini"]["source"] != "hosted":
        raise Problem(409, "not_hosted", "Files need 21ID hosting")
    if row["status"] in ("suspended", "rejected"):
        raise Problem(409, "app_inactive", "This app is not active")
    return row["_id"]


def app_of(key: UUID, request: Request):
    return managed(request.app.state, key, request.state.actor)


App = Annotated[str, Depends(app_of)]

developer = APIRouter(
    prefix="/api/v1/apps/{key}/files", dependencies=[Depends(docs_client)]
)
console = APIRouter()
router = APIRouter()


@developer.get("", responses=answers(Files))
def v1_list(
    app: App,
    request: Request,
    prefix: str = Query("", max_length=512),
    cursor: str | None = Query(None, max_length=512),
):
    return listing(request.app.state, app, Listing(prefix=prefix, cursor=cursor))


@developer.get("/usage", responses=answers(Usage))
def v1_usage(app: App, request: Request):
    return usage_view(request.app.state.db, app)


@developer.post("/links", responses=answers(Signed))
def v1_link(app: App, payload: Link, request: Request):
    return link(request.app.state, app, payload)


@developer.post("/uploads", responses=answers(Started))
def v1_upload(app: App, payload: Upload, request: Request):
    return upload(request.app.state, app, payload)


@developer.post("/complete", responses=answers(File))
def v1_complete(app: App, payload: Complete, request: Request):
    return complete(request.app.state, app, payload)


@developer.delete("", responses=answers(Removed))
def v1_remove(app: App, request: Request, path: str = Query(max_length=1024)):
    try:
        payload = OnePath(path=path)
    except ValueError:
        raise Problem(422, "invalid_params", "Check path") from None
    return remove(request.app.state, app, payload)


@console.get("/api/apps/{key}/files")
def owner_view(key: UUID, request: Request):
    row = mini_hosting.hosted(request, key)
    return usage_view(request.app.state.db, row["_id"])


@console.get("/api/admin/apps/{key}/files")
def admin_view(key: UUID, request: Request):
    state, _ = operator(request)
    row = mini_apps.mini_app(state.db, key)
    if not row:
        raise Problem(404, "app_not_found", "Application not found")
    return {
        **usage_view(state.db, row["_id"]),
        "hosted": row["mini"]["source"] == "hosted",
    }


class Change(Strict):
    enabled: bool
    limits: Limits


@console.put("/api/admin/apps/{key}/files")
def admin_save(key: UUID, payload: Change, request: Request):
    state, actor = operator(request)
    require_recent(request)
    row = mini_apps.mini_app(state.db, key)
    if not row or row["mini"]["source"] != "hosted":
        raise Problem(404, "app_not_found", "Application not found")
    values = {"enabled": payload.enabled, "limits": payload.limits.model_dump()}
    state.db.app_file_apps.update_one(
        {"_id": row["_id"]},
        {
            "$set": values,
            "$setOnInsert": {
                k: v
                for k, v in defaults(row["_id"]).items()
                if k not in (*values, "_id")
            },
        },
        upsert=True,
    )
    audit(state, actor, "app.files.limits", row["_id"], **values)
    return usage_view(state.db, row["_id"])


@console.get("/api/admin/files")
def admin_total(request: Request):
    state, _ = operator(request)
    rows = list(state.db.app_file_apps.find().sort("bytes", -1))
    names = {
        a["_id"]: a.get("name")
        for a in state.db.web_apps.find(
            {"_id": {"$in": [r["_id"] for r in rows]}}, {"name": 1}
        )
    }
    current = month()
    items = [
        {
            "app_id": r["_id"],
            "name": names.get(r["_id"]),
            "enabled": r["enabled"],
            "bytes": r["bytes"],
            "files": r["count"],
            "downloaded_bytes": r["downloaded"] if r["month"] == current else 0,
            "total_bytes": r["limits"]["total_bytes"],
        }
        for r in rows
    ]
    totals = {
        "bytes": sum(r["bytes"] for r in rows),
        "files": sum(r["count"] for r in rows),
        "downloaded_bytes": sum(r["downloaded"] for r in rows if r["month"] == current),
    }
    return {**totals, "month": current, "items": items}


router.include_router(developer)
router.include_router(console)
