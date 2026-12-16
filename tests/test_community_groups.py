from .test_management import client as client
from .test_management import portal as portal

BASE = "/api/admin/community-groups"


def seed(state, me, other):
    state.db.chat.insert_many(
        [
            dict(community_id="synthetic-owned", owner_id=me, title="Owned"),
            dict(community_id="synthetic-private", owner_id=other, title="Private"),
        ]
    )


def test_group_admin_boundary_and_assigned_access(portal):
    c, state, me, other = portal
    seed(state, me, other)
    payload = dict(name="Projects", kind="project", community_ids=["synthetic-private"])
    assert c.get(BASE).status_code == 403
    assert c.post(BASE, json=payload).status_code == 403
    state.settings.global_admin_ids = str(me)
    created = c.post(BASE, json=payload)
    assert created.status_code == 201
    group = created.json()
    assert group == dict(id=group["id"], **payload)
    assert c.get(BASE).json() == [group]
    assert [
        r["id"] for r in c.get("/api/admin/communities?scope=assigned").json()["rows"]
    ] == ["synthetic-owned"]
    assert (
        c.get("/api/admin/communities/synthetic-private?scope=assigned").status_code
        == 403
    )
    state.settings.global_admin_ids = ""
    assert c.get(BASE).status_code == 403
    assert c.patch(BASE + "/" + group["id"], json={"name": "Denied"}).status_code == 403
    assert c.delete(BASE + "/" + group["id"]).status_code == 403
    assert c.get("/api/admin/communities/synthetic-private").status_code == 403
    assert state.db.web_community_groups.find_one()["name"] == "Projects"


def test_group_order_partial_edit_delete_and_validation(portal):
    c, state, me, other = portal
    seed(state, me, other)
    state.settings.global_admin_ids = str(me)
    payload = dict(
        name="Synthetic",
        kind="campus",
        community_ids=["synthetic-private", "synthetic-owned"],
    )
    response = c.post(BASE, json=payload)
    assert response.status_code == 201
    key = response.json()["id"]
    path = BASE + "/" + key
    updated = c.patch(path, json={"name": "Renamed"})
    assert updated.status_code == 200
    assert updated.json() == dict(id=key, **{**payload, "name": "Renamed"})
    assert c.patch(
        path, json={"community_ids": ["synthetic-owned", "synthetic-private"]}
    ).json()["community_ids"] == ["synthetic-owned", "synthetic-private"]
    for invalid in (
        {"community_ids": ["missing"]},
        {"community_ids": ["synthetic-owned", "synthetic-owned"]},
        {"community_ids": [""]},
        {"community_ids": None},
        {"name": " "},
        {"name": None},
        {"kind": "unknown"},
        {"kind": None},
        {"owner_id": str(other)},
    ):
        assert c.patch(path, json=invalid).status_code == 422
        assert c.post(BASE, json={**payload, **invalid}).status_code == 422
    assert (
        c.patch(path, json={"community_ids": [], "kind": "other"}).json()[
            "community_ids"
        ]
        == []
    )
    assert c.delete(path).status_code == 204
    assert c.get(BASE).json() == []
    assert c.patch(path, json={"name": "Missing"}).status_code == 404
    assert c.delete(path).status_code == 404
    assert state.db.chat.count_documents({}) == 2
    assert state.db.admin_audit.find_one(
        {"actor": me, "action": "community_group.delete", "target": key}
    )


def test_publication_is_explicit_and_global_admin_only(portal):
    c, state, me, other = portal
    seed(state, me, other)
    path = "/api/admin/communities/synthetic-owned"
    payload = dict(title="Owned", listed=True, category="Projects")
    assert c.post(path + "/settings", json=payload).is_success
    row = state.db.chat.find_one({"community_id": "synthetic-owned"})
    assert not row.get("listed", False)
    assert "category" not in row
    state.settings.global_admin_ids = str(me)
    assert c.post(path + "/settings", json=payload).is_success
    row = state.db.chat.find_one({"community_id": "synthetic-owned"})
    assert row["listed"] is True and row["category"] == "Projects"
    state.settings.global_admin_ids = ""
    assert c.post(path + "/settings", json={"title": "Still owned"}).is_success
    row = state.db.chat.find_one({"community_id": "synthetic-owned"})
    assert row["listed"] is True and row["category"] == "Projects"
    assert c.get("/api/admin/communities/synthetic-private").status_code == 403


def test_public_permalink_is_global_only_optional_and_validated(portal):
    c, state, me, other = portal
    seed(state, me, other)
    path = "/api/admin/communities/synthetic-owned"
    query = {"community_id": "synthetic-owned"}
    public_url = "https://t.me/synthetic_public"
    payload = {"title": "Owned", "public_url": public_url}
    assert c.post(path + "/settings", json=payload).is_success
    assert "public_url" not in state.db.chat.find_one(query)
    state.settings.global_admin_ids = str(me)
    assert c.post(path + "/settings", json=payload).is_success
    assert c.get(path).json()["settings"]["public_url"] == public_url
    assert c.post(path + "/settings", json={"title": "Old editor"}).is_success
    assert state.db.chat.find_one(query)["public_url"] == public_url
    for value in (
        "",
        "https://t.me/+secret",
        "https://t.me/joinchat",
        "https://t.me/joinchat/secret",
        "https://t.me/public_name?start=secret",
        "https://t.me/public_name#secret",
        "https://t.me/public_name/42",
        "http://t.me/public_name",
        "https://evil.test/public_name",
        "https://t.me/ab",
        "tg://resolve?domain=public_name",
    ):
        assert (
            c.post(
                path + "/settings", json={**payload, "public_url": value}
            ).status_code
            == 422
        )
        assert state.db.chat.find_one(query)["public_url"] == public_url
    state.settings.global_admin_ids = ""
    assert c.post(path + "/settings", json={**payload, "public_url": None}).is_success
    assert state.db.chat.find_one(query)["public_url"] == public_url
    state.settings.global_admin_ids = str(me)
    assert c.post(path + "/settings", json={**payload, "public_url": None}).is_success
    assert state.db.chat.find_one(query)["public_url"] is None
