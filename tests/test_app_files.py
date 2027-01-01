"""Files of hosted apps against a storage that enforces what an address was signed for."""

import io
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError
from bson import ObjectId

from web21 import account_deletion, app_files, data_export
from web21.config import Settings
from web21.main import app
from web21.sessions import now

from .test_api import client as client
from .test_mini_apps import upstream as upstream
from .test_mini_apps import world as world

MB = app_files.MB


def missing(name):
    return ClientError({"Error": {"Code": name, "Message": name}}, "op")


class FakeS3:
    """Keeps bytes, and refuses a request that differs from what was signed."""

    def __init__(self):
        self.objects, self.uploads = {}, {}

    def generate_presigned_url(self, operation, *, Params, ExpiresIn):
        token = uuid4().hex
        self.signed = getattr(self, "signed", {})
        self.signed[token] = (operation, dict(Params), time.time() + ExpiresIn)
        return f"https://s3.invalid/{Params['Key']}?sig={token}"

    def http(self, method, url, data=b"", headers=None, at=None):
        """(status, body, headers) as the provider would answer the address."""
        headers = headers or {}
        parts = urlsplit(url)
        operation, params, expires = self.signed[parse_qs(parts.query)["sig"][0]]
        key = parts.path.lstrip("/")
        if (at or time.time()) > expires or key != params["Key"]:
            return 403, b"", {}
        if method == "GET" and operation == "get_object":
            stored = self.objects[key]
            answer = {"Content-Type": stored["type"]}
            disposition = params.get(
                "ResponseContentDisposition", stored.get("disposition")
            )
            if disposition:
                answer["Content-Disposition"] = disposition
            return 200, stored["body"], answer
        if method != "PUT" or len(data) != params["ContentLength"]:
            return 403, b"", {}
        if operation == "upload_part":
            self.uploads[params["UploadId"]]["parts"][params["PartNumber"]] = data
            return 200, b"", {}
        if headers.get("Content-Type") != params["ContentType"] or headers.get(
            "Content-Disposition"
        ) != params.get("ContentDisposition"):
            return 403, b"", {}
        self.objects[key] = {
            "body": data,
            "type": params["ContentType"],
            "disposition": params.get("ContentDisposition"),
            "modified": now(),
        }
        return 200, b"", {}

    def copy_object(self, *, Bucket, Key, CopySource):
        if CopySource["Key"] not in self.objects:
            raise missing("NoSuchKey")
        self.objects[Key] = {**self.objects[CopySource["Key"]], "modified": now()}

    def head_object(self, *, Bucket, Key):
        if Key not in self.objects:
            raise missing("404")
        stored = self.objects[Key]
        return {"ContentLength": len(stored["body"]), "ContentType": stored["type"]}

    def get_object(self, *, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key]["body"])}

    def put_object(self, *, Bucket, Key, Body, ContentType="", **_):
        self.objects[Key] = {
            "body": bytes(Body),
            "type": ContentType,
            "modified": now(),
        }

    def delete_object(self, *, Bucket, Key):
        self.objects.pop(Key, None)

    def create_multipart_upload(self, *, Bucket, Key, ContentType, **extra):
        upload_id = uuid4().hex
        self.uploads[upload_id] = {
            "key": Key,
            "type": ContentType,
            "parts": {},
            "started": now(),
        }
        return {"UploadId": upload_id}

    def list_parts(self, *, Bucket, Key, UploadId):
        parts = self.uploads[UploadId]["parts"]
        return {
            "Parts": [
                {"PartNumber": n, "Size": len(parts[n]), "ETag": str(n)}
                for n in sorted(parts)
            ]
        }

    def complete_multipart_upload(self, *, Bucket, Key, UploadId, MultipartUpload):
        upload = self.uploads.pop(UploadId)
        body = b"".join(
            upload["parts"][p["PartNumber"]] for p in MultipartUpload["Parts"]
        )
        self.objects[Key] = {"body": body, "type": upload["type"], "modified": now()}

    def abort_multipart_upload(self, *, Bucket, Key, UploadId):
        self.uploads.pop(UploadId, None)

    def get_paginator(self, operation):
        def paginate(*, Bucket, Prefix):
            if operation == "list_multipart_uploads":
                yield {
                    "Uploads": [
                        {"Key": u["key"], "UploadId": i, "Initiated": u["started"]}
                        for i, u in self.uploads.items()
                        if u["key"].startswith(Prefix)
                    ]
                }
            else:
                yield {
                    "Contents": [
                        {"Key": k, "LastModified": o["modified"]}
                        for k, o in self.objects.items()
                        if k.startswith(Prefix)
                    ]
                }

        return SimpleNamespace(paginate=paginate)


