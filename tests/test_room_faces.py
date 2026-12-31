"""Room camera matching: roster scope, mandatory head movement, cooldowns.

Detector and recognizer are replaced by scripted results; no models, images or
network are used.
"""

from itertools import count
from types import SimpleNamespace

import numpy as np
import pytest

from web21 import face_engine, room_faces
from web21.face import search_threshold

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


FRAMES = count()
CROPS = count()


def measure(live=0.99, moire=False, framed=False):
    """Passive-check readings of one frame; the face differs from frame to frame."""
    crop = np.full((64, 64), next(CROPS) % 2 * 10, dtype=np.uint8)
    return live, moire, framed, crop


def view(turn, person=(1.0, 0.0), digest=None, **readings):
    """What ``_analyze`` reports for one new frame."""
    return (
        seen(turn),
        list(person),
        measure(**readings),
        digest or str(next(FRAMES)).encode(),
    )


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
    """``scene["result"]`` is a view, or a function giving a new one per frame."""
    scene = {"result": None}

    def analyze(*args):
        result = scene["result"]
        return result() if callable(result) else result

    monkeypatch.setattr(room_faces, "_analyze", analyze)
    return scene


def call(db, candidates=("alex", "bob"), mode="auto", h=60, v=60, camera="cam1"):
    return room_faces.identify(CFG, db, camera, None, list(candidates), h, v, mode)


def step(clock, dt=0.5):
    clock[0] += dt


def toward(side, amount=0.3):
    """Door-camera convention: ``left`` moves the nose to the image's left."""
    return -amount if side == "left" else amount


def show(clock, scene, db, turn, **readings):
    scene["result"] = view(turn, **readings)
    step(clock)
    return call(db)


def sequence(monkeypatch, *steps):
    monkeypatch.setattr(room_faces.secrets, "choice", lambda choices: steps)


def person_follows(clock, scene, db, **readings):
    """Look ahead, turn as asked, look ahead again, until the answer is final."""
    out = show(clock, scene, db, 0.0, **readings)
    for _ in range(room_faces.STEPS * 2):
        if out["status"] in ("approved", "denied"):
            break
        turn = toward(out["status"]) if out["status"] != "idle" else 0.0
        out = show(clock, scene, db, turn, **readings)
    return out


def test_still_face_never_approves(scene, clock):
    db = make_db()
    scene["result"] = lambda: view(0.0)
    first = call(db)
    assert first["status"] in ("left", "right")
    for _ in range(10):
        step(clock)
        assert call(db)["status"] == first["status"]


def test_a_real_movement_sequence_approves_the_canonical_subject(scene, clock):
    db = make_db()
    out = person_follows(clock, scene, db)
    assert out == {"status": "approved", "subject": ALEX, "nickname": "alex"}
    # Approval is single use: the next frame starts a fresh challenge.
    assert show(clock, scene, db, 0.0)["status"] in ("left", "right")


def test_every_sequence_needs_both_sides_and_is_not_just_alternating():
    sequences = set(room_faces.SEQUENCES)
    assert all(set(s) == {"left", "right"} for s in sequences)
    for i in (1, 2):
        assert any(s[i] == s[i - 1] for s in sequences)
        assert any(s[i] != s[i - 1] for s in sequences)


@pytest.mark.parametrize("steps", room_faces.SEQUENCES)
@pytest.mark.parametrize("photo", [0.3, -0.3], ids=["turned", "mirrored"])
def test_a_frontal_and_one_turned_photo_never_open(
    monkeypatch, scene, clock, steps, photo
):
    """Frontal, turned, frontal, turned, ... with the same two pictures."""
    sequence(monkeypatch, *steps)
    db = make_db()
    for turn in [0.0, photo] * 8:
        assert show(clock, scene, db, turn)["status"] != "approved"


def test_the_head_returns_to_the_front_between_turns(monkeypatch, scene, clock):
    sequence(monkeypatch, "left", "right", "left")
    db = make_db()
    assert show(clock, scene, db, 0.0)["status"] == "left"
    assert show(clock, scene, db, -0.3)["status"] == "idle"
    # Swinging straight to the other side does not count.
    assert show(clock, scene, db, 0.3)["status"] == "idle"
    assert show(clock, scene, db, -0.1)["status"] == "idle"
    assert show(clock, scene, db, 0.0)["status"] == "right"
    # The baseline is still the first frontal frame.
    assert show(clock, scene, db, 0.1)["status"] == "right"
    assert show(clock, scene, db, 0.3)["status"] == "idle"


def test_the_first_frame_has_to_look_ahead(scene, clock):
    db = make_db()
    for turn in (0.3, -0.3, 0.1):
        assert show(clock, scene, db, turn)["status"] == "idle"
    assert room_faces._states == {}


@pytest.mark.parametrize(
    "readings",
    [{"live": 0.1}, {"moire": True}, {"framed": True}],
    ids=["model", "screen_grid", "held_outline"],
)
def test_the_right_moves_of_a_picture_are_denied(scene, clock, readings):
    assert person_follows(clock, scene, make_db(), **readings) == {"status": "denied"}


