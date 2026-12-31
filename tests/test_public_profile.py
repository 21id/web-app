from unittest.mock import Mock

from bson import ObjectId

from web21.main import app

from .test_api import client as client
from .test_login import signed


def test_public_profile_visibility_order_and_legacy_link(client):
    state = app.state
    db = state.db
    user = db.user.find_one()
    uid = user["_id"]
    state.settings.s3_bucket = "test"
    body = Mock()
    body.iter_chunks.return_value = iter([b"test image"])
    state.s3 = Mock()
    state.s3.get_object.return_value = {"Body": body}
    db.web_profiles.insert_one(
        {
            "_id": uid,
            "name": "Alex",
            "surname": "Example",
            "phone_number": "+998123456789",
            "photo": "profiles/photo.jpg",
        }
    )
    db.web_cards.insert_one({"_id": uid})
    db.web_apps.insert_many(
        [
            {"_id": "approved", "owner": uid, "status": "approved"},
            {"_id": "pending", "owner": uid, "status": "pending"},
        ]
    )
    short = "/api/p/STUDENT"
    legacy = f"/api/p/{uid}"
    photo = "/api/p/student/photo"
    # Unpublished pages are indistinguishable from unknown students.
    unknown = client.get("/api/p/nobody")
    for path in (short, legacy):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json() == unknown.json()
    assert client.get(photo).status_code == 404
    assert client.get("/api/public-profile").status_code == 401
    assert (
        client.patch("/api/public-profile", json={"enabled": True}).status_code == 401
    )
    assert client.post("/api/login", json=signed(True)).is_success

    settings = {
        "enabled": True,
        "show_name": True,
        "show_photo": True,
        "modules": [
            {"type": "stats"},
            {
                "type": "portfolio",
                "entries": [
                    {
                        "title": "Project",
                        "url": "https://example.org/project",
                        "description": "Description",
                    }
                ],
            },
            {
                "type": "resume",
                "summary": "Experience",
                "link": {
                    "title": "Read my résumé",
                    "url": "https://example.org/cv.pdf",
                },
            },
            {
                "type": "social",
                "entries": [{"title": "LinkedIn", "url": "https://example.org/social"}],
            },
        ],
    }
    assert client.patch("/api/public-profile", json=settings).json() == settings
    assert client.get("/api/public-profile").json()["settings"] == settings
    public = client.get(short)
    assert public.json() == {
        "nickname": "student",
        "name": "Alex Example",
        "photo_url": photo,
        "modules": settings["modules"],
        "stats": {"campus": "TAS", "wave": "Alpha", "projects": 1},
    }
    assert public.headers["cache-control"] == "no-store"
    assert client.get(legacy).json() == public.json()
    image = client.get(photo)
    assert image.content == b"test image"
    assert image.headers["cache-control"] == "no-store"
    body.close.assert_called_once()

    assert client.patch(
        "/api/public-profile", json={**settings, "enabled": False}
    ).is_success
    assert client.get(short).status_code == 404
    assert client.get(legacy).status_code == 404
    assert client.get(photo).status_code == 404
    assert (
        client.get("/api/public-profile").json()["settings"]["modules"]
        == settings["modules"]
    )


def test_public_profile_validates_links_and_subject(client):
    db = app.state.db
    db.user.insert_one({"_id": ObjectId(), "nickname": "invited", "is_verified": False})
    assert client.get("/api/p/invited").status_code == 404
    assert client.post("/api/login", json=signed(True)).is_success
    for modules in (
        [{"type": "stats"}, {"type": "stats"}],
        [
            {
                "type": "social",
                "entries": [{"title": "Bad", "url": "http://example.org"}],
            }
        ],
        [
            {
                "type": "social",
                "entries": [{"title": "Bad", "url": "https://user@example.org"}],
            }
        ],
        [
            {
                "type": "social",
                "entries": [{"title": "Bad", "url": "javascript:alert(1)"}],
            }
        ],
    ):
        assert (
            client.patch("/api/public-profile", json={"modules": modules}).status_code
            == 422
        )
    assert (
        client.patch("/api/public-profile", json={"phone_number": "123456"}).status_code
        == 422
    )
    assert (
        client.patch(
            "/api/public-profile",
            json={"enabled": True},
            headers={
                "X-21ID-Account": str(ObjectId()),
            },
        ).status_code
        == 409
    )
    assert client.get("/api/public-profile").json()["settings"]["modules"] == []