class Files:
    """One app, its storage and the calls its server makes."""

    def __init__(self, world, **limits):
        self.world = world
        self.s3 = app.state.app_files_s3 = FakeS3()
        app.state.settings.app_files_bucket = "test"
        app.state.settings.global_admin_ids = str(world.me)
        self.key = world.app(owner=world.me)
        if limits.pop("enabled", True):
            self.limits(**limits)

    def limits(self, enabled=True, **limits):
        response = self.world.client.put(
            f"/api/admin/apps/{self.key}/files",
            json={
                "enabled": enabled,
                "limits": {**app_files.DEFAULT_LIMITS, **limits},
            },
        )
        assert response.status_code == 200, response.text

    def __call__(self, method, key=None, **params):
        return self.world.call(key or self.key, "files", method, params=params)

    def ok(self, method, **params):
        response = self(method, **params)
        assert response.status_code == 200, response.text
        return response.json()

    def code(self, method, **params):
        return self(method, **params).json()["code"]

    def send(self, started, data):
        if "parts" not in started:
            return self.s3.http("PUT", started["url"], data, started["headers"])[0]
        size = started["part_size"]
        return max(
            self.s3.http("PUT", part["url"], data[i * size : (i + 1) * size])[0]
            for i, part in enumerate(started["parts"])
        )

    def put(self, path, data, type="audio/mpeg", **extra):
        started = self.ok("upload", path=path, type=type, size=len(data), **extra)
        assert self.send(started, data) == 200
        return self.ok("complete", upload_id=started["upload_id"])

    def get(self, path, **extra):
        return self.s3.http("GET", self.ok("link", path=path, **extra)["url"])

    def used(self):
        value = self.ok("usage")
        return value["bytes"], value["files"]


def test_a_large_track_goes_in_parts_and_comes_back(world):
    files = Files(world)
    data = os.urandom(app_files.MULTIPART_ABOVE + 1)
    assert files.put("tracks/long.mp3", data)["size"] == len(data)
    status, body, headers = files.get("tracks/long.mp3")
    assert (status, body == data, headers) == (
        200,
        True,
        {"Content-Type": "audio/mpeg"},
    )
    assert files.get("tracks/long.mp3", download="Song.mp3")[2][
        "Content-Disposition"
    ].startswith('attachment; filename="Song.mp3"')
    assert files.used() == (len(data), 1)
    assert all(k.startswith(f"apps/{files.key}/") for k in files.s3.objects)


@pytest.mark.parametrize(
    "path",
    ["../other", "a/../../b", "/abs", "a//b", "a/", ".", "a\\b", "a\x00b", "x" * 513],
)
def test_a_path_cannot_leave_the_folder(world, path):
    files = Files(world)
    assert (
        files.code("upload", path=path, type="audio/mpeg", size=1) == "invalid_params"
    )
    assert files.used() == (0, 0)


def test_another_app_sees_nothing(world):
    mine, theirs = Files(world), world.app(owner=world.me)
    world.client.put(
        f"/api/admin/apps/{theirs}/files",
        json={"enabled": True, "limits": app_files.DEFAULT_LIMITS},
    )
    mine.put("a.mp3", b"123")
    assert mine("link", key=theirs, path="a.mp3").json()["code"] == "file_not_found"
    assert mine("list", key=theirs).json()["items"] == []
    started = mine.ok("upload", path="b.mp3", type="audio/mpeg", size=1)
    stolen = mine("complete", key=theirs, upload_id=started["upload_id"])
    assert stolen.json()["code"] == "upload_not_found"


def test_wrong_size_or_type_is_refused(world):
    files = Files(world)
    started = files.ok("upload", path="a.mp3", type="audio/mpeg", size=4)
    assert files.s3.http("PUT", started["url"], b"12345", started["headers"])[0] == 403
    wrong = {"Content-Type": "text/html"}
    assert files.s3.http("PUT", started["url"], b"1234", wrong)[0] == 403
    assert files.code("complete", upload_id=started["upload_id"]) == "upload_incomplete"
    # A provider that ignored the signature is caught by the check.
    (row,) = world.db.app_file_uploads.find()
    files.s3.put_object(
        Bucket="test", Key=row["key"], Body=b"12345", ContentType="audio/mpeg"
    )
    assert files.code("complete", upload_id=started["upload_id"]) == "upload_mismatch"
    assert files.used() == (0, 0) and not files.s3.objects


