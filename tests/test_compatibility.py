"""Compatibility dates and opening without sign-in. Synthetic only."""

from uuid import uuid4

import pytest

from web21 import compatibility

from .test_mini_apps import RUNTIME
from .test_mini_apps import client as client
from .test_mini_apps import world as world

NEW = {
    "version": 3,
    "compatibility_date": "2027-01-01",
    "compatibility_flags": [],
}
OLD = NEW | {"version": 2, "compatibility_date": "2026-12-31"}


def release(world, key, body=NEW):
    return world.client.post(
        "/api/internal/mini/release", json={"app_id": key, **body}, headers=RUNTIME
    )


def test_a_release_decides_by_date_and_flag():
    def app(date, *flags):
        return {"release": {"compatibility_date": date, "compatibility_flags": flags}}

    flag, off = "optional_sign_in", "sign_in_on_open"
    assert not compatibility.has({}, flag)
    assert not compatibility.has(app("2026-12-31"), flag)
    assert compatibility.has(app("2027-01-01"), flag)
    assert not compatibility.has(app("2027-01-01", off), flag)
    assert compatibility.has(app("2026-12-31", flag), flag)
    assert compatibility.has({}, flag, "2027-01-01")
    assert not compatibility.has(app("2027-01-01"), flag, "2026-12-31")


def test_the_host_stores_only_releases_the_platform_knows(world):
    key = world.app()
    for bad in (
        {"compatibility_date": "2999-01-01"},
        {"compatibility_date": "2027-02-30"},
        {"compatibility_flags": ["nope"]},
        {"compatibility_flags": ["optional_sign_in", "sign_in_on_open"]},
    ):
        assert release(world, key, NEW | bad).status_code == 422, bad
    assert release(world, str(uuid4())).status_code == 404
    assert release(world, key).status_code == 204
    url = "/api/internal/mini/apps"
    (row,) = world.client.get(url, headers=RUNTIME).json()["items"]
    assert row["release"] == NEW
    people = world.client.post(
        "/api/internal/mini/people",
        json={"app_id": key, "user_ids": [str(world.me), "nobody"]},
        headers=RUNTIME,
    ).json()["items"]
    assert list(people) == [str(world.me)]


def test_it_opens_without_a_word_about_the_student(world):
    key = world.app("contacts:read")
    release(world, key)
    opened = world.launch(key)
    assert opened.status_code == 200
    assert set(opened.json()) == {"url", "protocol", "consent", "scopes"}
    assert (opened.json()["protocol"], opened.json()["consent"]) == (2, "required")
    assert [s["id"] for s in opened.json()["scopes"]] == ["contacts:read"]
    assert world.db.mini_launches.count_documents({}) == 0
    refused = world.launch(key, sign_in=True)
    assert refused.json()["code"] == "consent_required"
    world.consent(key, "contacts:read")
    assert world.launch(key).json()["consent"] == "granted"
    signed = world.launch(key, sign_in=True).json()
    session = world.exchange(key, signed["data"]).json()["session"]
    assert world.call(key, "21id", "contacts", session).status_code == 200
    world.client.delete(f"/api/mini-apps/{key}/consent")
    assert world.launch(key).json()["consent"] == "required"
    gone = world.call(key, "21id", "contacts", session)
    assert (gone.status_code, gone.json()["code"]) == (401, "invalid_session")


def test_an_app_without_permissions_must_also_be_agreed_to(world):
    key = world.app()
    data = world.launch(key).json()["data"]  # Before the switch nothing is asked.
    release(world, key)
    assert world.exchange(key, data).json()["code"] == "consent_required"
    refused = world.launch(key, sign_in=True)
    assert (refused.status_code, refused.json()["scopes"]) == (409, [])
    item = world.client.get("/api/mini-apps").json()["items"][0]
    assert item["consent"] == "required"
    world.consent(key)
    signed = world.launch(key, sign_in=True).json()
    assert world.exchange(key, signed["data"]).status_code == 200


def test_a_rollback_brings_the_old_behaviour_back(world):
    key = world.app("contacts:read")
    release(world, key)
    assert world.launch(key).status_code == 200
    release(world, key, OLD)
    assert world.launch(key).status_code == 409
    world.consent(key, "contacts:read")
    assert set(world.launch(key).json()) == {"url", "data"}


@pytest.mark.parametrize(
    ("body", "code"), [(None, "invalid_session"), (NEW, "unauthenticated")]
)
def test_calls_of_a_visitor(world, body, code):
    key = world.app("school:read")
    if body:
        release(world, key, body)
    for api, method in (("21id", "me"), ("school21", "profile")):
        answer = world.call(key, api, method)
        assert (answer.status_code, answer.json()["code"]) == (401, code)
    wrong = world.call(key, "21id", "me", "21mini_unknown")
    assert (wrong.status_code, wrong.json()["code"]) == (401, "invalid_session")


def test_visitors_of_the_portal_find_only_apps_that_open_for_them(world):
    world.client.cookies.clear()
    keys = {
        "open": world.app(),
        "old": world.app(),
        "hidden": world.app(mini={"hidden": True}),
        "draft": world.app(mini={"status": "draft"}),
    }
    for name, key in keys.items():
        release(world, key, OLD if name == "old" else NEW)
    for name, key in keys.items():
        slug = world.db.web_apps.find_one({"_id": key})["mini"]["slug"]
        answer = world.client.get("/api/public/mini-apps/" + slug)
        assert answer.status_code == (200 if name == "open" else 404), name
        if name == "open":
            assert answer.json()["id"] == key
            assert "author" not in answer.json()


def test_the_version_header_takes_known_dates_only(world):
    url = "/api/v1/sandbox/students"
    for bad in ("2999-01-01", "yesterday", "2027-1-1"):
        answer = world.client.get(url, headers={"21ID-Version": bad})
        assert (answer.status_code, answer.json()["code"]) == (400, "invalid_version")
    answer = world.client.get(url, headers={"21ID-Version": "2026-12-31"})
    assert answer.status_code == 401
    assert answer.headers["21ID-Version"] == "2026-12-31"
    assert "21ID-Version" not in world.client.get(url).headers
