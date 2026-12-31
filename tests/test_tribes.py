from datetime import timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from web21.main import app
from web21.sessions import now
from web21.tribes import Metadata, resolve

from .test_api import client as client
from .test_login import signed


def request():
    return Request({"type": "http", "app": app})


def test_school_membership_cache_preserves_manual_data(client, monkeypatch):
    db = app.state.db
    user = db.user.find_one()
    db.web_tribes.insert_one(
        dict(
            campus="TAS",
            name="Manual",
            members=[user["_id"]],
            logo="https://example.org/logo",
        )
    )
    calls = []

    def upstream(req, path, *, actor):
        calls.append((path, actor))
        return {"coalitionId": 319, "name": "Capybaras"}

    monkeypatch.setattr("web21.school.call", upstream)
    row = resolve(request(), user)
    assert row["tribe_id"] == "319"
    assert row["campus"] == "TAS"
    assert row["tribe_name"] == "Capybaras"
    assert now() < row["expires_at"] <= now() + timedelta(hours=1)
    assert resolve(request(), user)["tribe_id"] == "319"
    assert calls == [("/v1/participants/student/coalition", user["_id"])]
    manual = db.web_tribes.find_one()
    assert manual["members"] == [user["_id"]]
    assert manual["logo"] == "https://example.org/logo"


def test_unavailable_or_invalid_school_data_never_grants_stale_membership(
    client, monkeypatch
):
    user = app.state.db.user.find_one()
    app.state.db.web_school_tribe_memberships.insert_one(
        dict(
            _id=user["_id"],
            campus="TAS",
            tribe_id="1",
            tribe_name="Old",
            expires_at=now() - timedelta(seconds=1),
        )
    )

    def unavailable(*args, **kwargs):
        raise HTTPException(503, "Unavailable")

    monkeypatch.setattr("web21.school.call", unavailable)
    assert resolve(request(), user) is None
    assert (
        app.state.db.web_school_tribe_memberships.find_one({"_id": user["_id"]}) is None
    )
    for data in (
        {"id": 319, "name": "Wrong schema"},
        {"coalitionId": True, "name": "Bad"},
        {},
        None,
    ):
        monkeypatch.setattr("web21.school.call", lambda *a, data=data, **kw: data)
        assert resolve(request(), user) is None
        assert app.state.db.web_school_tribe_memberships.count_documents({}) == 0


def test_school_tribes_resolves_active_session_only(client, monkeypatch):
    assert client.get("/api/school/tribes").status_code == 401
    client.post("/api/login", json=signed(True))
    seen = []

    def upstream(req, path, *, actor):
        seen.append((path, actor))
        return {"coalitionId": 319, "name": "Capybaras"}

    monkeypatch.setattr("web21.school.call", upstream)
    response = client.get("/api/school/tribes?nickname=someone")
    assert response.status_code == 200
    assert response.json()["membership"] == {"id": "319", "name": "Capybaras"}
    assert seen == [
        ("/v1/participants/student/coalition", app.state.db.user.find_one()["_id"])
    ]


def test_membership_refreshes_on_campus_change_and_ignores_unverified(
    client, monkeypatch
):
    user = app.state.db.user.find_one()
    app.state.db.web_school_tribe_memberships.insert_one(
        dict(
            _id=user["_id"],
            campus="OTHER",
            tribe_id="1",
            tribe_name="Old",
            expires_at=now() + timedelta(hours=1),
        )
    )
    monkeypatch.setattr(
        "web21.school.call", lambda *a, **kw: {"coalitionId": 2, "name": "New"}
    )
    assert resolve(request(), user)["tribe_id"] == "2"
    assert resolve(request(), {**user, "is_verified": False}) is None


@pytest.mark.parametrize(
    "svg",
    [
        '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        '<svg onload="alert(1)"/>',
        "<svg><foreignObject/></svg>",
        '<svg><image href="https://example.org/track"/></svg>',
        '<svg><path fill="url(https://example.org)"/></svg>',
        '<!DOCTYPE svg [<!ENTITY x "hello">]><svg>&x;</svg>',
        "<svg><style>path{fill:red}</style></svg>",
        "<svg>" + "<g/>" * 256 + "</svg>",
    ],
)
def test_svg_rejects_active_or_external_content(svg):
    with pytest.raises(ValidationError):
        Metadata(campus="TAS", tribe="Capybaras", color="#abcdef", svg=svg)