def test_frames_that_do_not_move_are_denied(monkeypatch, scene, clock):
    crop = np.zeros((64, 64), dtype=np.uint8)
    monkeypatch.setattr(
        "tests.test_room_faces.measure", lambda **k: (0.99, False, False, crop)
    )
    assert person_follows(clock, scene, make_db()) == {"status": "denied"}


def test_a_replayed_frame_is_denied_also_in_a_later_attempt(monkeypatch, scene, clock):
    sequence(monkeypatch, "left", "right", "left")
    db = make_db()
    assert show(clock, scene, db, 0.0, digest=b"first")["status"] == "left"
    show(clock, scene, db, -0.3)
    assert show(clock, scene, db, 0.0, digest=b"first")["status"] == "denied"
    step(clock, room_faces.MAX_COOLDOWN)
    assert show(clock, scene, db, 0.0, digest=b"first")["status"] == "idle"
    assert room_faces._states == {}


def test_too_many_frames_end_the_attempt(monkeypatch, scene, clock):
    monkeypatch.setattr(room_faces, "MAX_ATTEMPT_FRAMES", 4)
    db = make_db()
    answers = [show(clock, scene, db, 0.0)["status"] for _ in range(5)]
    assert answers[-1] == "denied"


def test_the_whole_attempt_is_limited_in_time(monkeypatch, scene, clock):
    monkeypatch.setattr(room_faces, "STEP_SECONDS", room_faces.SESSION_SECONDS * 2)
    db = make_db()
    show(clock, scene, db, 0.0)
    step(clock, room_faces.SESSION_SECONDS)
    assert call(db)["status"] == "idle"
    assert room_faces._states == {}


def test_a_check_that_fails_to_run_denies(monkeypatch, scene, clock):
    db = make_db()
    show(clock, scene, db, 0.0)

    def broken():
        raise RuntimeError("native failure")

    scene["result"] = broken
    step(clock)
    assert call(db)["status"] == "denied"
    assert room_faces._states == {}


def test_a_broken_final_check_denies(monkeypatch, scene, clock):
    def broken(measures):
        raise RuntimeError("native failure")

    monkeypatch.setattr(face_engine, "_judge", broken)
    assert person_follows(clock, scene, make_db()) == {"status": "denied"}


def _abandon_by_hiding(clock, scene, db):
    scene["result"] = None
    step(clock)
    call(db)


def _abandon_by_timeout(clock, scene, db):
    step(clock, room_faces.STEP_SECONDS)
    call(db)


def _abandon_by_emptying_the_roster(clock, scene, db):
    step(clock)
    call(db, candidates=())


@pytest.mark.parametrize(
    "abandon",
    [_abandon_by_hiding, _abandon_by_timeout, _abandon_by_emptying_the_roster],
)
def test_restarting_an_attempt_does_not_reset_the_cooldown(scene, clock, abandon):
    db = make_db()
    assert show(clock, scene, db, 0.0)["status"] in ("left", "right")
    abandon(clock, scene, db)
    assert show(clock, scene, db, 0.0)["status"] == "idle"
    assert room_faces._states == {}
    # Another door does not help either.
    scene["result"] = view(0.0)
    assert call(db, camera="cam2")["status"] == "idle"
    step(clock, room_faces.DENY_COOLDOWN)
    assert show(clock, scene, db, 0.0)["status"] in ("left", "right")


def test_a_students_cooldown_grows_with_each_wrong_turn(monkeypatch, scene, clock):
    sequence(monkeypatch, "left", "right", "left")
    db = make_db()
    for wait in (5, 10, 20):
        assert show(clock, scene, db, 0.0)["status"] == "left"
        assert show(clock, scene, db, 0.3)["status"] == "denied"
        step(clock, wait - 1)
        assert show(clock, scene, db, 0.0)["status"] == "idle"
        step(clock, 1)


@pytest.mark.parametrize("failure", ["replay", "liveness"])
def test_replays_and_failed_liveness_lengthen_the_wait(
    monkeypatch, scene, clock, failure
):
    sequence(monkeypatch, "left", "right", "left")
    db = make_db()
    for wait in (5, 10):
        if failure == "replay":
            digest = f"replay-{wait}".encode()
            show(clock, scene, db, 0.0, digest=digest)
            out = show(clock, scene, db, 0.0, digest=digest)
        else:
            out = person_follows(clock, scene, db, live=0.1)
        assert out["status"] == "denied"
        step(clock, wait - 1)
        assert show(clock, scene, db, 0.0)["status"] == "idle"
        step(clock, 1)


@pytest.mark.parametrize(
    "want, shift, other", [("left", -0.3, "right"), ("right", 0.3, "left")]
)
def test_door_camera_image_direction(monkeypatch, scene, clock, want, shift, other):
    sequence(monkeypatch, want, other, want)
    db = make_db()
    assert show(clock, scene, db, 0.0)["status"] == want
    assert show(clock, scene, db, shift)["status"] == "idle"
    assert room_faces._states["cam1"]["index"] == 1


