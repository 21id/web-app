"""What deletion and export must keep, remove and return."""

# Fixtures are imported from the main deletion tests.
# ruff: noqa: F811

import io
import json
import zipfile
from datetime import timedelta
from uuid import uuid4

import pytest
from bson import ObjectId
from PIL import Image

from web21 import account_deletion, data_export, photos
from web21.physical import copy_portrait
from web21.sessions import now

from .test_account_deletion import (  # noqa: F401
    NICK,
    add_student,
    ask,
    db,
    due,
    everything,
    host,
    redis,
    sign_in,
    state,
    student,
)


def delete(state, who):
    """Request, let the wait pass, answer for the bot and finish."""
    assert ask(who).status_code == 201
    past = now() - timedelta(seconds=1)
    jobs = state.db.account_deletions
    jobs.update_many({}, {"$set": {"scheduled_for": past, "bot": "done"}})
    due(state)
    assert jobs.find_one()["status"] == "done", jobs.find_one()
    return state.db.user.find_one({"nickname": NICK})


def test_join_links_never_widen_and_keep_their_uses(state, student):
    uid = student.id
    state.db.web_community_join_links.insert_one(
        {
            "_id": "l",
            "max_uses": 1,
            "used_by": [uid],
            "rules": {"student_ids": [uid], "nicknames": [NICK]},
        }
    )
    state.db.web_community_join_link_jobs.insert_one(
        {"_id": "j", "rules": {"student_ids": [uid], "nicknames": [NICK]}}
    )
    delete(state, student.browser)
    for row in (
        state.db.web_community_join_links.find_one(),
        state.db.web_community_join_link_jobs.find_one(),
    ):
        [who], [name] = row["rules"]["student_ids"], row["rules"]["nicknames"]
        assert who != uid and name != NICK
    link = state.db.web_community_join_links.find_one()
    assert len(link["used_by"]) == 1 and link["used_by"][0] != uid


def test_free_text_and_nested_names_are_erased(state, student):
    uid, key = student.id, str(student.id)
    db = state.db
    db.web_card_orders.insert_one(
        {"_id": "o", "owner": uid, "status": "delivered", "photo_reason": "NOTE-1"}
    )
    card = ObjectId()
    db.physical_cards.insert_one(
        {"_id": card, "subject": uid, "review_reason": "NOTE-2", "details": {}}
    )
    db.admin_audit.insert_many(
        [
            {"actor": ObjectId(), "target": "o", "reason": "NOTE-3"},
            {"actor": ObjectId(), "target": str(card), "reason": "NOTE-4"},
            {
                "actor": ObjectId(),
                "target": "c",
                "manager": uid,
                "after_manager_ids": [key],
                "after_nicknames": [NICK],
            },
        ]
    )
    db.security_events.insert_one(
        {"actor_id": ObjectId(), "meta": {"target": key, "manager": uid}}
    )
    delete(state, student.browser)
    text = everything(state)
    for mark in ("NOTE-1", "NOTE-2", "NOTE-3", "NOTE-4", key):
        assert mark not in text, mark
    named = [line for line in text.splitlines() if NICK in line]
    assert all(line.startswith("user:") for line in named), named


def test_new_record_cannot_be_matched_to_the_retained_history(state, student):
    state.db.web_card_orders.insert_one(
        {"_id": "o", "owner": student.id, "status": "delivered"}
    )
    state.db.user.update_one({"_id": student.id}, {"$set": {"school_synced_at": now()}})
    record = delete(state, student.browser)
    tombstone = state.db.web_card_orders.find_one()["owner"]
    new, old = record["_id"].binary, tombstone.binary
    # Neither the random part nor the time of creation is shared.
    assert new[4:9] != old[4:9] and new[:4] != old[:4]
    assert "school_synced_at" not in record


