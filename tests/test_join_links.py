from bson import ObjectId

from .test_management import client as client
from .test_management import portal as portal

BASE = "/api/admin/communities/synthetic-join/join-links"


def seed(state, owner):
    state.db.chat.insert_one(dict(community_id="synthetic-join", owner_id=owner))
    row = dict(
        community_id="synthetic-join",
        label="Synthetic link",
        invite_link="https://t.me/+synthetic-private",
        enabled=True,
        rules=dict(campuses=["SAM"], tribes=[], waves=[], student_ids=[]),
    )
    state.db.web_community_join_links.insert_one(row)
    return row


def test_owner_private_links_pending_jobs_and_rule_isolation(portal):
    c, state, me, other = portal
    first = seed(state, me)
    second = dict(first, _id=ObjectId(), invite_link="https://t.me/+synthetic-second")
    state.db.web_community_join_links.insert_one(second)
    rules = dict(
        campuses=["KZN"],
        tribes=["Synthetic"],
        waves=["Wave"],
        student_ids=[str(other)],
        nicknames=["jdoe"],
        education=["core"],
    )
    response = c.post(BASE, json=dict(label="Requested", rules=rules))
    assert response.status_code == 202
    job = state.db.web_community_join_link_jobs.find_one()
    assert job["actor_id"] == me
    assert job["community_id"] == "synthetic-join"
    assert job["status"] == "pending"
    assert job["rules"]["student_ids"] == [other]
    assert "invite_link" not in job
    listing = c.get(BASE).json()
    assert listing["jobs"][0]["id"] == str(job["_id"])
    assert listing["jobs"][0]["status"] == "pending"
    assert first["invite_link"] not in c.get(BASE).text
    assert listing["links"][0]["url"] is None
    state.db.web_community_join_links.update_one(
        {"_id": first["_id"]}, {"$set": {"code": "abcdefgh1234"}}
    )
    assert c.get(BASE).json()["links"][0]["url"] == (
        "https://community.21id.uz/abcdefgh1234"
    )
    path = BASE + "/" + str(first["_id"])
    updated = c.patch(path, json={"rules": rules})
    assert updated.status_code == 200
    assert updated.json()["rules"] == rules
    assert state.db.web_community_join_links.find_one({"_id": first["_id"]})["rules"][
        "student_ids"
    ] == [other]
    assert state.db.web_community_join_links.find_one({"_id": second["_id"]})["rules"][
        "campuses"
    ] == ["SAM"]
    assert c.patch(path, json={"enabled": False}).json()["enabled"] is False
    assert c.patch(path, json={"enabled": True}).status_code == 422
    assert c.get(BASE).json()["links"][0]["enabled"] is False
    state.db.web_community_join_link_jobs.update_one(
        {}, {"$set": {"status": "failed", "error": "private-worker-detail"}}
    )
    listing = c.get(BASE)
    assert listing.json()["jobs"][0]["status"] == "failed"
    assert "private-worker-detail" not in listing.text


def test_join_link_label_length_limit(portal):
    c, state, me, _ = portal
    seed(state, me)
    label = "x" * 32
    response = c.post(BASE, json={"label": label, "rules": {}})
    assert response.status_code == 202
    assert response.json()["label"] == label
    assert c.post(BASE, json={"label": label + "x", "rules": {}}).status_code == 422
    jobs = list(state.db.web_community_join_link_jobs.find({}))
    assert len(jobs) == 1
    assert jobs[0]["label"] == label


def test_managers_global_admins_and_former_owners_denied(portal):
    c, state, me, other = portal
    row = seed(state, other)
    state.db.chat.update_one(
        {}, {"$set": {"manager_ids": [me], "telegram_manager_ids": [me]}}
    )
    path = BASE + "/" + str(row["_id"])
    for admins in ("", str(me)):
        state.settings.global_admin_ids = admins
        assert c.get(BASE).status_code == 403
        assert c.post(BASE, json={"label": "Denied", "rules": {}}).status_code == 403
        assert c.patch(path, json={"enabled": False}).status_code == 403
    assert state.db.web_community_join_link_jobs.count_documents({}) == 0
    assert state.db.web_community_join_links.find_one()["enabled"] is True
    state.db.chat.update_one({}, {"$set": {"owner_id": me}})
    assert c.get(BASE).status_code == 200
    state.db.chat.update_one({}, {"$set": {"owner_id": other}})
    assert c.get(BASE).status_code == 403


