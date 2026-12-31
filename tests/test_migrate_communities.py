"""The community migration: every row type, idempotence and rollback."""

import mongomock
import pytest

from web21.migrate_communities import (
    apply,
    apply_later,
    later_changes,
    plan,
    print_report,
    rollback,
)
from web21.sessions import now

INVITE = "https://t.me/+AbCdEfGhIjKlMnOp"
OLD = ("is_public", "listed", "public_url", "join_link")
# name: (old fields, visibility, link, report groups)
ROWS = {
    "public with url": (
        dict(is_public=True, public_url="https://t.me/club_one"),
        "public",
        "https://t.me/club_one",
        {"made_public"},
    ),
    "public with username join link": (
        dict(is_public=True, listed=True, join_link="https://t.me/club_two"),
        "public",
        "https://t.me/club_two",
        # The old portal listed the community, but no `join_link`.
        {"made_public", "link_newly_visible"},
    ),
    "public with invite": (
        dict(is_public=True, join_link="https://t.me/+PublicInviteCode123"),
        "public",
        None,
        {"made_public", "public_without_link"},
    ),
    "public without link": (
        dict(is_public=True),
        "public",
        None,
        {"made_public", "public_without_link"},
    ),
    "private with invite": (
        dict(is_public=False, join_link=INVITE),
        "private",
        INVITE,
        {"made_private"},
    ),
    "private with url": (
        dict(public_url="https://t.me/club_six", listed=False),
        "private",
        "https://t.me/club_six",
        {"made_private"},
    ),
    "listed": (
        dict(is_public=False, listed=True),
        "private",
        None,
        {"made_private", "listed_but_private"},
    ),
    "listed by default": (
        dict(public_url="https://t.me/club_eight"),
        "private",
        "https://t.me/club_eight",
        {"made_private", "listed_but_private"},
    ),
    "invalid link": (
        dict(is_public=False, join_link="t.me/broken secret"),
        "private",
        None,
        {"made_private", "invalid_link"},
    ),
    "bad url and good join link": (
        dict(is_public=True, public_url="ftp://x", join_link="https://t.me/club_ten"),
        "public",
        "https://t.me/club_ten",
        {"made_public", "invalid_link", "link_newly_visible"},
    ),
    "no flags": ({}, "private", None, {"made_private"}),
}


@pytest.fixture
def db():
    db = mongomock.MongoClient(tz_aware=True).test
    db.chat.insert_many(
        [
            {"chat_id": -n, "community_id": name, "title": name, **old}
            for n, (name, (old, *_)) in enumerate(ROWS.items(), 1)
        ]
    )
    return db


def groups(report, key):
    return {name for name, rows in report.items() if key in [r["id"] for r in rows]}


def snapshot(db):
    return list(db.chat.find().sort("chat_id", 1))


def test_every_row_type_is_converted_and_reported(db):
    before = snapshot(db)
    changes, report = plan(db)
    assert snapshot(db) == before  # planning writes nothing
    for key, (*_, expected) in ROWS.items():
        assert groups(report, key) == expected, key
    result = apply(db, changes)
    assert result["applied"] == len(ROWS)
    for key, (old, visibility, link, _) in ROWS.items():
        row = db.chat.find_one({"community_id": key})
        assert (row["visibility"], row["telegram_link"]) == (visibility, link), key
        assert {f: row[f] for f in OLD if f in row} == old, key
        assert row["visibility_migrated"]["from"] == {f: old.get(f) for f in OLD}
        assert row["visibility_migrated"]["run_id"] == result["run_id"]


def test_applying_twice_changes_nothing(db):
    apply(db, plan(db)[0])
    before = snapshot(db)
    changes, report = plan(db)
    assert changes == [] and not report["made_public"] and not report["made_private"]
    assert apply(db, changes)["applied"] == 0
    assert snapshot(db) == before


