from bson import ObjectId

from web21 import campuses_public
from web21.campuses_public import STATIC
from web21.main import app

from .test_api import client as client


def student(campus):
    return {"_id": ObjectId(), "is_verified": True, "campus": {"short_name": campus}}


def test_vendored_list_shape():
    assert len({row["slug"] for row in STATIC}) == len(STATIC)
    codes = [row["code"] for row in STATIC if row["code"] is not None]
    assert len(set(codes)) == len(codes) and {"TAS", "SKD"} <= set(codes)
    for row in STATIC:
        assert set(row["city"]) == {"en", "ru", "uz", "uz_new", "tg"}
        assert all(row["city"].values())
    names = " ".join(row["school21_name"] for row in STATIC)
    assert not any(word in names for word in ("Test", "Canary", "online", "Start"))
    assert "Старт" not in names


def test_small_groups_are_hidden_and_counts_are_cached(client):
    db = app.state.db
    app.state.campuses_cache = None
    app.state.settings.docs_origin = "https://docs.21id.uz"
    owner = db.user.find_one()["_id"]  # one verified TAS student
    db.user.insert_many([student("TAS") for _ in range(11)])
    db.user.insert_many([student("SAM") for _ in range(3)])
    db.user.insert_one({**student("TAS"), "is_verified": False})
    db.web_apps.insert_many(
        [
            {"owner": owner, "status": "approved", "mini": {"status": "approved"}},
            {"owner": owner, "status": "pending", "mini": {"status": "approved"}},
        ]
    )
    db.web_tribes.insert_one({"campus": "TAS", "name": "Alpha"})
    db.user.insert_one(student("21 Samarkand"))  # joins the three "SAM" rows
    db.web_campus_participants.insert_one({"_id": "samarkand", "count": 7})

    response = client.get(
        "/api/public/campuses", headers={"Origin": "https://stats.21app.uz"}
    )
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=600"
    assert response.headers["Access-Control-Allow-Origin"] == "https://stats.21app.uz"
    body = response.json()
    items = {row["code"]: row for row in body["items"] if row["code"]}
    assert items["TAS"]["slug"] == "tashkent"
    assert items["TAS"]["students"] == 12
    assert items["TAS"]["apps"] == 1
    assert items["TAS"]["tribes"] == 1
    assert items["SKD"]["students"] is None
    assert items["SKD"]["participants"] == 7
    assert items["TAS"]["participants"] is None
    # The total must not reveal the hidden Samarkand count by subtraction.
    assert body["totals"]["students"] == 12

    db.user.insert_one(student("TAS"))
    again = client.get("/api/public/campuses", headers={"Origin": "https://evil.test"})
    assert again.json() == body
    assert "Access-Control-Allow-Origin" not in again.headers


def test_daily_sync_counts_participants_of_listed_campuses(client, monkeypatch):
    db = app.state.db
    asked = []

    def fetch(state, path, params=None, **_):
        asked.append((path, params["offset"]))
        samarkand = STATIC[1]["school21_id"] in path
        size = (1000 if params["offset"] == 0 else 2) if samarkand else 0
        return {"participants": ["x"] * size}

    monkeypatch.setattr(campuses_public, "fetch", fetch)
    monkeypatch.setattr(campuses_public, "PACE", 0)
    campuses_public.refresh_participants(app.state)
    assert len(asked) == len(STATIC) + 1
    stored = db.web_campus_participants.find_one({"_id": "samarkand"})
    assert stored["count"] == 1002 and set(stored) == {"_id", "count", "at"}
    campuses_public.refresh_participants(app.state)  # not due again today
    assert len(asked) == len(STATIC) + 1