def test_admin_lists_only_fresh_distinct_school_ids_separate_from_artwork(client):
    db = app.state.db
    client.post("/api/login", json=signed(True))
    user = db.user.find_one()
    db.web_school_tribe_memberships.insert_many(
        [
            dict(
                _id="synthetic-first",
                campus="TAS",
                tribe_id="319",
                tribe_name="Capybaras",
                expires_at=now() + timedelta(minutes=10),
            ),
            dict(
                _id="synthetic-second",
                campus="TAS",
                tribe_id="319",
                tribe_name="Capybaras",
                expires_at=now() + timedelta(minutes=20),
            ),
            dict(
                _id="synthetic-expired",
                campus="TAS",
                tribe_id="999",
                tribe_name="Expired",
                expires_at=now() - timedelta(seconds=1),
            ),
            dict(
                _id="synthetic-missing-expiry",
                campus="TAS",
                tribe_id="998",
                tribe_name="Missing",
            ),
            dict(
                _id="synthetic-invalid",
                campus="TAS",
                tribe_id="manual",
                tribe_name="Invalid",
                expires_at=now() + timedelta(minutes=10),
            ),
        ]
    )
    db.web_tribes.insert_one(
        dict(campus="TAS", name="Manual label", tribe_id="777", color="#abcdef")
    )
    assert client.get("/api/admin/tribes").status_code == 403
    app.state.settings.global_admin_ids = str(user["_id"])
    result = client.get("/api/admin/tribes").json()
    assert result["school_tribes"] == [
        {"campus": "TAS", "tribe_id": "319", "tribe": "Capybaras"}
    ]
    assert result["school_tribes_truncated"] is False
    assert result["tribes"][0]["tribe"] == "Manual label"
    assert "tribe_id" not in result["tribes"][0]


def test_admin_school_id_listing_is_bounded_after_deduplication(client):
    db = app.state.db
    client.post("/api/login", json=signed(True))
    app.state.settings.global_admin_ids = str(db.user.find_one()["_id"])
    db.web_school_tribe_memberships.insert_many(
        [
            dict(
                _id=f"synthetic-tribe-{i}",
                campus="TAS",
                tribe_id=str(i),
                tribe_name=f"Tribe {i}",
                expires_at=now() + timedelta(minutes=10),
            )
            for i in range(1, 202)
        ]
    )
    result = client.get("/api/admin/tribes").json()
    assert len(result["school_tribes"]) == 200
    assert result["school_tribes_truncated"] is True
    assert all(
        set(row) == {"campus", "tribe_id", "tribe"} for row in result["school_tribes"]
    )


def test_admin_metadata_cannot_change_membership(client):
    db = app.state.db
    assert client.get("/api/admin/tribes").status_code == 401
    client.post("/api/login", json=signed(True))
    payload = dict(
        campus="TAS",
        tribe="Capybaras",
        color="#12aBef",
        svg='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0L10 10" fill="none" stroke="#fff"/></svg>',
    )
    assert client.patch("/api/admin/tribes", json=payload).status_code == 403
    user = db.user.find_one()
    app.state.settings.global_admin_ids = str(user["_id"])
    db.web_tribes.insert_one(
        dict(
            campus="TAS",
            name="Capybaras",
            members=[user["_id"]],
            logo="https://example.org/manual",
        )
    )
    assert (
        client.patch(
            "/api/admin/tribes", json={**payload, "tribe_id": "999"}
        ).status_code
        == 422
    )
    assert client.patch("/api/admin/tribes", json=payload).json() == payload
    stored = db.web_tribes.find_one()
    assert stored["members"] == [user["_id"]]
    assert stored["logo"] == "https://example.org/manual"
    assert db.web_school_tribe_memberships.count_documents({}) == 0
    listing = client.get("/api/admin/tribes").json()
    assert listing["campuses"] == ["TAS"]
    assert listing["tribes"][0]["svg"] == payload["svg"]
    assert (
        client.patch("/api/admin/tribes", json={**payload, "color": "red"}).status_code
        == 422
    )
    assert (
        client.patch(
            "/api/admin/tribes", json={**payload, "campus": "UNKNOWN"}
        ).status_code
        == 404
    )