def test_a_wrong_hash_is_refused(world):
    files = Files(world)
    started = files.ok(
        "upload", path="a.mp3", type="audio/mpeg", size=3, sha256="0" * 64
    )
    files.send(started, b"abc")
    assert files.code("complete", upload_id=started["upload_id"]) == "upload_mismatch"
    assert files.used() == (0, 0)


def test_parallel_uploads_cannot_pass_the_quota(world, monkeypatch):
    files = Files(world, total_bytes=10, files=100)
    # mongomock has no single-document atomicity, which MongoDB gives.
    table, lock = world.db.app_file_apps, threading.Lock()
    original = type(table).find_one_and_update

    def atomic(self, *args, **kwargs):
        with lock:
            return original(self, *args, **kwargs)

    monkeypatch.setattr(type(table), "find_one_and_update", atomic)

    def start(number):
        try:
            app_files.upload(
                app.state,
                files.key,
                app_files.Upload(path=f"{number}.mp3", type="audio/mpeg", size=3),
            )
            return True
        except Exception as error:
            assert getattr(error, "status_code", 0) == 409, error
            return False

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(start, range(16))) == 3
    assert files.used() == (9, 3)


def test_an_expired_reservation_gives_the_quota_back(world):
    files = Files(world, total_bytes=5)
    started = files.ok("upload", path="a.mp3", type="audio/mpeg", size=5)
    assert (
        files.code("upload", path="b.mp3", type="audio/mpeg", size=1)
        == "quota_exceeded"
    )
    files.send(started, b"12345")
    world.db.app_file_uploads.update_one(
        {}, {"$set": {"reservation_expires": now() - timedelta(seconds=1)}}
    )
    assert files.code("complete", upload_id=started["upload_id"]) == "upload_expired"
    assert files.used() == (0, 0) and not files.s3.objects
    # The same without a call: the sweep does it, also for parts.
    files.limits(total_bytes=200 * MB)
    files.ok("upload", path="c.mp3", type="audio/mpeg", size=60 * MB)
    world.db.app_file_uploads.update_one(
        {}, {"$set": {"reservation_expires": now() - timedelta(seconds=1)}}
    )
    app_files.cleanup(app.state)
    assert files.used() == (0, 0) and not files.s3.uploads


def test_links_expire(world):
    files = Files(world)
    files.put("a.mp3", b"1")
    url = files.ok("link", path="a.mp3", expires=60)["url"]
    assert files.s3.http("GET", url, at=time.time() + 61)[0] == 403
    assert files.code("link", path="a.mp3", expires=3601) == "invalid_params"


@pytest.mark.parametrize("type", ["text/html", "image/svg+xml", "text/javascript"])
def test_pages_and_scripts_are_always_downloaded(world, type):
    files = Files(world)
    files.put("x/page.html", b"<script>", type=type)
    assert files.get("x/page.html")[2]["Content-Disposition"].startswith("attachment")


def test_files_must_be_enabled(world):
    files = Files(world, enabled=False)
    for method, params in (("usage", {}), ("list", {}), ("link", {"path": "a"})):
        assert files.code(method, **params) == "files_disabled"
    assert files.code("upload", path="a", type="audio/mpeg", size=1) == "files_disabled"


def test_lower_limits_keep_what_is_there(world):
    files = Files(world)
    files.put("a.mp3", b"12345")
    files.limits(total_bytes=2, file_bytes=2, files=0, download_bytes=5)
    assert files.code("upload", path="b", type="audio/mpeg", size=1) == "quota_exceeded"
    assert files.code("upload", path="b", type="audio/mpeg", size=3) == "file_too_large"
    assert files.get("a.mp3")[1] == b"12345"
    assert files.code("link", path="a.mp3") == "download_limit"
    files.ok("remove", path="a.mp3")
    assert files.used() == (0, 0) and not files.s3.objects


def test_replacing_and_listing(world):
    files = Files(world)
    files.put("d/a.mp3", b"12345")
    files.put("d/a.mp3", b"12")
    files.put("d/b.mp3", b"1")
    files.put("e.mp3", b"1")
    assert files.used() == (4, 3) and len(files.s3.objects) == 3
    assert [i["path"] for i in files.ok("list", prefix="d/")["items"]] == [
        "d/a.mp3",
        "d/b.mp3",
    ]


