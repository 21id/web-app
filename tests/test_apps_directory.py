"""One app with an optional mini-app, sign-in page and the public directory. Synthetic only."""

import threading
from uuid import uuid4

import httpx
import pytest
from pymongo.errors import OperationFailure

from web21 import mini_apps
from web21.main import app

from .test_api import client as client
from .test_mini_apps import world as world
from .test_platform import bearer, registration

ADDRESSES = ("url", "domain", "redirect_uri")


def mini(slug="rooms", source="hosted", **extra):
    return {"source": source, "slug": slug, "scopes": [], **extra}


def hosted(slug="rooms", **extra):
    """A creation request that leaves the addresses to the server."""
    body = registration(scopes=["openid", "profile"], scope_reasons={}, **extra)
    for field in ADDRESSES:
        del body[field]
    return {**body, "mini": mini(slug)}


def external(**extra):
    """A request with the developer's own addresses and known permissions."""
    return registration(scopes=["openid", "profile"], scope_reasons={}, **extra)


def create(world, body):
    return world.client.post("/api/apps", json=body)


def test_hosted_app_gets_its_addresses(world):
    response = create(world, hosted())
    assert response.status_code == 201, response.text
    row = response.json()
    address = "https://rooms.21app.uz/"
    assert (row["url"], row["domain"], row["redirect_uri"]) == (
        address,
        "rooms.21app.uz",
        address,
    )
    assert row["status"] == row["mini"]["status"] == "pending"
    assert row["mini"]["scopes"] == ["openid"] and row["login_url"] is None
    assert row["secret_rotation_required"] is False
    # Nothing hosted is a production address before both reviews.
    assert row["redirect_uris"] == [address]
    assert world.db.mini_slugs.find_one({"_id": "rooms"})["app_id"] == row["id"]


def test_draft_is_kept_from_review(world):
    body = hosted()
    body["mini"]["submit"] = False
    assert create(world, body).json()["mini"]["status"] == "draft"


@pytest.mark.parametrize(
    "body",
    [
        # External mini-app, or none at all: the addresses are the developer's.
        {**hosted(), "mini": mini(source="external", url="https://rooms.example.org/")},
        {k: v for k, v in hosted().items() if k != "mini"},
        # Hosted with only part of them.
        {**hosted(), "domain": "rooms.21app.uz"},
    ],
)
def test_missing_addresses_are_refused(world, body):
    response = create(world, body)
    assert response.status_code == 422
    assert response.json()["code"] == "app_address_required"
    assert not world.db.web_apps.count_documents({})
    assert not world.db.mini_slugs.count_documents({})


def test_taken_and_reserved_names(world):
    assert create(world, hosted()).status_code == 201
    response = create(world, hosted())
    assert response.status_code == 409 and response.json()["code"] == "slug_taken"
    for name in ("admin", "my-21id"):
        response = create(world, hosted(name))
        assert response.status_code == 422
        assert response.json()["code"] == "slug_reserved"
    assert world.db.web_apps.count_documents({}) == 1
    assert world.db.mini_slugs.count_documents({}) == 1


def test_failed_insert_releases_only_its_reservation(world, monkeypatch):
    mini_apps.reserve_slug(world.db, "older", "another-app")

    def fail(*args, **kwargs):
        raise OperationFailure("down")

    collection = type(world.db.web_apps)
    original = collection.insert_one
    monkeypatch.setattr(
        collection,
        "insert_one",
        lambda self, *a, **k: (
            fail() if self.name == "web_apps" else original(self, *a, **k)
        ),
    )
    with pytest.raises(OperationFailure):
        create(world, hosted())
    assert [r["_id"] for r in world.db.mini_slugs.find()] == ["older"]


def test_failed_client_registration_releases_the_name(world):
    app.state.hydra = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(500)),
        base_url="https://hydra",
    )
    assert create(world, hosted()).status_code == 503
    assert not world.db.mini_slugs.count_documents({})
    assert not world.db.web_apps.count_documents({})