def test_duplicates_and_unidentified_rows_are_skipped(db):
    db.chat.insert_many(
        [
            {
                "chat_id": -100,
                "community_id": "twin-a",
                "title": "A",
                "is_public": True,
            },
            {"chat_id": -100, "community_id": "twin-b", "title": "B"},
            {"chat_id": -101, "title": "No id", "is_public": True},
            {
                "chat_id": -102,
                "community_id": "new",
                "title": "N",
                "visibility": "public",
            },
            {
                "chat_id": -103,
                "community_id": "half",
                "title": "H",
                "telegram_link": None,
            },
            {
                "chat_id": -104,
                "community_id": "same",
                "title": "no flags",
                "join_link": INVITE,
            },
        ]
    )
    changes, report = plan(db)
    assert {r["id"] for r in report["duplicate_chat_id"]} == {"twin-a", "twin-b"}
    assert {r["title"] for r in report["skipped"]} == {"No id", "H"}
    assert {r["id"] for r in report["same_title"]} == {"no flags", "same"}
    # Two communities with one invite are only reported.
    assert {r["id"] for r in report["same_link"]} == {
        "same",
        "private with invite",
    }
    apply(db, changes)
    assert db.chat.count_documents({"visibility_migrated": {"$exists": True}}) == (
        len(ROWS) + 1
    )


def test_a_row_edited_after_planning_is_left_for_the_next_run(db):
    changes, _ = plan(db)
    db.chat.update_one({"community_id": "no flags"}, {"$set": {"is_public": True}})
    result = apply(db, changes)
    assert [r["id"] for r in result["changed_meanwhile"]] == ["no flags"]
    assert "visibility" not in db.chat.find_one({"community_id": "no flags"})
    apply(db, plan(db)[0])
    assert db.chat.find_one({"community_id": "no flags"})["visibility"] == "public"


def test_rollback_keeps_edited_rows_and_other_runs(db):
    original = {row["community_id"]: row for row in snapshot(db)}
    run = apply(db, plan(db)[0])["run_id"]
    edits = {
        "listed": {"visibility": "public"},
        "private with invite": {"telegram_link": None},
        "no flags": {"logo": "/api/icons/communities/a.jpg"},
    }
    for key, values in edits.items():
        db.chat.update_one({"community_id": key}, {"$set": values})
    edited = {key: db.chat.find_one({"community_id": key}) for key in edits}
    before = snapshot(db)

    dry = rollback(db, run)
    assert snapshot(db) == before
    assert {r["id"] for r in dry["edited"]} == set(edits)
    done = rollback(db, run, write=True)
    assert len(done["restored"]) == len(ROWS) - len(edits)
    for row in snapshot(db):
        key = row["community_id"]
        assert row == (edited[key] if key in edits else original[key]), key

    second = apply(db, plan(db)[0])
    assert second["applied"] == len(ROWS) - len(edits)
    assert not any(rollback(db, "unknown", write=True)["restored"])


def in_old_portal(db, key, **values):
    db.chat.update_one({"community_id": key}, {"$set": values})


def now_of(db, key):
    return db.chat.find_one({"community_id": key})


def ids(rows):
    return {row["id"] for row in rows}


def test_a_community_hidden_in_the_old_portal_does_not_stay_public(db):
    apply(db, plan(db)[0])
    in_old_portal(db, "public with url", is_public=False)
    # Hidden although somebody has edited the row in the new portal since.
    in_old_portal(db, "public without link", is_public=False)
    in_old_portal(db, "public without link", telegram_link="https://t.me/new_link")
    before = snapshot(db)
    found = later_changes(db)
    assert ids(found["still_public"]) == {"public with url", "public without link"}
    assert snapshot(db) == before
    assert ids(apply_later(db)["still_public"]) == ids(found["still_public"])
    assert now_of(db, "public with url")["visibility"] == "private"
    edited = now_of(db, "public without link")
    assert (edited["visibility"], edited["telegram_link"]) == (
        "private",
        "https://t.me/new_link",
    )
    assert not any(later_changes(db).values())  # settled