def test_rule_validation_and_cross_community_patch(portal):
    c, state, me, other = portal
    row = seed(state, me)
    path = BASE + "/" + str(row["_id"])
    for rules in (
        {"student_ids": ["invalid"]},
        {"campuses": [1]},
        {"tribes": [""]},
        {"unknown": []},
    ):
        assert (
            c.post(BASE, json={"label": "Invalid", "rules": rules}).status_code == 422
        )
        assert c.patch(path, json={"rules": rules}).status_code == 422
    assert c.post(BASE, json={"label": " ", "rules": {}}).status_code == 422
    assert c.patch(path, json={"rules": None}).status_code == 422
    assert c.patch(path, json={"enabled": None}).status_code == 422
    assert c.patch(path, json={"invite_link": "https://t.me/+other"}).status_code == 422
    foreign = state.db.web_community_join_links.insert_one(
        dict(
            community_id="synthetic-other",
            invite_link="https://t.me/+foreign",
            enabled=True,
        )
    ).inserted_id
    assert (
        c.patch(BASE + "/" + str(foreign), json={"enabled": False}).status_code == 404
    )
    assert c.patch(BASE + "/invalid", json={"enabled": False}).status_code == 404
    assert (
        state.db.web_community_join_links.find_one({"_id": foreign})["enabled"] is True
    )
    assert state.db.web_community_join_link_jobs.count_documents({}) == 0


def test_link_limits_filters_and_captcha_settings_are_owner_only(portal):
    c, state, me, other = portal
    seed(state, me)
    body = dict(
        label="Limited",
        expires_in_days=2,
        max_uses=5,
        rules=dict(nicknames=["@Jdoe"], education=["core"]),
    )
    assert c.post(BASE, json=body).status_code == 202
    job = state.db.web_community_join_link_jobs.find_one()
    assert job["rules"]["nicknames"] == ["jdoe"]
    assert job["rules"]["education"] == ["core"]
    assert job["max_uses"] == 5
    assert job["expires_at"] > job["created_at"]
    assert c.post(BASE, json=dict(body, max_uses=0)).status_code == 422
    state.db.chat.update_one({}, {"$set": {"owner_id": other}})
    assert c.post(BASE, json=body).status_code == 403
    assert c.get(BASE).status_code == 403


def test_private_link_page_never_carries_the_telegram_invite(portal):
    c, state, me, _ = portal
    row = seed(state, me)
    state.db.web_community_join_links.update_one(
        {"_id": row["_id"]}, {"$set": {"code": "abcdefgh1234"}}
    )
    page = c.get(
        "/api/public/community-link/abcdefgh1234", headers={"Accept-Language": "ru"}
    )
    assert page.status_code == 200
    assert f"https://t.me/{state.settings.bot_username}?start=j_abcdefgh1234" in (
        page.text
    )
    assert "synthetic-private" not in page.text
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert c.get("/api/public/community-link/<script>").status_code in (404, 422)


def test_delete_only_telegram_admin_cannot_change_captcha_or_warnings(portal):
    c, state, me, other = portal
    seed(state, other)
    state.db.chat.update_one({}, {"$set": {"telegram_manager_ids": [me]}})
    path = "/api/admin/communities/synthetic-join/settings"
    harmless = dict(title="x", moderation={"anti_spam": True})
    assert c.post(path, json=harmless).status_code == 200
    for change in ({"warn_limit": 1}, {"warn_action": "ban"}, {"captcha": True}):
        body = dict(title="x", moderation=change)
        assert c.post(path, json=body).status_code == 403
    state.db.chat.update_one({}, {"$set": {"telegram_restrict_ids": [me]}})
    body = dict(title="x", moderation={"warn_limit": 1})
    assert c.post(path, json=body).status_code == 200