def test_export_hides_other_peoples_addresses_and_content(state, student):
    uid = student.id
    admin = ObjectId()
    state.db.security_events.insert_many(
        [
            {
                "at": now(),
                "subject_id": uid,
                "actor_id": admin,
                "ip": "192.0.2.1",
                "user_agent": "ADMIN-BROWSER",
                "action": "admin.student.view",
            },
            {
                "at": now(),
                "subject_id": uid,
                "actor_id": None,
                "ip": "192.0.2.2",
                "user_agent": "STRANGER",
                "action": "auth.signin",
            },
            {
                "at": now(),
                "subject_id": uid,
                "actor_id": uid,
                "ip": "192.0.2.3",
                "action": "auth.signin",
            },
        ]
    )
    state.db.auth_attempt.insert_one(
        {"user_id": str(uid), "status": "pending", "context": {"ip": "192.0.2.4"}}
    )
    state.db.web_widget_data.insert_one(
        {"user_id": uid, "app_id": "a", "data": "PEER-LIST"}
    )
    state.db.web_dashboards.insert_one({"_id": uid, "items": ["MY-LAYOUT"]})
    url = student.browser.post("/api/me/export").json()["url"]
    key = url.split("files.invalid/")[1].split("?")[0]
    text = zipfile.ZipFile(io.BytesIO(state.s3.objects[key])).read("data.json").decode()
    assert "192.0.2.3" in text and "MY-LAYOUT" in text
    for other in (
        "192.0.2.1",
        "192.0.2.2",
        "192.0.2.4",
        "ADMIN",
        "STRANGER",
        "PEER-LIST",
    ):
        assert other not in text, other
    assert json.loads(text)["security_history"]


def test_an_export_that_finishes_after_deletion_is_removed(state, student, monkeypatch):
    real = data_export.build

    def build(*args):
        content = real(*args)
        state.db.data_exports.delete_many({})
        return content

    monkeypatch.setattr(data_export, "build", build)
    answer = student.browser.post("/api/me/export")
    assert answer.status_code == 503
    assert not [k for k in state.s3.objects if k.startswith("exports/")]


def jpeg():
    out = io.BytesIO()
    Image.new("RGB", (600, 800), "white").save(out, "JPEG")
    return out.getvalue()


def keys_from_the_upload_code(state, student):
    """One object of every kind, written by the code that writes it."""
    db, uid, app = state.db, student.id, str(uuid4())
    before = set(state.s3.objects)

    def new():
        fresh = set(state.s3.objects) - before
        before.update(fresh)
        [key] = fresh
        return key

    picture = {"file": ("p.jpg", jpeg(), "image/jpeg")}
    db.web_apps.insert_one({"_id": app, "owner": uid, "status": "pending"})
    assert student.browser.post(f"/api/apps/{app}/icon", files=picture).is_success
    made = {"icon": new()}
    db.chat.insert_one({"chat_id": -9, "community_id": "c", "owner_id": uid})
    answer = student.browser.put("/api/communities/c/logo", files=picture)
    assert answer.is_success, answer.text
    made["logo"] = new()
    photos.upload(state, uid, jpeg())
    made["photo"] = new()
    photos.save_card_photo(state, uid, jpeg())
    made["draft"] = new()
    made["old print"] = copy_portrait(state, made["draft"])
    new()
    made["print"] = copy_portrait(state, made["draft"])
    new()
    db.physical_cards.insert_one({"subject": uid, "details": {"photo": made["print"]}})
    url = student.browser.post("/api/me/export").json()["url"]
    made["export"] = url.split("files.invalid/")[1].split("?")[0]
    before.add(made["export"])
    return made


def test_orphan_cleanup_removes_only_unreferenced_old_print_portraits(state, student):
    made = keys_from_the_upload_code(state, student)
    everything_before = set(state.s3.objects)
    orphans = [made["old print"]]
    # An upload may still be in progress: nothing younger than a week.
    state.s3.age = timedelta(days=6)
    assert account_deletion.orphan_photos(state) == ([], [])
    state.s3.age = timedelta(days=8)
    assert account_deletion.orphan_photos(state) == (orphans, [])
    assert set(state.s3.objects) == everything_before
    # Half of the print portraits look orphaned: the exact number is required.
    for confirm in (None, 2):
        with pytest.raises(account_deletion.TooMany):
            account_deletion.orphan_photos(state, apply=True, confirm=confirm)
    assert set(state.s3.objects) == everything_before
    found, deleted = account_deletion.orphan_photos(state, apply=True, confirm=1)
    assert deleted == orphans
    assert set(state.s3.objects) == everything_before - set(orphans)


