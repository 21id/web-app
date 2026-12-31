import pytest

from web21.main import app

from .test_api import client as client
from .test_login import signed


@pytest.fixture
def signed_in(client, monkeypatch):
    monkeypatch.setattr(app.state, "synthetic_demo", True, raising=False)
    assert client.post("/api/login", json=signed(True)).is_success
    return client, app.state.db


def test_community_routes_require_sign_in(client):
    assert client.get("/api/communities/search").status_code == 401
    body = {"title": "Chess", "link": "https://t.me/chess_club"}
    assert client.post("/api/communities/suggestions", json=body).status_code == 401


def test_search_covers_title_category_and_description_of_listed_chats(signed_in):
    c, db = signed_in
    db.chat.insert_many(
        [
            {
                "community_id": "a",
                "title": "Chess",
                "description": "Weekly blitz",
                "category": "Games",
                "visibility": "public",
                "invite_link": "https://t.me/+secret",
            },
            {"community_id": "b", "title": "Chess private", "listed": True},
        ]
    )
    for query in ("q=che", "q=blitz", "q=games", "category=Games"):
        response = c.get("/api/communities/search?" + query)
        assert [row["id"] for row in response.json()["items"]] == ["a"], query
        assert "secret" not in response.text
    assert c.get("/api/communities/search?campus=TAS").json()["items"] == []
    assert c.get("/api/communities/search?after=broken").status_code == 422


def test_search_pages_do_not_repeat(signed_in):
    c, db = signed_in
    db.chat.insert_many(
        [
            {"community_id": str(n), "title": f"Club {n:02}", "visibility": "public"}
            for n in range(25)
        ]
    )
    first = c.get("/api/communities/search").json()
    second = c.get("/api/communities/search", params={"after": first["next"]}).json()
    titles = [row["title"] for row in first["items"] + second["items"]]
    assert titles == [f"Club {n:02}" for n in range(25)]
    assert second["next"] is None


def test_suggestions_are_validated_and_limited_per_day(signed_in):
    c, db = signed_in
    path = "/api/communities/suggestions"
    body = {"title": "Chess", "link": "https://t.me/chess_club", "note": "Join"}
    for link in ("http://t.me/chess", "javascript:alert(1)", "https://u@t.me/chess"):
        assert c.post(path, json={**body, "link": link}).status_code == 422
    for _ in range(5):
        assert c.post(path, json=body).status_code == 201
    response = c.post(path, json=body)
    assert response.status_code == 429
    assert response.json()["code"] == "suggestion_limit"
    assert db.community_suggestions.count_documents({"status": "pending"}) == 5
