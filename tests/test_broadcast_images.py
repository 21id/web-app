"""The one picture of a broadcast message. Synthetic data only."""

from io import BytesIO

from PIL import Image

from web21.main import app

from .test_admin_tools import draft
from .test_admin_tools import world as world
from .test_api import client as client
from .test_broadcast_limits import recent, stale

URL = "/api/admin/broadcasts"


def picture(size=(3000, 1500), kind="PNG", mode="RGBA", color=(0, 0, 0, 0)):
    output = BytesIO()
    Image.new(mode, size, color).save(output, format=kind)
    return output.getvalue()


def put(client, row, content, revision=None):
    return client.put(
        f"{URL}/{row['id']}/image",
        files={"file": ("a", content)},
        data={"revision": str(revision or row["revision"])},
    )


def code(response):
    return response.json()["code"]


def test_upload_is_cleaned_replaced_and_removed(world):
    client, db, *_ = world
    row = draft(client)
    path = f"{URL}/{row['id']}/image"
    saved = put(client, row, picture())
    assert saved.status_code == 200, saved.text
    image = saved.json()["image"]
    assert (image["width"], image["height"]) == (2560, 1280)
    got = client.get(path)
    assert got.headers["content-type"] == "image/jpeg"
    assert got.headers["cache-control"] == "no-store"
    assert got.headers["x-content-type-options"] == "nosniff"
    with Image.open(BytesIO(got.content)) as clean:
        assert clean.format == "JPEG" and clean.getpixel((0, 0)) == (255, 255, 255)
        assert not clean.getexif()
    again = put(client, saved.json(), picture((20, 30), "WEBP"))
    assert again.json()["image"]["sha256"] != image["sha256"]
    assert db.broadcast_images.count_documents({}) == 1
    # A request made against the old revision changes nothing.
    assert put(client, row, picture()).status_code == 409
    assert db.broadcast_images.find_one()["width"] == 20
    gone = client.delete(f"{path}?revision={again.json()['revision']}")
    assert gone.status_code == 200 and gone.json()["image"] is None
    assert not db.broadcast_images.count_documents({})


def test_deleting_a_draft_deletes_its_image(world):
    client, db, *_ = world
    row = draft(client)
    assert put(client, row, picture()).status_code == 200
    assert client.delete(f"{URL}/{row['id']}").status_code == 204
    assert not db.broadcast_images.count_documents({})


def test_wrong_and_oversized_files_are_refused(world):
    client, db, *_ = world
    row = draft(client)
    for content, status, expected in (
        (b"not an image", 422, "invalid_image"),
        (picture((10, 10), "GIF", "P", 0), 422, "invalid_image"),
        (picture((7000, 7000), "PNG", "1", 0), 422, "invalid_image"),
        (picture((2100, 100)), 422, "invalid_image"),
        (b"0" * (10 * 1024 * 1024 + 1), 413, "image_too_large"),
    ):
        response = put(client, row, content)
        assert (response.status_code, code(response)) == (status, expected)
    assert not db.broadcast_images.count_documents({})
    assert db.broadcasts.find_one()["revision"] == 1


def test_caption_limit_holds_both_ways(world):
    client, db, *_ = world
    long = draft(client, texts={"en": "ok", "ru": "x" * 1025})
    assert code(put(client, long, picture())) == "caption_too_long"
    row = draft(client, texts={"en": "x" * 1024})
    saved = put(client, row, picture()).json()
    refused = client.patch(
        f"{URL}/{row['id']}",
        json={"revision": saved["revision"], "texts": {"en": "x" * 1025}},
    )
    assert code(refused) == "caption_too_long"


def test_only_admins_with_a_recent_sign_in_change_a_default(world):
    client, db, me, other = world
    row = draft(client)
    recent(db, me)
    path = f"{URL}/{row['id']}"
    assert client.patch(f"{path}/default", json={"is_default": True}).status_code == 200
    stale(db)
    assert put(client, row, picture()).status_code == 428
    assert client.delete(f"{path}/image?revision=1").status_code == 428
    app.state.settings.global_admin_ids = ""
    assert put(client, row, picture()).status_code == 403
    assert client.get(f"{path}/image").status_code == 403
    assert not db.broadcast_images.count_documents({})