@pytest.mark.parametrize(
    "collection,row",
    [
        ("web_card_orders", lambda key: {"details": {"photo": key}}),
        ("web_delivery_outbox", lambda key: {"image": f"https://s3.invalid/b/{key}"}),
        ("a_collection_added_later", lambda key: {"rows": [{"logo": f"/api/{key}"}]}),
    ],
)
def test_any_record_that_names_a_portrait_keeps_it(state, student, collection, row):
    key = "profiles/print/kept.jpg"
    state.s3.put_object(Bucket="test", Key=key, Body=b"")
    state.db[collection].insert_one(row(key))
    state.s3.age = timedelta(days=8)
    assert account_deletion.orphan_photos(state) == ([], [])


def test_names_that_look_like_words_do_not_widen_the_erasure(state, student):
    """A nickname can equal a counter part or a rule value."""
    state.db.user.update_one({"_id": student.id}, {"$set": {"nickname": "core"}})
    state.db.delegated_quotas.insert_many(
        [{"_id": "core:2026-01-01"}, {"_id": "x:2026-01-01:r:core"}]
    )
    state.db.web_community_join_links.insert_one(
        {"_id": "l", "label": "core", "rules": {"education": ["core"]}}
    )
    assert ask(student.browser).status_code == 422
    answer = student.browser.post("/api/me/deletion", json={"confirm": "core"})
    assert answer.status_code == 201
    state.db.account_deletions.update_many(
        {}, {"$set": {"scheduled_for": now() - timedelta(seconds=1), "bot": "done"}}
    )
    due(state)
    link = state.db.web_community_join_links.find_one()
    assert link["rules"]["education"] == ["core"] and link["label"] == "core"
    assert [r["_id"] for r in state.db.delegated_quotas.find()] == ["core:2026-01-01"]


def test_expired_carried_pauses_go_and_later_choices_stay(state, student):
    past = now() - timedelta(days=1)
    gone, back = ObjectId(), ObjectId()
    for uid, extra in ((gone, {}), (back, {"verified_at": past})):
        state.db.user.insert_one(
            {
                "_id": uid,
                "nickname": str(uid)[-6:],
                "is_verified": False,
                "refusals_until": past,
                "app_messages": False,
                **extra,
            }
        )
        state.db.web_profiles.insert_one(
            {"_id": uid, "face_room_choice": "off", "photo": "profiles/a.jpg"}
        )
        state.db.notification_pauses.insert_one(
            {"_id": uid, "carried": True, "until": past}
        )
    account_deletion.run_due(state)
    assert not state.db.notification_pauses.count_documents({})
    # Only the carried choice goes; a student who came back keeps their own.
    assert state.db.web_profiles.find_one({"_id": gone}) == {
        "_id": gone,
        "photo": "profiles/a.jpg",
    }
    assert state.db.web_profiles.find_one({"_id": back})["face_room_choice"] == "off"
    assert state.db.user.find_one({"_id": back})["app_messages"] is False


def test_a_replaced_portrait_is_deleted(state, student):
    from web21.photos import drop_portrait

    state.s3.objects.update({"profiles/print/a.jpg": b"", "profiles/print/b.jpg": b""})
    state.db.web_card_orders.insert_one({"details": {"photo": "profiles/print/b.jpg"}})
    drop_portrait(state, "profiles/print/a.jpg")
    drop_portrait(state, "profiles/print/b.jpg")
    assert list(state.s3.objects) == ["profiles/print/b.jpg"]


def test_pauses_and_limits_follow_the_student(state, student):
    uid = student.id
    state.db.notification_pauses.insert_one(
        {"_id": uid, "sender_id": uid, "resolved_by": None, "until": None}
    )
    state.db.user.update_one(
        {"_id": uid},
        {"$set": {"notification_send_paused_until": now() + timedelta(days=3)}},
    )
    state.db.web_card_orders.insert_many(
        [{"owner": uid, "status": "delivered", "created_at": now()} for _ in range(5)]
    )
    state.db.delegated_quotas.insert_one({"_id": f"app:d:s:{uid}", "count": 7})
    state.redis.set(f"rl:otp-nick:{NICK}", "1")
    record = delete(state, student.browser)
    new = record["_id"]
    pause = state.db.notification_pauses.find_one({"_id": new})
    assert pause and pause["until"] and pause["carried"]
    assert record["notification_send_paused_until"]
    assert record["carried_orders"]["count"] == 5
    assert state.db.delegated_quotas.find_one({"_id": f"app:d:s:{new}"})["count"] == 7
    assert state.redis.get(f"rl:otp-nick:{NICK}")


