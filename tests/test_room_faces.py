"""Room camera matching: roster scope, mandatory head movement, cooldowns.

Detector and recognizer are replaced by scripted results; no models, images or
network are used.
"""

from types import SimpleNamespace

import pytest

from web21 import face_engine, room_faces

CFG = SimpleNamespace(face_threshold=0.5, face_room_standalone=True)
ALEX, BOB = "a" * 24, "b" * 24


class Rows:
    def __init__(self, rows):
        self.rows = rows
        self.queries = []

    def find(self, query):
        self.queries.append(query)
        return [r for r in self.rows if _match(r, query)]


def _match(row, query):
    for key, cond in query.items():
        value = row.get(key)
        if isinstance(cond, dict):
            if "$in" in cond and value not in cond["$in"]:
                return False
            if "$exists" in cond and (key in row) != cond["$exists"]:
                return False
        elif value != cond:
            return False
    return True


def seen(turn):
    """Eye, nose and mouth points with the nose turned sideways by ``turn``."""
    return [280, 210, 360, 210, 320 + turn * 80, 240, 295, 280, 345, 280]


def make_db(opt_in=("alex", "bob"), verified=("alex", "bob")):
    ids = {"alex": ALEX, "bob": BOB}
    users = [{"_id": ids[n], "nickname": n, "is_verified": n in verified} for n in ids]
    refs = {"alex": [1.0, 0.0], "bob": [0.0, 1.0]}
    profiles = []
    for n in ids:
        p = {"_id": ids[n], "face_reference": refs[n]}
        if n in opt_in:
            p["face_room_at"] = 1
        profiles.append(p)
    return SimpleNamespace(user=Rows(users), web_profiles=Rows(profiles))


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    room_faces.reset()
    now = [100.0]
    monkeypatch.setattr(room_faces, "_now", lambda: now[0])
    monkeypatch.setattr(face_engine, "decrypt", lambda cfg, v: v)
    yield now
    room_faces.reset()


@pytest.fixture
def scene(monkeypatch):
    seen = {"result": None}
    monkeypatch.setattr(room_faces, "_analyze", lambda *a: seen["result"])
    return seen


def call(db, candidates=("alex", "bob"), mode="auto", h=60, v=60, camera="cam1"):
    return room_faces.identify(CFG, db, camera, None, list(candidates), h, v, mode)


def step(clock, dt=0.5):
    clock[0] += dt


def test_still_face_never_approves(scene, clock):
    db = make_db()
    scene["result"] = (seen(0.0), [1.0, 0.0])
    first = call(db)
    assert first["status"] in ("left", "right")
    for _ in range(10):
        step(clock)
        assert call(db)["status"] == first["status"]


def test_movement_sequence_approves_canonical_subject(scene, clock):
    db = make_db()
    scene["result"] = (seen(0.0), [1.0, 0.0])
    want = call(db)["status"]
    pose = 0.0
    out = None
    for _ in range(room_faces.STEPS):
        pose += -0.3 if want == "left" else 0.3
        scene["result"] = (seen(pose), [1.0, 0.0])
        step(clock)
        out = call(db)
        want = out["status"]
    assert out == {"status": "approved", "subject": ALEX, "nickname": "alex"}
    # Approval is single use: the next frame starts a fresh challenge.
    step(clock)
    assert call(db)["status"] in ("left", "right")


@pytest.mark.parametrize("want, shift", [("left", -0.3), ("right", 0.3)])
def test_door_camera_image_direction(monkeypatch, scene, clock, want, shift):
    monkeypatch.setattr(
        room_faces.secrets,
        "choice",
        lambda choices: want if want in choices else choices[0],
    )
    db = make_db()
    scene["result"] = (seen(0.0), [1.0, 0.0])
    assert call(db)["status"] == want
    scene["result"] = (seen(shift), [1.0, 0.0])
    step(clock)
    assert call(db)["status"] != "denied"
    assert room_faces._states["cam1"]["index"] == 1


def test_wrong_direction_denies_then_cools_down(scene, clock):
    db = make_db()
    scene["result"] = (seen(0.0), [1.0, 0.0])
    want = call(db)["status"]
    scene["result"] = (seen(0.3 if want == "left" else -0.3), [1.0, 0.0])
    step(clock)
    assert call(db)["status"] == "denied"
    step(clock)
    assert call(db)["status"] == "idle"
    step(clock, room_faces.DENY_COOLDOWN)
    scene["result"] = (seen(0.0), [1.0, 0.0])
    assert call(db)["status"] in ("left", "right")


def test_different_person_mid_challenge_is_denied(scene, clock):
    db = make_db()
    scene["result"] = (seen(0.0), [1.0, 0.0])
    want = call(db)["status"]
    scene["result"] = (seen(-0.3 if want == "left" else 0.3), [0.0, 1.0])
    step(clock)
    assert call(db)["status"] == "denied"


def test_only_roster_opted_in_verified_can_match(scene, clock):
    scene["result"] = (seen(0.0), [1.0, 0.0])
    assert call(make_db(opt_in=("bob",)))["status"] == "idle"
    assert call(make_db(verified=("bob",)))["status"] == "idle"
    assert call(make_db(), candidates=("bob",))["status"] == "idle"
    assert call(make_db(), candidates=())["status"] == "idle"


def test_ambiguous_match_is_rejected(scene):
    scene["result"] = (seen(0.0), [1.0, 1.0])
    assert call(make_db())["status"] == "idle"


def test_unknown_face_and_no_face_are_idle(scene):
    db = make_db()
    scene["result"] = None
    assert call(db)["status"] == "idle"
    scene["result"] = (seen(0.0), [-1.0, -1.0])
    assert call(db)["status"] == "idle"


def test_face_lost_resets_progress(scene, clock):
    db = make_db()
    scene["result"] = (seen(0.0), [1.0, 0.0])
    call(db)
    scene["result"] = None
    step(clock)
    assert call(db)["status"] == "idle"
    assert room_faces._states == {}


def test_step_timeout_restarts(scene, clock):
    db = make_db()
    scene["result"] = (seen(0.0), [1.0, 0.0])
    call(db)
    step(clock, room_faces.STEP_SECONDS + 1)
    scene["result"] = (seen(0.0), [1.0, 0.0])
    assert call(db)["status"] in ("left", "right")
    assert room_faces._states["cam1"]["index"] == 0


def test_cameras_are_isolated_and_bad_input_denied(scene, clock):
    db = make_db()
    scene["result"] = (seen(0.0), [1.0, 0.0])
    call(db, camera="cam1")
    call(db, camera="cam2")
    assert set(room_faces._states) == {"cam1", "cam2"}
    assert call(db, mode="x")["status"] == "denied"
    assert call(db, h=5)["status"] == "denied"
    assert call(db, camera="bad camera")["status"] == "denied"


def test_candidates_are_sanitised(scene):
    db = make_db()
    scene["result"] = None
    call(db, candidates=["Alex", "alex", "x y", "al;ex", "é", "bob"])
    assert db.user.queries[0]["nickname"]["$in"] == ["alex", "bob"]


def test_door_match_is_denied_unless_standalone_is_explicit(scene, clock):
    db = make_db()
    scene["result"] = (seen(0.0), [1.0, 0.0])
    off = SimpleNamespace(face_threshold=0.5)
    assert room_faces.identify(off, db, "cam1", None, ["alex"], 60, 60, "auto") == {
        "status": "denied"
    }
    off = SimpleNamespace(face_threshold=0.5, face_room_standalone=False)
    assert room_faces.identify(off, db, "cam1", None, ["alex"], 60, 60, "auto") == {
        "status": "denied"
    }
