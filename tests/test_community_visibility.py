"""Who may see a community, its Telegram link and its logo."""

from io import BytesIO
from unittest.mock import Mock

import pytest
from PIL import Image

from web21.communities import link_kind
from web21.photos import clean_photo

from .test_management import client as client
from .test_management import portal as portal

PRIVATE = "https://t.me/+AbCdEfGhIjKlMnOp"
PUBLIC = "https://t.me/chess_club"


@pytest.fixture
def club(portal, monkeypatch):
    """A private community of `other`, with a private Telegram link."""
    c, state, me, other = portal
    store = Mock()
    store.get_object.side_effect = lambda **_: {"Body": BytesIO(b"jpeg")}
    monkeypatch.setattr(state, "s3", store, raising=False)
    state.settings.s3_bucket = "bucket"
    state.db.chat.insert_one(
        dict(
            community_id="club",
            title="Chess",
            owner_id=other,
            visibility="private",
            telegram_link=PRIVATE,
            is_public=False,
            listed=False,
        )
    )
    return c, state, me, other


def join(state, uid, current=True):
    state.db.community_membership.insert_one(
        {"community_id": "club", "user_id": uid, "is_current": current}
    )


def change(state, **values):
    state.db.chat.update_one({"community_id": "club"}, {"$set": values})


def row(state):
    return state.db.chat.find_one({"community_id": "club"})


def revision(c):
    return c.get("/api/admin/communities/club").json()["revision"]


def listed(c):
    """The community as both student lists show it, or None."""
    useful = [ch for g in c.get("/api/peers/useful").json() for ch in g["chats"]]
    found = c.get("/api/communities/search").json()["items"]
    assert len(useful) == len(found) <= 1
    if not found:
        return None
    for key in ("visibility", "link"):
        assert useful[0][key] == found[0][key]
    return found[0]


@pytest.mark.parametrize(
    "link,kind",
    [
        (PUBLIC, "username"),
        (PRIVATE, "invite"),
        ("https://t.me/joinchat/AbCdEfGhIjKlMnOp", "invite"),
        ("https://t.me/+short", None),
        ("https://t.me/+" + "a" * 65, None),
        ("https://t.me/joinchat", None),
        ("http://t.me/chess_club", None),
        ("https://t.me/chess_club?start=1", None),
        ("https://t.me/chess_club/5", None),
        ("https://t.me/chess_club\n", None),
        ("https://t.me@evil.test/chess_club", None),
        ("https://evil.test/chess_club", None),
        (None, None),
    ],
)
def test_only_exact_telegram_links_are_accepted(link, kind):
    assert link_kind(link) == kind


def test_a_non_member_cannot_find_a_private_community_or_its_link(club):
    c, state, me, _ = club
    join(state, me, current=False)
    assert listed(c) is None
    hidden = c.get("/api/communities/club/link")
    unknown = c.get("/api/communities/unknown/link")
    assert hidden.status_code == unknown.status_code == 404
    assert hidden.json() == unknown.json()
    assert hidden.json()["code"] == "community_not_found"


@pytest.mark.parametrize("access", ["member", "owner_id", "manager_ids"])
def test_insiders_open_the_private_link_but_lists_never_carry_it(club, access):
    c, state, me, _ = club
    if access == "member":
        join(state, me)
    else:
        change(state, **{access: me if access == "owner_id" else [me]})
    item = listed(c)
    assert (item["visibility"], item["link"], item["url"]) == ("private", "open", None)
    assert c.get("/api/communities/club/link").json() == {"url": PRIVATE}
    for path in (
        "/api/peers/useful",
        "/api/peers/chats",
        "/api/communities/search",
        "/api/admin/communities",
    ):
        assert "AbCdEf" not in c.get(path).text, path


def test_an_administrator_sees_the_community_but_not_its_private_link(club):
    c, state, me, _ = club
    state.settings.global_admin_ids = str(me)
    assert listed(c)["link"] == "request"
    answer = c.get("/api/communities/club/link")
    assert answer.status_code == 403
    assert answer.json()["code"] == "community_link_restricted"
    detail = c.get("/api/admin/communities/club")
    assert detail.json()["has_link"] is True and "AbCdEf" not in detail.text


def test_a_public_community_is_open_to_everyone_and_old_flags_are_not_read(club):
    c, state, *_ = club
    change(state, visibility="public", telegram_link=PUBLIC)
    item = listed(c)
    assert (item["link"], item["url"]) == ("open", PUBLIC)
    assert c.get("/api/communities/club/link").json() == {"url": PUBLIC}
    change(state, telegram_link=None)
    assert listed(c)["link"] == "none"
    assert c.get("/api/communities/club/link").json()["code"] == "community_not_found"
    # A row the migration has not reached is private, whatever the old flags say.
    state.db.chat.update_one(
        {}, {"$unset": {"visibility": ""}, "$set": {"listed": True, "is_public": True}}
    )
    assert listed(c) is None