def test_refusals_are_kept_for_a_stated_time_only(state, student):
    state.db.user.update_one({"_id": student.id}, {"$set": {"app_messages": False}})
    record = delete(state, student.browser)
    until = record["refusals_until"]
    # A month, not the moment of deletion.
    assert (until.day, until.hour, until.second) == (1, 0, 0)
    assert until - now() <= timedelta(days=account_deletion.KEEP_REFUSALS.days + 32)
    state.db.user.update_one(
        {"_id": record["_id"]}, {"$set": {"refusals_until": now() - timedelta(days=1)}}
    )
    account_deletion.run_due(state)
    kept = state.db.user.find_one({"_id": record["_id"]})
    assert "app_messages" not in kept and "refusals_until" not in kept


def test_a_recently_cancelled_order_blocks_until_its_window_ends(state, student):
    state.db.web_card_orders.insert_one(
        {
            "owner": student.id,
            "status": "cancelled",
            "payment_id": "p",
            "cancelled_at": now() - timedelta(days=1),
        }
    )
    [found] = ask(student.browser).json()["blockers"]
    assert found["code"] == "card_order_late_payment" and found["until"]
    state.db.web_card_orders.update_one(
        {}, {"$set": {"cancelled_at": now() - timedelta(days=8)}}
    )
    assert ask(student.browser).status_code == 201


def test_open_reports_about_a_suspended_app_stay_without_people(state, student):
    state.db.web_apps.insert_one(
        {"_id": "s", "owner": student.id, "status": "suspended"}
    )
    state.db.mini_reports.insert_one(
        {"app_id": "s", "user_id": ObjectId(), "reason": "REPORT-TEXT", "open": True}
    )
    delete(state, student.browser)
    row = state.db.mini_reports.find_one()
    assert row["app_id"] == "s" and row["open"]
    assert "REPORT-TEXT" not in row.get("reason", "")


def test_the_ledger_keeps_pending_requests_and_retired_apps(state, student):
    state.db.web_apps.insert_one(
        {"_id": "gone", "owner": student.id, "status": "rejected"}
    )
    assert ask(student.browser).status_code == 201
    pending = account_deletion.ledger(state.db)
    state.db.account_deletions.delete_many({})
    state.db.user.update_one(
        {"_id": student.id}, {"$unset": {"deletion_locked_at": ""}}
    )
    assert account_deletion.replay(state.db, pending) == 1
    assert state.db.account_deletions.find_one()["status"] == "scheduled"
    assert state.db.user.find_one({"_id": student.id})["deletion_locked_at"]


def test_a_restore_job_cannot_be_cancelled_and_spares_a_handed_over_app(
    state, student, caplog
):
    uid = student.id
    state.db.web_apps.insert_one({"_id": "gone", "owner": uid, "status": "rejected"})
    delete(state, student.browser)
    rows = account_deletion.ledger(state.db)
    assert rows["erased_apps"] == ["gone"]
    # The backup: the account is back, with an app it has since handed over.
    state.db.user.delete_many({})
    state.db.user.insert_one(
        {"_id": uid, "nickname": NICK, "is_verified": True, "telegram_id": 700700700}
    )
    state.db.web_apps.insert_one(
        {"_id": "moved", "owner": uid, "status": "approved", "name": "Moved"}
    )
    state.db.account_deletions.delete_many({})
    assert account_deletion.replay(state.db, rows) == 1
    who = sign_in(700700700)
    answer = who.delete("/api/me/deletion")
    assert answer.json()["code"] == "deletion_in_progress"
    due(state)
    assert state.db.account_deletions.find_one()["status"] == "done"
    moved = state.db.web_apps.find_one({"_id": "moved"})
    assert moved and moved.get("owner") != uid
    assert "moved" in caplog.text


def test_a_blocked_replay_alerts_at_once(state, student, caplog):
    state.db.account_deletions.insert_one(
        {
            "_id": "p",
            "status": "done",
            "completed_at": now(),
            "subject_hash": account_deletion.subject_hash(student.id),
        }
    )
    rows = account_deletion.ledger(state.db)
    state.db.chat.insert_one({"community_id": "c", "owner_id": student.id})
    account_deletion.replay(state.db, rows)
    due(state)
    job = state.db.account_deletions.find_one({"status": "running"})
    assert job["error_code"] == "restore_blocked"
    assert "restore" in caplog.text


