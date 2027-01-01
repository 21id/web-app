"""Visit statistics: what counts, who may read it, what managers do not see. Synthetic only."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from bson import ObjectId
from pymongo import MongoClient
from pymongo.errors import OperationFailure

from web21 import account_deletion, app_visits
from web21.main import app

from .proofs import set_proof
from .test_api import client as client
from .test_mini_apps import RUNTIME
from .test_mini_apps import world as world

# 10:00 in Tashkent.
NOON = datetime(2027, 3, 10, 5, 0, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch):
    moment = [NOON]
    monkeypatch.setattr(app_visits, "now", lambda: moment[0])

    def at(**later):
        moment[0] = NOON + timedelta(**later)

    return at


def server():
    return SimpleNamespace(
        db=app.state.db, settings=SimpleNamespace(mini_key="ab" * 32)
    )


def application(**fields):
    return {"_id": str(uuid4()), "owner": ObjectId(), **fields}


def read(state, row, days=7, exact=True):
    return app_visits.statistics(state.db, row["_id"], days, exact=exact)


def test_a_visit_ends_after_thirty_quiet_minutes(client, clock):
    state, row, student = server(), application(), ObjectId()
    for minutes in (0, 10, 39, 68):
        clock(minutes=minutes)
        app_visits.record(state, row, student)
    assert read(state, row)["visits"]["value"] == 1
    clock(minutes=68 + 31)
    app_visits.record(state, row, student)
    result = read(state, row)
    assert result["visits"]["value"] == 2
    assert result["students"]["value"] == 1
    assert result["hours"][10] == 1 and result["hours"][11] == 1


def test_parallel_first_requests_are_one_visit(client, clock, monkeypatch):
    state, row, student = server(), application(), ObjectId()
    app_visits.record(state, row, student)
    # The second request looked before the first had written.
    students = state.db.app_visit_students
    monkeypatch.setattr(students, "find_one", lambda *a, **k: None)
    state.db = SimpleNamespace(
        app_visit_students=students, app_visit_days=state.db.app_visit_days
    )
    app_visits.record(state, row, student)
    assert read(state, row)["visits"]["value"] == 1


@pytest.mark.skipif(not os.getenv("TEST_MONGO_URI"), reason="Requires a real MongoDB")
def test_parallel_first_requests_on_a_real_database(clock):
    name = "21id_test_" + uuid4().hex
    with MongoClient(os.environ["TEST_MONGO_URI"]) as mongo:
        state = SimpleNamespace(
            db=mongo[name], settings=SimpleNamespace(mini_key="ab" * 32)
        )
        try:
            app_visits.create_indexes(state.db)
            row, student = application(), ObjectId()
            with ThreadPoolExecutor(8) as pool:
                list(
                    pool.map(
                        lambda _: app_visits.record(state, row, student), range(32)
                    )
                )
            result = read(state, row)
            assert result["visits"]["value"] == result["students"]["value"] == 1
        finally:
            mongo.drop_database(name)


def test_unique_students_are_not_a_sum_of_days(client, clock):
    state, row = server(), application()
    students = [ObjectId() for _ in range(4)]
    # Days from the first: who came.
    for day, who in ((0, [0, 1]), (3, [0]), (7, [0, 2]), (9, [0, 1, 3]), (13, [3])):
        clock(days=day)
        for index in who:
            app_visits.record(state, row, students[index])
    clock(days=13)
    week = read(state, row)
    # Days 7 to 13: students 0, 1, 2 and 3. Before: 0 and 1.
    assert week["students"] == {"value": 4, "previous": 2}
    assert week["visits"] == {"value": 6, "previous": 3}
    assert week["new_students"] == {"value": 2, "previous": 2}
    assert sum(day["students"] for day in week["series"]) == 6
    month = read(state, row, 30)
    assert month["students"]["value"] == 4
    # Counting did not cover the 30 days before: nothing to compare with.
    assert month["students"]["previous"] is None


def test_days_end_at_midnight_in_tashkent(client, clock):
    state, row, student = server(), application(), ObjectId()
    # 23:59 and, two minutes later, 00:01 in Tashkent; the same day in UTC.
    for minutes in (13 * 60 + 59, 14 * 60 + 1):
        clock(minutes=minutes)
        app_visits.record(state, row, student)
    series = read(state, row)["series"]
    assert [(d["day"], d["visits"], d["students"]) for d in series[-2:]] == [
        ("2027-03-10", 1, 1),
        ("2027-03-11", 0, 1),
    ]
    assert read(state, row)["students"]["value"] == 1


def test_managers_see_completed_days_and_never_one_or_two_students(client, clock):
    owner = ObjectId()
    state, row = server(), application(owner=owner)
    three = [ObjectId() for _ in range(3)]
    for student in (*three, owner):
        app_visits.record(state, row, student)
    clock(days=1)
    app_visits.record(state, row, ObjectId())
    clock(days=2)
    for student in three:
        app_visits.record(state, row, student)
    managed = read(state, row, 30, exact=False)
    # Today (day 2) is not there, and the day of one student is left out everywhere.
    assert [d["day"] for d in managed["series"][-2:]] == ["2027-03-10", "2027-03-11"]
    assert managed["series"][-1] == {
        "day": "2027-03-11",
        "visits": None,
        "students": None,
    }
    assert managed["visits"]["value"] == 3 and sum(managed["hours"]) == 3
    assert managed["students"]["value"] == 4 and managed["new_students"]["value"] == 3
    assert managed["team_visits"] is None and managed["completed_only"]
    assert read(state, row, 7, exact=False)["visits"] == managed["visits"]
    admin = read(state, row, 30)
    assert admin["visits"]["value"] == 7 and admin["team_visits"] == 1
    assert admin["series"][-1]["day"] == "2027-03-12"


def test_students_of_hidden_days_are_still_counted_once(client, clock):
    state, row = server(), application()
    six = [ObjectId() for _ in range(6)]
    for day in range(3):
        clock(days=day)
        for student in six[day * 2 : day * 2 + 2]:
            app_visits.record(state, row, student)
    clock(days=3)
    for student in six:
        app_visits.record(state, row, student)
    clock(days=4)
    managed = read(state, row, exact=False)
    assert managed["students"]["value"] == 6
    assert managed["visits"]["value"] == sum(managed["hours"]) == 6


def test_a_student_first_seen_on_a_hidden_day_counts_in_every_window(client, clock):
    state, row = server(), application()
    three = [ObjectId() for _ in range(3)]
    app_visits.record(state, row, three[0])
    clock(days=1)
    for student in three:
        app_visits.record(state, row, student)
    clock(days=2)
    for days in (7, 30):
        assert read(state, row, days, exact=False)["students"]["value"] == 3


def test_managers_see_no_new_students_below_three(client, clock):
    state, row = server(), application()
    three = [ObjectId() for _ in range(3)]
    for student in three:
        app_visits.record(state, row, student)
    clock(days=40)
    for student in (ObjectId(), ObjectId()):
        app_visits.record(state, row, student)
    clock(days=41)
    managed = read(state, row, 7, exact=False)
    assert managed["new_students"]["value"] == 0 and managed["hours"] is None


def test_a_late_request_from_before_midnight_changes_nothing(client, clock):
    state, row, student = server(), application(), ObjectId()
    for minutes in (14 * 60 + 1, 13 * 60 + 59):
        clock(minutes=minutes)
        app_visits.record(state, row, student)
    clock(minutes=14 * 60 + 5)
    assert [d["students"] for d in read(state, row)["series"][-2:]] == [0, 1]


def test_a_former_manager_is_counted_as_a_student(client, clock):
    manager = ObjectId()
    state, row = server(), application(manager_ids=[manager])
    app_visits.record(state, row, manager)
    clock(days=1)
    app_visits.record(state, {**row, "manager_ids": []}, manager)
    result = read(state, row)
    assert result["students"]["value"] == result["new_students"]["value"] == 1


def test_owner_and_managers_are_counted_apart(client, clock):
    owner, manager = ObjectId(), ObjectId()
    state, row = server(), application(owner=owner, manager_ids=[manager])
    for user in (owner, manager):
        app_visits.record(state, row, user)
    result = read(state, row)
    assert result["team_visits"] == 2
    assert result["visits"]["value"] == result["students"]["value"] == 0


def signed_in(world, client_id, user=None):
    """As auth-api writes it for every accepted sign-in, remembered ones too."""
    world.db.audit.insert_one(
        {
            "event": "consent.granted",
            "at": datetime.now(UTC),
            "user_id": str(user or world.me),
            "client_id": client_id,
            "skipped": True,
        }
    )


def test_an_ordinary_sign_in_is_one_visit(world):
    plain = world.app(mini=None)
    world.db.web_apps.update_one({"_id": plain}, {"$unset": {"mini": ""}})
    hosted = world.app()
    draft = world.app(status="pending")
    for key in (plain, hosted, draft, "21id-portal"):
        signed_in(world, key)
    state = app.state
    world.session(hosted)
    for _ in range(2):
        app_visits.count_sign_ins(state)
    assert visits(world, plain) == visits(world, hosted) == 1
    assert visits(world, draft) == 0


def test_refused_indexes_and_writes_are_a_line_not_a_failure(
    world, monkeypatch, caplog
):
    def refused(*args, **kwargs):
        raise OperationFailure("not authorized", 13)

    monkeypatch.setattr(world.db.app_visit_days, "create_index", refused)
    app_visits.create_indexes(
        SimpleNamespace(
            app_visit_days=world.db.app_visit_days,
            app_visit_students=world.db.app_visit_students,
        )
    )
    monkeypatch.setattr(app_visits, "_record", refused)
    monkeypatch.setattr(app_visits, "_warned", 0.0)
    caplog.clear()
    for _ in range(5):
        app_visits.record(app.state, {"_id": "a"}, world.me)
    assert len(caplog.records) == 1 and not caplog.records[0].exc_info


def visits(world, key):
    return app_visits.statistics(world.db, key, 7, exact=True)["visits"]["value"]


def test_launch_and_its_session_are_one_visit_and_tests_are_not_counted(world):
    key, draft = world.app(), world.app(status="pending", owner=world.me)
    session = world.session(key)
    assert world.call(key, "21id", "me", session).status_code == 200
    assert visits(world, key) == 1
    assert world.db.app_visit_students.count_documents({}) == 1
    assert str(world.me) not in str(list(world.db.app_visit_students.find()))
    world.session(draft)
    assert world.db.app_visit_days.count_documents({"app_id": draft}) == 0


def test_direct_sign_in_and_a_later_session_check_count(world, monkeypatch):
    key = world.app()
    response = world.client.post(
        "/api/internal/mini/session",
        json={"app_id": key, "access_token": world.token(key, "openid")},
        headers=RUNTIME,
    )
    assert response.status_code == 200 and visits(world, key) == 1
    later = datetime.now(UTC) + timedelta(hours=2)
    monkeypatch.setattr(app_visits, "now", lambda: later)
    session = response.json()["session"]
    assert world.call(key, "21id", "me", session).status_code == 200
    assert visits(world, key) == 2


def test_a_recording_failure_does_not_break_sign_in(world, monkeypatch):
    def broken(*args):
        raise RuntimeError("down")

    monkeypatch.setattr(app_visits, "_record", broken)
    key = world.app()
    assert world.call(key, "21id", "me", world.session(key)).status_code == 200


def test_only_the_team_and_administrators_read_statistics(world):
    mine = world.app(owner=world.me)
    managed = world.app(manager_ids=[world.me])
    other = world.app()
    for key in (mine, managed):
        assert world.client.get(f"/api/apps/{key}/statistics").status_code == 200
    # A stranger, and a manager of another app.
    assert world.client.get(f"/api/apps/{other}/statistics").status_code == 404
    assert world.client.get(f"/api/admin/apps/{mine}/statistics").status_code == 403
    assert world.client.get(f"/api/apps/{mine}/statistics?days=31").status_code == 422
    app.state.settings.global_admin_ids = str(world.me)
    set_proof(world.db)
    assert (
        world.client.get(f"/api/admin/apps/{other}/statistics?days=90").json()["days"]
        == 90
    )
    world.client.cookies.clear()
    assert world.client.get(f"/api/apps/{mine}/statistics").status_code == 401


def test_deleting_an_app_removes_its_visits(world, clock):
    state = server()
    row = application()
    keep = application()
    for one in (row, keep):
        app_visits.record(state, one, ObjectId())
    account_deletion.retire_app(
        SimpleNamespace(db=world.db, hydra=app.state.hydra), row
    )
    for name in ("app_visit_days", "app_visit_students"):
        assert [r["app_id"] for r in world.db[name].find()] == [keep["_id"]]