def test_account_deletion_and_export_take_the_files(world, monkeypatch):
    files = Files(world)
    assert (
        files.code(
            "upload", path="me", type="audio/mpeg", size=1, user_id=str(ObjectId())
        )
        == "unknown_user"
    )
    world.db.mini_consents.insert_one({"app_id": files.key, "user_id": world.me})
    files.put("mine.mp3", b"mine", user_id=str(world.me))
    files.put("app.mp3", b"app")
    files.ok(
        "upload", path="late.mp3", type="audio/mpeg", size=2, user_id=str(world.me)
    )
    archive = io.BytesIO()
    with data_export.zipfile.ZipFile(archive, "w") as out:
        data_export.add_app_files(app.state, world.me, out)
    assert data_export.zipfile.ZipFile(archive).namelist() == [
        f"files/{files.key}/mine.mp3"
    ]
    target = SimpleNamespace(ids=[world.me])
    monkeypatch.setattr(account_deletion, "file_keys", lambda db, target: [])
    account_deletion.erase_files(app.state, None, target)
    assert files.used() == (3, 1)
    assert [i["path"] for i in files.ok("list")["items"]] == ["app.mp3"]


def test_a_deleted_app_loses_its_folder_after_thirty_days(world):
    files = Files(world)
    files.put("a.mp3", b"1")
    app_files.retire(world.db, files.key)
    assert files.code("usage") == "files_disabled"
    app_files.cleanup(app.state)
    assert files.s3.objects
    world.db.app_file_retired.update_one(
        {}, {"$set": {"delete_at": now() - timedelta(seconds=1)}}
    )
    app_files.cleanup(app.state)
    assert not files.s3.objects and not world.db.app_files.count_documents({})


def test_owner_cli_uses_a_normal_login(world):
    files = Files(world)
    base = f"/api/v1/apps/{files.key}/files"
    headers = {
        "Authorization": "Bearer " + world.token("21id-cli", "apps:manage"),
    }
    send = world.client
    started = send.post(
        base + "/uploads",
        headers=headers,
        json={"path": "a.txt", "type": "text/plain", "size": 2},
    ).json()
    files.send(started, b"hi")
    done = send.post(
        base + "/complete", headers=headers, json={"upload_id": started["upload_id"]}
    )
    assert done.json()["path"] == "a.txt", done.text
    assert send.get(base, headers=headers).json()["items"]
    assert send.get(base + "/usage", headers=headers).json()["bytes"] == 2
    assert send.delete(base, headers=headers, params={"path": "a.txt"}).is_success
    other = {
        "Authorization": "Bearer "
        + world.token("21id-cli", "apps:manage", user=ObjectId())
    }
    assert send.get(base, headers=other).status_code in (401, 404)
    assert send.get(f"/api/admin/apps/{files.key}/files").json()["hosted"] is True
    assert send.get("/api/admin/files").json()["items"][0]["app_id"] == files.key


def test_the_real_client_signs_length_and_type(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDEXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    state = SimpleNamespace(
        settings=SimpleNamespace(
            s3_endpoint="https://s3.invalid", s3_region="us-east-1"
        )
    )
    url = app_files.storage(state).generate_presigned_url(
        "put_object",
        Params={
            "Bucket": "b",
            "Key": "k",
            "ContentType": "audio/mpeg",
            "ContentLength": 5,
        },
        ExpiresIn=60,
    )
    query = parse_qs(urlsplit(url).query)
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert {"content-length", "content-type"} <= set(
        query["X-Amz-SignedHeaders"][0].split(";")
    )
    assert not [name for name in query if "checksum" in name.lower()]


def test_an_upload_address_cannot_change_a_completed_file(world):
    files = Files(world)
    started = files.ok("upload", path="a.mp3", type="audio/mpeg", size=5)
    assert files.send(started, b"first") == 200
    files.ok("complete", upload_id=started["upload_id"])
    assert files.send(started, b"other") == 200
    assert files.get("a.mp3")[1] == b"first"


def test_the_sweep_removes_old_temporary_objects_and_unfinished_parts(world):
    files = Files(world)
    files.put("keep.mp3", b"kept")
    started = files.ok("upload", path="a.mp3", type="audio/mpeg", size=5)
    files.send(started, b"12345")
    files.ok("upload", path="long.mp3", type="audio/mpeg", size=60 * MB)
    # Nothing in the database knows them any more.
    world.db.app_file_uploads.delete_many({})
    app_files.cleanup(app.state)
    assert len(files.s3.objects) == 2 and len(files.s3.uploads) == 1
    old = now() - timedelta(days=1)
    for stored in files.s3.objects.values():
        stored["modified"] = old
    for unfinished in files.s3.uploads.values():
        unfinished["started"] = old
    app_files.cleanup(app.state)
    assert not files.s3.uploads
    assert [o["body"] for o in files.s3.objects.values()] == [b"kept"]


def test_the_default_bucket():
    assert Settings.model_fields["app_files_bucket"].default == "miniapp-files"