def test_wrong_direction_denies_then_cools_down(monkeypatch, scene, clock):
    """A mirrored turned picture moves the nose the other way."""
    sequence(monkeypatch, "left", "right", "left")
    db = make_db()
    show(clock, scene, db, 0.0)
    assert show(clock, scene, db, 0.3)["status"] == "denied"
    assert show(clock, scene, db, 0.0)["status"] == "idle"
    step(clock, room_faces.DENY_COOLDOWN)
    assert show(clock, scene, db, 0.0)["status"] == "left"


def test_different_person_mid_challenge_is_denied(scene, clock):
    db = make_db()
    show(clock, scene, db, 0.0)
    assert show(clock, scene, db, 0.3, person=(0.0, 1.0))["status"] == "denied"


def test_a_larger_roster_needs_a_closer_match(scene, clock):
    cfg = SimpleNamespace(face_threshold=0.36, face_room_standalone=True)
    near = search_threshold(cfg.face_threshold, 2)
    assert near > cfg.face_threshold
    score = (near + cfg.face_threshold) / 2
    scene["result"] = view(0.0, person=(score, 0.0, (1 - score**2) ** 0.5))
    db = make_db()
    for row, ref in zip(db.web_profiles.rows, ([1, 0, 0], [0, 1, 0]), strict=True):
        row["face_reference"] = ref
    args = (None, ["alex", "bob"], 60, 60, "auto")
    assert room_faces.identify(cfg, db, "cam1", *args) == {"status": "idle"}
    assert room_faces.identify(cfg, db, "cam2", None, ["alex"], 60, 60, "auto")[
        "status"
    ] in ("left", "right")


def test_only_roster_opted_in_verified_can_match(scene, clock):
    scene["result"] = view(0.0)
    assert call(make_db(opt_in=("bob",)))["status"] == "idle"
    assert call(make_db(verified=("bob",)))["status"] == "idle"
    assert call(make_db(), candidates=("bob",))["status"] == "idle"
    assert call(make_db(), candidates=())["status"] == "idle"


def test_ambiguous_match_is_rejected(scene):
    scene["result"] = view(0.0, person=(1.0, 1.0))
    assert call(make_db())["status"] == "idle"


def test_unknown_face_and_no_face_are_idle(scene):
    db = make_db()
    scene["result"] = None
    assert call(db)["status"] == "idle"
    scene["result"] = view(0.0, person=(-1.0, -1.0))
    assert call(db)["status"] == "idle"


def test_cameras_are_isolated_and_bad_input_denied(scene, clock):
    db = make_db()
    scene["result"] = view(0.0)
    call(db, camera="cam1")
    scene["result"] = view(0.0, person=(0.0, 1.0))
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
    scene["result"] = view(0.0)
    off = SimpleNamespace(face_threshold=0.5)
    assert room_faces.identify(off, db, "cam1", None, ["alex"], 60, 60, "auto") == {
        "status": "denied"
    }
    off = SimpleNamespace(face_threshold=0.5, face_room_standalone=False)
    assert room_faces.identify(off, db, "cam1", None, ["alex"], 60, 60, "auto") == {
        "status": "denied"
    }


def test_abandoned_attempts_never_lengthen_the_wait(scene, clock):
    """Walking past a camera, or one still photo, must not lock a student out."""
    db = make_db()
    for abandon in (_abandon_by_hiding, _abandon_by_timeout) * 3:
        assert show(clock, scene, db, 0.0)["status"] in ("left", "right")
        abandon(clock, scene, db)
        step(clock, room_faces.DENY_COOLDOWN)


def test_a_failure_on_one_camera_stops_attempts_on_the_others(
    monkeypatch, scene, clock
):
    sequence(monkeypatch, "left", "right", "left")
    db = make_db()
    scene["result"] = view(0.0)
    assert call(db, camera="cam2")["status"] == "left"
    show(clock, scene, db, 0.0)
    assert show(clock, scene, db, 0.3)["status"] == "denied"
    scene["result"] = view(-0.3)
    assert call(db, camera="cam2")["status"] == "denied"
    assert room_faces._states == {}


def test_an_expired_attempt_elsewhere_blocks_before_a_new_one_starts(scene, clock):
    db = make_db()
    scene["result"] = view(0.0)
    assert call(db, camera="cam2")["status"] in ("left", "right")
    step(clock, room_faces.STEP_SECONDS)
    assert show(clock, scene, db, 0.0)["status"] == "idle"
    assert room_faces._states == {}


def test_a_long_forgotten_attempt_does_not_stop_a_later_one(scene, clock):
    db = make_db()
    scene["result"] = view(0.0)
    call(db, camera="cam2")
    step(clock, room_faces.STEP_SECONDS + room_faces.DENY_COOLDOWN)
    assert show(clock, scene, db, 0.0)["status"] in ("left", "right")