def test_other_later_choices_apply_only_to_rows_nobody_edited(db):
    apply(db, plan(db)[0])
    in_old_portal(db, "no flags", is_public=True, public_url="https://t.me/now_open")
    in_old_portal(db, "private with url", public_url="https://t.me/other_name")
    in_old_portal(db, "listed", is_public=True)
    in_old_portal(db, "listed", logo="/api/icons/communities/a.jpg")
    in_old_portal(db, "listed by default", listed=False)  # not read any more
    found = later_changes(db)
    assert not found["still_public"]
    assert ids(found["to_apply"]) == {"no flags", "private with url"}
    assert ids(found["edited_in_new_portal"]) == {"listed"}
    apply_later(db)
    opened = now_of(db, "no flags")
    assert (opened["visibility"], opened["telegram_link"]) == (
        "public",
        "https://t.me/now_open",
    )
    assert now_of(db, "private with url")["telegram_link"] == "https://t.me/other_name"
    assert now_of(db, "listed")["visibility"] == "private"
    assert ids(later_changes(db)["edited_in_new_portal"]) == {"listed"}


def test_a_normal_run_warns_about_later_changes(db):
    apply(db, plan(db)[0])
    in_old_portal(db, "public with url", is_public=False)
    assert ids(plan(db)[1]["changed_after_migration"]) == {"public with url"}


def test_rollback_carries_later_private_choices_to_the_old_fields(db):
    in_old_portal(db, "public with url", listed=True)
    run = apply(db, plan(db)[0])["run_id"]
    db.chat.insert_one(
        {"chat_id": -90, "community_id": "never", "is_public": True, "listed": True}
    )
    for key in ("public with url", "never"):
        in_old_portal(db, key, visibility="private")
    before = snapshot(db)
    dry = rollback(db, run)
    assert ids(dry["kept_private"]) == {"public with url", "never"}
    assert snapshot(db) == before
    rollback(db, run, write=True)
    for key in ("public with url", "never"):
        row = now_of(db, key)
        # The old bot reads `is_public`, the old portal reads `listed`.
        assert (row["is_public"], row["listed"]) == (False, False), key
        assert row["visibility"] == "private"
    # Rows nobody touched go back exactly as they were.
    assert now_of(db, "listed")["listed"] is True
    assert not rollback(db, run)["kept_private"]


def test_the_printed_report_holds_no_links(db, capsys):
    print_report(plan(db)[1])
    text = capsys.readouterr().out
    assert "listed_but_private: 2" in text
    assert "t.me" not in text and "secret" not in text


def test_links_the_old_portal_did_not_list_are_shown_for_a_check(db, capsys):
    db.chat.insert_one(
        {
            "chat_id": -300,
            "community_id": "unlisted",
            "title": "Quiet club",
            "is_public": True,
            "listed": False,
            "public_url": "https://t.me/quiet_club",
        }
    )
    report = plan(db)[1]
    rows = {r["id"]: r for r in report["link_newly_visible"]}
    assert rows["unlisted"] == {
        "id": "unlisted",
        "title": "Quiet club",
        "link": "username",
    }
    assert "public with url" not in rows
    print_report(report)
    assert "quiet_club" not in capsys.readouterr().out


def chooses(db, key, before, after):
    """What the new portal records when an owner changes the visibility."""
    db.admin_audit.insert_one(
        {
            "action": "community.visibility",
            "target": key,
            "at": now(),
            "before_visibility": before,
            "after_visibility": after,
        }
    )


@pytest.mark.parametrize(
    "edit", [{"telegram_link": "https://t.me/new_one"}, {"logo": "/logo.jpg"}]
)
def test_rollback_does_not_hide_what_the_owner_never_made_private(db, edit):
    run = apply(db, plan(db)[0])["run_id"]
    in_old_portal(db, "listed", **edit)
    assert "listed" not in ids(rollback(db, run)["kept_private"])
    done = rollback(db, run, write=True)
    assert "listed" not in ids(done["kept_private"])
    assert "listed" in ids(done["edited"])
    assert now_of(db, "listed")["listed"] is True


@pytest.mark.parametrize("edit", [{}, {"logo": "/logo.jpg"}])
def test_rollback_hides_a_community_made_private_again(db, edit):
    """Private before and after, but the owner chose it in the new release."""
    run = apply(db, plan(db)[0])["run_id"]
    chooses(db, "listed", "private", "public")
    chooses(db, "listed", "public", "private")
    if edit:
        in_old_portal(db, "listed", **edit)
    assert ids(rollback(db, run, write=True)["kept_private"]) == {"listed"}
    assert now_of(db, "listed")["listed"] is False