def test_delete_now_needs_an_emailed_code(state, student, monkeypatch):
    monkeypatch.setattr(state, "synthetic_demo", True)
    refused = ask(student.browser, immediately=True)
    assert refused.json()["code"] == "delete_code_required"
    sent = student.browser.post("/api/me/deletion/code").json()
    wrong = "000000" if sent["demo_code"] != "000000" else "111111"
    answer = ask(student.browser, immediately=True, code_id=sent["id"], code=wrong)
    assert answer.json()["code"] == "email_code_invalid"
    answer = ask(
        student.browser, immediately=True, code_id=sent["id"], code=sent["demo_code"]
    )
    assert answer.status_code == 201


def test_handover_ends_the_old_owners_credentials(state, student, host, monkeypatch):
    manager = add_student(state.db, "peer", 111)
    sent = []
    state.settings.smtp_host = "mail.invalid"
    monkeypatch.setattr("web21.onboarding.deliver", lambda _, *m: sent.append(m))
    state.db.web_apps.insert_one(
        {
            "_id": "live",
            "owner": student.id,
            "manager_ids": [manager],
            "name": "Live",
            "status": "approved",
            "client_id": "live-client",
            "client_type": "confidential",
            "handover": manager,
        }
    )
    state.db.app_api_keys.insert_one({"app_id": "live", "hash": str(uuid4())})
    peer = sign_in(111)
    assert peer.post("/api/me/app-handovers/live/accept").status_code == 204
    assert not state.db.app_api_keys.count_documents({"revoked_at": None})
    assert state.db.web_apps.find_one()["secret_rotation_required"] is True
    assert ("PATCH", "https://hydra/admin/clients/live-client") in state.hydra_calls
    assert [m[0] for m in sent] == ["peer"]


def test_undo_since_takes_back_only_what_is_newer_and_open(state, student):
    uid = student.id
    before = now() - timedelta(seconds=5)
    manager = add_student(state.db, "peer", 111)
    state.db.web_apps.insert_many(
        [
            {"_id": "new", "owner": uid, "handover": manager, "handover_at": now()},
            {
                "_id": "old",
                "owner": uid,
                "handover": manager,
                "handover_at": before - timedelta(days=1),
            },
        ]
    )
    assert ask(student.browser).status_code == 201
    later = now() + timedelta(seconds=5)
    assert account_deletion.undo_since(state, uid, later) == []
    assert account_deletion.undo_since(state, uid, before) == ["deletion", "handover"]
    assert account_deletion.undo_since(state, uid, before) == []
    assert not state.db.account_deletions.count_documents({})
    assert "deletion_locked_at" not in state.db.user.find_one({"_id": uid})
    assert "handover" not in state.db.web_apps.find_one({"_id": "new"})
    assert state.db.web_apps.find_one({"_id": "old"})["handover"] == manager
    # What can no longer be taken back is only reported.
    state.db.web_apps.update_one(
        {"_id": "new"},
        {
            "$set": {
                "owner": manager,
                "handover_from": uid,
                "handover_offered_at": now(),
            }
        },
    )
    state.db.account_deletions.insert_one(
        {
            "_id": "d",
            "status": "done",
            "requested_at": now(),
            "subject_hash": account_deletion.subject_hash(uid),
        }
    )
    assert account_deletion.undo_since(state, uid, before) == [
        "deletion_started",
        "handover_accepted",
    ]


def test_undo_since_can_take_back_one_sessions_requests_only(state, student):
    uid = student.id
    before = now() - timedelta(seconds=5)
    manager = add_student(state.db, "peer", 111)
    state.db.web_apps.insert_many(
        [
            {
                "_id": "a",
                "owner": uid,
                "handover": manager,
                "handover_at": now(),
                "handover_session": "later",
            },
            {
                "_id": "b",
                "owner": uid,
                "handover": manager,
                "handover_at": now(),
                "handover_session": "mine",
            },
        ]
    )
    assert ask(student.browser).status_code == 201
    [device] = state.db.web_devices.find({f"members.{uid}": {"$exists": True}})
    job = state.db.account_deletions.find_one()
    assert job["session"] == device["_id"]
    assert account_deletion.undo_since(state, uid, before, "later") == ["handover"]
    assert state.db.account_deletions.count_documents({})
    assert state.db.web_apps.find_one({"_id": "b"})["handover"] == manager
    done = account_deletion.undo_since(state, uid, before, device["_id"])
    assert done == ["deletion"]