def test_two_creates_with_one_name(world):
    gate = threading.Barrier(2, timeout=10)
    # Both pass validation and meet at the reservation.
    reserve = mini_apps.reserve_slug

    def reserve_together(*args):
        gate.wait()
        return reserve(*args)

    mini_apps.reserve_slug = reserve_together
    codes = []
    try:
        threads = [
            threading.Thread(
                target=lambda: codes.append(create(world, hosted()).status_code)
            )
            for _ in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    finally:
        mini_apps.reserve_slug = reserve
    assert sorted(codes) == [201, 409]
    assert world.db.web_apps.count_documents({}) == 1
    assert world.db.mini_slugs.count_documents({}) == 1


def test_has_mini_filter(world):
    plain = create(world, external()).json()
    both = create(world, hosted()).json()
    assert plain["mini"] is None

    def ids(query):
        return {row["id"] for row in world.client.get("/api/apps" + query).json()}

    assert ids("") == {plain["id"], both["id"]}
    assert ids("?has_mini=true") == {both["id"]}
    assert ids("?has_mini=false") == {plain["id"]}
    token = {"Authorization": "Bearer " + world.token("21id-cli", "apps:manage")}
    listed = world.client.get("/api/v1/apps?has_mini=true", headers=token)
    assert [row["id"] for row in listed.json()] == [both["id"]]


def test_console_creates_both(world):
    token = {"Authorization": "Bearer " + world.token("21id-cli", "apps:manage")}
    response = world.client.post("/api/v1/apps", json=hosted(), headers=token)
    assert response.status_code == 201, response.text
    assert response.json()["mini"]["slug"] == "rooms"


@pytest.mark.parametrize(
    "login_url",
    [
        "https://other.example.com/login",
        "https://example.org.evil.com/login",
        "http://example.org/login",
        "https://user@example.org/login",
        "https://example.org/" + "a" * 500,
    ],
)
def test_login_page_must_be_on_the_apps_domain(world, login_url):
    assert create(world, external(login_url=login_url)).status_code == 422


def test_login_page_is_saved(world):
    row = create(world, external(login_url="https://example.org/login")).json()
    assert row["login_url"] == "https://example.org/login"


def publish(world, status="approved", **extra):
    key = str(uuid4())
    world.db.web_apps.insert_one(
        {
            "_id": key,
            "owner": world.developer,
            "status": status,
            "client_id": "secret-client-" + key,
            "test_client_id": "secret-test-" + key,
            "name": key,
            "description": "Plans",
            "scopes": ["openid"],
            "review_reason": "secret-note",
            "url": "https://example.org/",
            "domain": "example.org",
            **extra,
        }
    )
    return key


def listing(**extra):
    return {
        "source": "hosted",
        "url": "",
        "slug": "s" + uuid4().hex[:8],
        "status": "approved",
        "scopes": ["openid"],
        **extra,
    }


def directory(world, **headers):
    response = world.client.get("/api/public/apps", headers=headers)
    assert response.status_code == 200, response.text
    return response


def test_public_directory_lists_approved_apps_only(world):
    site = publish(world)
    direct = publish(world, login_url="https://example.org/login")
    with_mini = publish(world, mini=listing(slug="chess"))
    # A hidden or unreviewed mini-app leaves only the reviewed site.
    hidden_mini = publish(world, mini=listing(hidden=True))
    for status in ("pending", "rejected", "suspended", "editing"):
        publish(world, status=status)
    publish(world, directory_hidden=True)
    # A hosted app whose mini-app is not listed has nothing to open.
    publish(
        world,
        url="https://draft.21app.uz/",
        domain="draft.21app.uz",
        mini=listing(slug="draft", status="pending"),
    )
    response = directory(world)
    items = {row["id"]: row for row in response.json()["items"]}
    assert set(items) == {site, direct, with_mini, hidden_mini}
    assert (items[site]["open_url"], items[site]["sign_in"]) == (
        "https://example.org/",
        "site",
    )
    assert (items[direct]["open_url"], items[direct]["sign_in"]) == (
        "https://example.org/login",
        "direct",
    )
    assert items[with_mini] == {
        "id": with_mini,
        "name": with_mini,
        "description": "Plans",
        "icon_url": "",
        "author": None,
        "has_mini": True,
        "mini_slug": "chess",
        "open_url": "https://chess.21app.uz/",
        "sign_in": "direct",
        "widgets": 0,
    }
    assert items[hidden_mini]["has_mini"] is False
    assert items[hidden_mini]["sign_in"] == "site"
    for secret in ("secret-client", "secret-test", "secret-note"):
        assert secret not in response.text
    assert str(world.developer) not in response.text


def test_public_directory_counts_live_widgets_and_names_public_authors(world):
    key = publish(world, mini=listing())
    # Two approved widgets, a draft and a hidden one.
    for extra in ({"live": {}}, {"live": {}}, {}, {"live": {}, "hidden": True}):
        world.db.web_widgets.insert_one({"app_id": key, **extra})
    world.db.user.insert_one(
        {"_id": world.developer, "nickname": "author", "is_verified": True}
    )
    world.db.web_public_profiles.insert_one({"_id": world.developer, "enabled": True})
    [row] = directory(world).json()["items"]
    assert row["widgets"] == 2 and row["author"] == "author"


def test_public_directory_cors_and_cache(world):
    app.state.settings.docs_origin = "https://docs.21id.uz"
    for origin in ("https://21id.uz", "https://21app.uz"):
        response = directory(world, Origin=origin)
        assert response.headers["Access-Control-Allow-Origin"] == origin
        assert "Access-Control-Allow-Credentials" not in response.headers
        assert response.headers["Cache-Control"] == "public, max-age=60"
        assert "Origin" in response.headers["Vary"]
    response = directory(world, Origin="https://evil.example")
    assert "Access-Control-Allow-Origin" not in response.headers


def test_hiding_from_the_directory(world):
    mine = publish(world, owner=world.me)
    theirs = publish(world)

    def hide(key, hidden=True):
        return world.client.patch(
            f"/api/apps/{key}/directory", json={"hidden": hidden}
        ).status_code

    assert hide(theirs) == 404
    assert "directory_hidden" not in world.db.web_apps.find_one({"_id": theirs})
    assert hide(mine) == 204
    assert [r["id"] for r in directory(world).json()["items"]] == [theirs]
    assert hide(mine, False) == 204
    app.state.settings.global_admin_ids = str(world.me)
    assert hide(theirs) == 204
    assert [r["id"] for r in directory(world).json()["items"]] == [mine]


def test_another_students_app_is_denied(world):
    theirs = publish(world)
    assert world.client.get("/api/apps").json() == []
    response = world.client.put("/api/apps/" + theirs, json=external())
    assert response.status_code == 404
    token = {"Authorization": "Bearer " + world.token("x", "apps:manage")}
    assert (
        world.client.post("/api/v1/apps", json=hosted(), headers=token).status_code
        == 403
    )
    response = world.client.post("/api/v1/apps", json=hosted(), headers=bearer("no"))
    assert response.status_code == 401


def test_owner_and_administrator_see_the_directory_choice(world):
    mine = publish(world, owner=world.me)

    def choice():
        [row] = world.client.get("/api/apps").json()
        return row["directory_hidden"]

    assert choice() is False
    world.client.patch(f"/api/apps/{mine}/directory", json={"hidden": True})
    assert choice() is True
    app.state.settings.global_admin_ids = str(world.me)
    seen = world.client.get(f"/api/admin/apps/{mine}").json()
    assert seen["directory_hidden"] is True
    publish(world)
    assert "directory_hidden" not in directory(world).text


@pytest.mark.parametrize("path", ["edit", "change"])
def test_an_older_client_keeps_the_login_page(world, path):
    page = "https://example.org/login"
    key = create(world, external(login_url=page)).json()["id"]
    if path == "change":
        world.db.web_apps.update_one({"_id": key}, {"$set": {"status": "approved"}})

    def send(**fields):
        body = external(**fields)
        if path == "edit":
            response = world.client.put(f"/api/apps/{key}", json=body)
        else:
            response = world.client.post(f"/api/admin/apps/{key}/change", json=body)
        assert response.status_code == 200, response.text
        row = world.db.web_apps.find_one({"_id": key})
        return (row if path == "edit" else row["change"])["login_url"]

    assert send() == page
    assert send(login_url=None) == ""
    assert send() == ""
    assert send(login_url=page) == page
    # A login page of the old domain cannot follow the app to another one.
    moved = {
        "url": "https://new.example.org/",
        "domain": "new.example.org",
        "redirect_uri": "https://new.example.org/callback",
    }
    assert send(**moved) == ""


@pytest.mark.parametrize("name", ["admin", "my-21id", "directory"])
def test_reserved_names_have_one_code(world, name):
    key = create(world, external()).json()["id"]
    body = mini(name)
    response = world.client.put(f"/api/apps/{key}/mini", json=body)
    assert response.status_code == 422
    assert response.json()["code"] == "slug_reserved"