def test_a_private_invite_cannot_be_published(club):
    c, state, me, _ = club
    change(state, owner_id=me)
    path = "/api/communities/club"
    made = c.post(
        path + "/visibility", json={"visibility": "public", "revision": revision(c)}
    )
    assert made.status_code == 422
    assert made.json()["code"] == "private_link_on_public"
    assert row(state)["visibility"] == "private"

    linked = c.put(
        path + "/telegram-link", json={"url": PUBLIC, "revision": revision(c)}
    )
    assert linked.status_code == 200
    made = c.post(
        path + "/visibility",
        json={"visibility": "public", "revision": linked.json()["revision"]},
    )
    assert made.json()["visibility"] == "public"
    back = c.put(
        path + "/telegram-link",
        json={"url": PRIVATE, "revision": made.json()["revision"]},
    )
    assert back.status_code == 422
    assert back.json()["code"] == "private_link_on_public"
    assert row(state)["telegram_link"] == PUBLIC
    assert (row(state)["is_public"], row(state)["listed"]) == (False, False)


def test_stale_and_invalid_link_changes_are_refused_without_echo(club):
    c, state, me, _ = club
    change(state, owner_id=me)
    path = "/api/communities/club/telegram-link"
    seen = revision(c)
    bad = c.put(path, json={"url": "https://t.me/+bad secret", "revision": seen})
    assert (bad.status_code, bad.json()["code"]) == (422, "invalid_telegram_link")
    assert "secret" not in bad.text
    assert c.put(path, json={"url": None, "revision": seen}).status_code == 200
    late = c.put(path, json={"url": PUBLIC, "revision": seen})
    assert (late.status_code, late.json()["code"]) == (409, "stale_revision")
    assert row(state)["telegram_link"] is None


def test_the_audit_trail_never_holds_a_link(club):
    c, state, me, _ = club
    change(state, owner_id=me)
    c.put(
        "/api/communities/club/telegram-link",
        json={"url": "https://t.me/+ZyXwVuTsRqPoNmLk", "revision": revision(c)},
    )
    trail = list(state.db.admin_audit.find()) + list(state.db.security_events.find())
    assert any("community.telegram_link" in str(entry) for entry in trail)
    assert "t.me" not in str(trail)


@pytest.mark.parametrize("who", ["outsider", "member", "manager"])
def test_only_the_owner_or_an_administrator_changes_visibility(club, who):
    c, state, me, _ = club
    if who == "member":
        join(state, me)
    if who == "manager":
        change(state, manager_ids=[me])
    body = {"visibility": "public", "revision": "x"}
    answer = c.post("/api/communities/club/visibility", json=body)
    assert answer.status_code == (404 if who == "outsider" else 403)
    assert row(state)["visibility"] == "private"


def picture():
    data = BytesIO()
    Image.new("RGBA", (64, 64), (255, 0, 0, 0)).save(data, "PNG")
    return data.getvalue()


def test_transparent_images_are_placed_on_white():
    with Image.open(BytesIO(clean_photo(picture()))) as image:
        assert min(image.getpixel((32, 32))) > 250


def test_a_manager_sets_replaces_and_removes_the_logo(club):
    c, state, me, _ = club
    path = "/api/communities/club/logo"
    files = {"file": ("logo.png", picture(), "image/png")}
    assert c.put(path, files=files).status_code == 404
    join(state, me)
    assert c.put(path, files=files).status_code == 403
    change(state, manager_ids=[me])
    first = c.put(path, files=files).json()["logo_url"]
    assert first.startswith("/api/icons/communities/") and first.endswith(".jpg")
    key = state.s3.put_object.call_args.kwargs["Key"]
    assert key == "profiles/icons/communities/" + first.rsplit("/", 1)[1]
    assert listed(c)["logo_url"] == first
    assert c.get(first).content == b"jpeg"
    second = c.put(path, files=files).json()["logo_url"]
    assert state.s3.delete_object.call_args.kwargs["Key"] == key
    assert c.get(first).status_code == 404
    assert c.delete(path).json()["logo_url"] is None
    assert c.get(second).status_code == 404
    text = {"file": ("logo.png", b"text", "image/png")}
    assert c.put(path, files=text).status_code == 422


def test_a_private_logo_is_not_served_to_outsiders(club):
    c, state, me, _ = club
    change(state, logo="/api/icons/communities/a.jpg")
    assert c.get("/api/icons/communities/a.jpg").status_code == 404
    join(state, me)
    assert c.get("/api/icons/communities/a.jpg").status_code == 200
    c.cookies.clear()
    assert c.get("/api/icons/communities/a.jpg").status_code == 401
