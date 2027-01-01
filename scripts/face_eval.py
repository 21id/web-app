"""Measure Face ID matching and attack the camera check with the real models.

    .venv/bin/python -m scripts.face_eval [--images 3000] [--faces 40]

Models (OpenCV Zoo YuNet and SFace, MiniFASNet, about 43 MB) go to a temporary
directory that is removed afterwards. LFW images are streamed into memory and
never written to disk. Nothing here is a real student's photo. Attacks go through
``face_engine.observe`` and ``face_engine.inspect`` like a browser's photos.
"""

import argparse
import hashlib
import json
import math
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np

from web21 import face, face_engine

ZOO = "https://huggingface.co/opencv/{}/resolve/main/{}"
DETECTOR = ("face_detection_yunet", "face_detection_yunet_2023mar.onnx")
RECOGNIZER = ("face_recognition_sface", "face_recognition_sface_2021dec.onnx")
SPOOF = "https://github.com/yakhyo/face-anti-spoofing/releases/download/weights/{}"
ANTISPOOF = (
    (
        "MiniFASNetV2.onnx",
        "b32929adc2d9c34b9486f8c4c7bc97c1b69bc0ea9befefc380e4faae4e463907",
    ),
    (
        "MiniFASNetV1SE.onnx",
        "ebab7f90c7833fbccd46d3a555410e78d969db5438e169b6524be444862b3676",
    ),
)
# The object ids OpenCV Zoo's own repositories publish for these two files.
ZOO_SHA256 = {
    DETECTOR[1]: "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    RECOGNIZER[1]: "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
}
LFW = "https://huggingface.co/datasets/marcelohaps/lfw"
LFW_API = "https://huggingface.co/api/datasets/marcelohaps/lfw/tree/main/train/images/"
THRESHOLDS = (0.30, 0.363, 0.40, 0.45, 0.50, 0.55)
BASE = 0.45
ASKED = ["left"]
WIDTH, HEIGHT = 640, 480


def fetch(url):
    failures = 0
    while True:
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code != 429:
                raise
            # Anonymous Hugging Face downloads: 3000 files per 5 minutes.
            time.sleep(int(error.headers.get("Retry-After", 30)) + 1)
        except OSError:
            failures += 1
            if failures == 5:
                raise
            time.sleep(2**failures)


def lfw(count, cache):
    """The first ``count`` images in alphabetical order, as ``(person, bytes)``."""
    paths = []
    shard = 0
    while len(paths) < count:
        listing = json.loads(fetch(f"{LFW_API}{shard:03d}?limit=1000"))
        paths += sorted(e["path"] for e in listing if e["path"].endswith(".jpg"))
        shard += 1
    paths = paths[:count]
    folder = cache / "lfw"
    folder.mkdir(exist_ok=True)

    def one(path):
        kept = folder / Path(path).name
        if not kept.exists():
            kept.write_bytes(fetch(f"{LFW}/resolve/main/{path}"))
        return kept.read_bytes()

    with ThreadPoolExecutor(12) as pool:
        data = list(pool.map(one, paths))
    return [
        (Path(p).stem.rsplit("_", 1)[0], d) for p, d in zip(paths, data, strict=True)
    ]


def main_face(detector, image):
    """The face nearest the middle: LFW pictures often show bystanders."""
    faces = face_engine._faces(detector, image)
    if not len(faces):
        return None
    middle = np.array(image.shape[1::-1]) / 2
    return min(faces, key=lambda f: np.linalg.norm(f[:2] + f[2:4] / 2 - middle))


def covered(image, face, share=1.0):
    """Dark hair drawn over ``share`` of the forehead, down to the brows at 1."""
    out = image.copy()
    rng = np.random.default_rng(0)
    x, y, w, h = face[:4]
    top = y - 0.1 * h
    brow = (face[5] + face[7]) / 2 - 0.12 * h
    end = top + (brow - top) * share
    edge = [
        (x + w * i / 10, end + rng.uniform(-0.04, 0.02) * h) for i in range(10, -1, -1)
    ]
    cv2.fillPoly(
        out,
        [np.int32([(x, top - 0.1 * h), (x + w, top - 0.1 * h), *edge])],
        (25, 35, 55),
    )
    return out


def matching(detector, recognizer, images):
    people, vectors, usable, hairy = [], [], [], []
    found_covered = 0

    def vector_of(image, face):
        vector = recognizer.feature(recognizer.alignCrop(image, face)).flatten()
        return vector / np.linalg.norm(vector)

    for person, data in images:
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        face = main_face(detector, image)
        if face is None:
            continue
        people.append(person)
        vectors.append(vector_of(image, face))
        usable.append(image)
        hidden = covered(image, face)
        again = main_face(detector, hidden)
        found_covered += again is not None
        hairy.append(vectors[-1] * 0 if again is None else vector_of(hidden, again))
    vectors = np.array(vectors, np.float32)
    ids = np.unique(people, return_inverse=True)[1]
    pairs = np.triu_indices(len(ids), 1)
    scores = (vectors @ vectors.T)[pairs]
    same = ids[pairs[0]] == ids[pairs[1]]
    genuine, impostor = scores[same], scores[~same]
    hidden_genuine = (vectors @ np.array(hairy, np.float32).T)[pairs][same]
    print(
        f"\nMATCHING: {len(images)} images, {len(vectors)} with a face, "
        f"{ids.max() + 1} people, {len(genuine)} genuine and "
        f"{len(impostor)} impostor pairs"
    )
    print(f"forehead covered by hair: face found in {found_covered}/{len(vectors)}")
    print("threshold  false-accept        false-reject     false-reject, covered")
    for t in THRESHOLDS:
        fa = int((impostor >= t).sum())
        fr = int((genuine < t).sum())
        print(
            f"{t:<9}  {fa / len(impostor):.2e} ({fa:>5})  "
            f"{fr / len(genuine):.2%} ({fr:>4})  {(hidden_genuine < t).mean():.2%}"
        )
    search(people, vectors)
    # Distinct images for the attacks, one per person.
    first = {}
    for person, image in zip(people, usable, strict=True):
        first.setdefault(person, image)
    return list(first.values())


def search(people, vectors):
    """Sign-in without a nickname: enrol half of the repeat people, try everyone."""
    owners = {}
    for index, person in enumerate(people):
        owners.setdefault(person, []).append(index)
    repeats = [p for p, seen in owners.items() if len(seen) > 1]
    enrolled = [(p, vectors[owners[p][0]]) for p in repeats]
    enrolled_set = set(repeats)
    refs = np.array([v for _, v in enrolled])
    threshold = face.search_threshold(BASE, len(enrolled))
    counts = dict.fromkeys(("right", "wrong", "none", "stranger named"), 0)
    tries = strangers = 0
    for person, seen in owners.items():
        probe = vectors[seen[1] if person in enrolled_set else seen[0]]
        order = np.argsort(refs @ probe)[::-1]
        best, second = refs[order[0]] @ probe, refs[order[1]] @ probe
        named = None
        if best >= threshold and best - second >= face.SEARCH_MARGIN:
            named = enrolled[order[0]][0]
        if person in enrolled_set:
            tries += 1
            counts[
                "right" if named == person else "none" if named is None else "wrong"
            ] += 1
        else:
            strangers += 1
            counts["stranger named"] += named is not None
    print(
        f"search over {len(enrolled)} enrolled at {threshold:.3f}: of {tries} enrolled "
        f"right {counts['right']}, wrong {counts['wrong']}, none {counts['none']}; "
        f"strangers named {counts['stranger named']}/{strangers}"
    )


def portrait(image):
    """An LFW picture filling a 640x480 camera frame."""
    return cv2.resize(image, (WIDTH, WIDTH))[80 : 80 + HEIGHT].copy()


class Subject:
    """One face, posed as a flat picture or as a rounded 3D head."""

    def __init__(self, detector, image):
        self.flat = portrait(image)
        faces = face_engine._faces(detector, self.flat)
        # A bystander would end every attempt as "two faces".
        self.ok = len(faces) == 1
        if not self.ok:
            return
        face = faces[0]
        eyes = (face[4:6] + face[6:8]) / 2
        mouth = (face[10:12] + face[12:14]) / 2
        self.centre = (eyes + mouth) / 2
        self.unit = float(np.linalg.norm(face[6:8] - face[4:6]))
        ys, xs = np.mgrid[0:HEIGHT:0.5, 0:WIDTH:0.5].astype(np.float32)
        u = (xs - self.centre[0]) / self.unit
        v = (ys - self.centre[1]) / self.unit
        dome = 1 - (u / 1.4) ** 2 - (v / 1.8) ** 2
        inside = dome > 0
        nose = (face[8:10] - self.centre) / self.unit
        bump = 0.8 * np.exp(-(((u - nose[0]) / 0.25) ** 2) - ((v - nose[1]) / 0.6) ** 2)
        z = np.sqrt(np.clip(dome, 0, None)) + bump
        self.points = np.stack([u[inside], v[inside], z[inside]])
        self.colours = self.flat[ys[inside].astype(int), xs[inside].astype(int)]

    def head(self, yaw=0.0, pitch=0.0, roll=0.0):
        """Rendered 3D head; positive yaw is the person's own left, pitch is up."""
        u, v, z = self.points
        a, b, c = (math.radians(d) for d in (yaw, pitch, roll))
        u, v = u * math.cos(c) - v * math.sin(c), u * math.sin(c) + v * math.cos(c)
        u, z = u * math.cos(a) + z * math.sin(a), z * math.cos(a) - u * math.sin(a)
        v, z = v * math.cos(b) - z * math.sin(b), z * math.cos(b) + v * math.sin(b)
        order = np.argsort(z)
        x = np.clip(u[order] * self.unit + self.centre[0], 0, WIDTH - 1)
        y = np.clip(v[order] * self.unit + self.centre[1], 0, HEIGHT - 1)
        out = self.flat.copy()
        out[y.astype(int), x.astype(int)] = self.colours[order]
        return out

    def photo(self, yaw=0.0, pitch=0.0, roll=0.0):
        """The flat print tilted in the attacker's hand (perspective warp)."""
        a, b, c = (math.radians(d) for d in (yaw, pitch, roll))
        ry = np.array(
            [[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]]
        )
        rx = np.array(
            [[1, 0, 0], [0, math.cos(b), -math.sin(b)], [0, math.sin(b), math.cos(b)]]
        )
        rz = np.array(
            [[math.cos(c), -math.sin(c), 0], [math.sin(c), math.cos(c), 0], [0, 0, 1]]
        )
        rotate = ry @ rx @ rz
        corners = np.float32([[0, 0], [WIDTH, 0], [WIDTH, HEIGHT], [0, HEIGHT]])
        flat = np.c_[corners - self.centre, np.zeros(4)] @ rotate.T
        # Camera distance of one frame width: an ordinary webcam.
        moved = flat[:, :2] * (WIDTH / (WIDTH - flat[:, 2:])) + self.centre
        warp = cv2.getPerspectiveTransform(corners, np.float32(moved))
        return cv2.warpPerspective(
            self.flat, warp, (WIDTH, HEIGHT), borderValue=(128, 128, 128)
        )


# What the holder of a 3D head or of a print can try for one prompt.
HEAD_MOVES = [{"yaw": s * a} for a in (14, 28) for s in (1, -1)]
PHOTO_MOVES = [
    *({"roll": s * 22} for s in (1, -1)),
    *({axis: s * a} for axis in ("yaw", "pitch") for a in (20, 45) for s in (1, -1)),
    *({"pitch": p, "roll": r} for p in (-55, 55) for r in (30, -30)),
    *({"pitch": 40, "roll": r, "yaw": y} for r in (30, -30) for y in (40, -40)),
]


def turn(render, move, steps=5, hold=3):
    ramp = [
        render(**{k: v * (i + 1) / steps for k, v in move.items()})
        for i in range(steps)
    ]
    return ramp + [ramp[-1]] * hold


def jpeg(frame):
    return cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


def browser(cfg, frames, asked):
    """Live guidance over ``frames``, then the photos the page would submit."""
    state, shots = None, []
    for frame in frames:
        data = jpeg(frame)
        state, live = face_engine.observe(cfg, data, asked, state)
        shots.append((data, live))
        if live["done"] or live["failed"]:
            break
    keep = set()

    def last(end, count):
        keep.update(range(max(0, end - count + 1), end + 1))

    centred = next((i for i, (_, f) in enumerate(shots) if f["centered"]), None)
    if centred is not None:
        last(centred, 4)
    for i in range(1, len(shots)):
        if shots[i][1]["step"] > shots[i - 1][1]["step"]:
            last(i, 3)
    if centred is None or not shots[-1][1]["done"]:
        last(len(shots) - 1, 6)
    kept = [shots[i] for i in sorted(keep)]
    good = [shot for shot in kept if shot[1]["face"] == "ok"]
    return [data for data, _ in good or kept][-face_engine.MAX_FRAMES :]


def check(cfg, frames, asked=ASKED, passive=True):
    """``pass`` or the rejection code of the real server check."""
    photos = browser(cfg, frames, asked)
    try:
        if passive:
            face_engine.inspect(cfg, photos, asked)
        else:
            with mock.patch.object(face_engine, "_check_live", lambda *args: None):
                face_engine.inspect(cfg, photos, asked)
    except face_engine.CaptureError as error:
        return error.code
    return "pass"


def jitter(frame, seed):
    """Camera noise, so that repeated renders are not byte-identical."""
    noise = np.random.default_rng(seed).normal(0, 2, frame.shape)
    return (frame + noise).clip(0, 255).astype(np.uint8)


def steady(frames):
    return [jitter(f, i) for i, f in enumerate(frames)]


def parts_for(cfg, detector, render, moves):
    """Per side, the movement that gets furthest, as an attacker would pick it."""
    found = {}
    for direction in face.DIRECTIONS:
        best = None
        for move in moves:
            attempt = turn(render, move)
            track = face_engine.Track([direction])
            for frame in [render()] * 6 + attempt:
                _, pose, problem = face_engine._head(
                    face_engine._faces(detector, frame)
                )
                track.lost() if problem else track.feed(pose)
                if track.done or track.failed:
                    break
            score = 2 * track.done + track.state["reached"] - track.state["wrong"]
            if best is None or score > best[0]:
                best = score, attempt
            if track.done:
                break
        found[direction] = best[1]
    return found


def clip(start, part):
    return steady([start] * 6 + part)


def examine(cfg, frames, asked):
    """One attempt: ``error`` before the passive checks, else what they measure."""
    photos = browser(cfg, frames, asked)
    seen_by = {}

    def keep(nets, seen):
        measured = [
            (
                face_engine._model_scores(nets, frame, found[:4]),
                face_engine._moire(frame, found[:4]),
                face_engine._framed(frame, found[:4]),
                face_engine._face_grey(frame, found[:4], 64),
            )
            for frame, found in seen
        ]
        models, moire, framed, crops = zip(*measured, strict=True)
        try:
            face_engine._continuous([found for _, found in seen])
            jumped = False
        except face_engine.CaptureError:
            jumped = True
        seen_by.update(
            models=np.array(models),
            moire=np.array(moire),
            framed=np.array(framed),
            moved=face_engine._moved(crops),
            jumped=jumped,
        )

    try:
        with mock.patch.object(face_engine, "_check_live", keep):
            face_engine.inspect(cfg, photos, asked)
    except face_engine.CaptureError as error:
        return {"error": error.code}
    return seen_by


def passes_before(m):
    """The passive checks before the hardening: averages and majorities."""
    return (
        "error" not in m
        and m["models"].mean() >= 0.6
        and (m["moire"] > face_engine.MAX_MOIRE).sum() * 2 <= len(m["moire"])
        and m["framed"].sum() * 2 <= len(m["framed"])
        and m["moved"] >= face_engine.MIN_MOTION
    )


def passes_after(m, limits):
    """``face_engine._continuous`` and ``_judge`` with the limits given."""
    mean, frame, model = limits
    return (
        "error" not in m
        and not m["jumped"]
        and m["models"].mean(axis=1).min() >= frame
        and m["models"].mean() >= mean
        and m["models"].mean(axis=0).min() >= model
        and not (m["moire"] > face_engine.MAX_MOIRE).any()
        and not m["framed"].any()
        and m["moved"] >= face_engine.MIN_MOTION
    )


# Every ordered pair of prompts the server can ask at sign-in.
PAIRS = [(a, b) for a in face.DIRECTIONS for b in face.DIRECTIONS if a != b]
GENUINE = "clean 3D head (genuine stand-in, mask)"
HAIR = "same, hair over forehead"
PRINT = "printed photo, tilted and rotated"
REPLAY_SAME = "replay, recording matches what is asked"
REPLAY_OTHER = "replay, recording of other prompts"
ROWS = (
    GENUINE,
    HAIR,
    "still photo",
    PRINT,
    REPLAY_SAME,
    REPLAY_OTHER,
    "other face takes over",
    "two faces",
)


def attempts(cfg, detector, images, count):
    """``(row, version) -> measures``: before one sideways turn, after two prompts."""
    subjects = [s for s in (Subject(detector, i) for i in images[: count * 2]) if s.ok]
    subjects = subjects[: count + 1]
    results = {}
    parts = [parts_for(cfg, detector, s.head, HEAD_MOVES) for s in subjects]
    for i, (subject, other) in enumerate(zip(subjects, subjects[1:], strict=False)):
        printed = parts_for(cfg, detector, subject.photo, PHOTO_MOVES)

        def go(render, part, prompts):
            return steady([render()] * 6 + [f for name in prompts for f in part[name]])[
                :40
            ]

        side = ("left", "right")[i % 2]
        pair = PAIRS[i % len(PAIRS)]
        for version, asked, recorded in (
            ("before", (side,), ("right" if side == "left" else "left",)),
            ("after", pair, PAIRS[(i + 5) % len(PAIRS)]),
        ):
            genuine = go(subject.head, parts[i], asked)
            stranger = go(other.head, parts[i + 1], asked)
            hair = [
                f if (g := main_face(detector, f)) is None else covered(f, g)
                for f in genuine
            ]
            trials = {
                GENUINE: genuine,
                HAIR: hair,
                "still photo": steady([subject.flat] * 20),
                PRINT: go(subject.photo, printed, asked),
                REPLAY_SAME: genuine,
                REPLAY_OTHER: go(subject.head, parts[i], recorded),
                "other face takes over": genuine[:6] + stranger[6:],
                "two faces": [
                    np.hstack([a[:, 160:480], b[:, 160:480]])
                    for a, b in zip(genuine, stranger, strict=False)
                ],
            }
            for name, frames in trials.items():
                results.setdefault((name, version), []).append(
                    examine(cfg, frames, list(asked))
                )
    return results


def rates(results, limits):
    """Share of attempts that pass, by row, before and after."""
    return {
        name: (
            sum(map(passes_before, results[name, "before"])),
            sum(passes_after(m, limits) for m in results[name, "after"]),
            len(results[name, "after"]),
        )
        for name in ROWS
    }


def choose(results):
    """Liveness limits from the tuning half: meet the targets, else miss them least."""
    default = (
        face_engine.MIN_LIVE,
        face_engine.MIN_LIVE_FRAME,
        face_engine.MIN_LIVE_MODEL,
    )

    def cost(limits):
        table = rates(results, limits)
        share = lambda name: table[name][1] / table[name][2]  # noqa: E731
        missed = (
            max(0, share(PRINT) - 0.05)
            + max(0, share(REPLAY_OTHER) - 0.05)
            + max(0, 1 - share(GENUINE) - 0.05)
        )
        return missed, sum(abs(a - b) for a, b in zip(limits, default, strict=True))

    grid = [
        (mean, frame, model)
        for mean in (0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
        for frame in (0.05, 0.1, 0.2, 0.3, 0.45, 0.6)
        for model in (0.2, 0.35, 0.5, 0.65)
    ]
    return min(grid, key=cost)


def live_on_real(cfg, detector, images, limits):
    """How often ordinary photographs of people are called live."""
    nets = face_engine._engine(cfg)[4]
    each = []
    for image in images:
        frame = portrait(image)
        found = main_face(detector, frame)
        if found is not None:
            each.append(face_engine._model_scores(nets, frame, found[:4]))
    each = np.array(each)
    mean, frame_min, model = limits
    old = (each.mean(axis=1) >= 0.6).mean()
    new = (
        (each.mean(axis=1) >= max(mean, frame_min)) & (each.min(axis=1) >= model)
    ).mean()
    print(
        f"\nANTI-SPOOF on {len(each)} web photos called live: before {old:.1%}, "
        f"after {new:.1%} (press photos, not webcam captures)"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--images", type=int, default=3000, help="LFW images to stream")
    parser.add_argument(
        "--faces", type=int, default=20, help="faces per attack and half"
    )
    parser.add_argument("--cache", type=Path, help="keep downloads here between runs")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        directory = args.cache or Path(temporary)
        directory.mkdir(parents=True, exist_ok=True)

        def cached(name, url):
            path = directory / name
            if not path.exists():
                path.write_bytes(fetch(url))
            return path

        def model(name, url, expected):
            path = cached(name, url)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            print(f"{name} sha256 {digest}")
            if expected and digest != expected:
                raise SystemExit(f"{name}: pinned hash does not match")
            return str(path), digest

        (detector_path, a), (recognizer_path, b) = (
            model(name, ZOO.format(repo, name), ZOO_SHA256[name])
            for repo, name in (DETECTOR, RECOGNIZER)
        )
        (small, c), (wide, d) = (
            model(name, SPOOF.format(name), digest) for name, digest in ANTISPOOF
        )
        cfg = SimpleNamespace(
            face_enabled=True,
            face_threshold=BASE,
            face_encryption_key="A" * 43 + "=",
            face_detector=detector_path,
            face_detector_sha256=a,
            face_recognizer=recognizer_path,
            face_recognizer_sha256=b,
            face_antispoof=small,
            face_antispoof_sha256=c,
            face_antispoof_wide=wide,
            face_antispoof_wide_sha256=d,
        )
        face_engine.initialize(cfg)
        if not face_engine.available(cfg):
            raise SystemExit("Face engine did not start (model digest?)")
        _, detector, recognizer, _, _ = face_engine._engine(cfg)
        # Two halves by person: limits are chosen on one and reported on the other.
        halves = ([], [])
        people = {}
        for person, data in lfw(args.images, directory):
            halves[people.setdefault(person, len(people) % 2)].append((person, data))
        tuning = matching(detector, recognizer, halves[0])
        limits = choose(attempts(cfg, detector, tuning, args.faces))
        print(
            f"\nchosen on half A: mean {limits[0]}, frame {limits[1]}, model {limits[2]}"
        )
        print("\nHALF B")
        report = matching(detector, recognizer, halves[1])
        results = attempts(cfg, detector, report, args.faces)
        for label, used in (
            ("chosen", limits),
            (
                "defaults",
                (
                    face_engine.MIN_LIVE,
                    face_engine.MIN_LIVE_FRAME,
                    face_engine.MIN_LIVE_MODEL,
                ),
            ),
        ):
            print(f"\npassed on half B, limits {label} {used}: before / after")
            for name, (old, new, total) in rates(results, used).items():
                print(f"{name:<42} {old:>3}/{total}  {new:>3}/{total}")
        for name in ROWS:
            for version in ("before", "after"):
                errors = [m["error"] for m in results[name, version] if "error" in m]
                if errors:
                    print(name, version, {e: errors.count(e) for e in set(errors)})
        live_on_real(cfg, detector, report[:200], limits)


if __name__ == "__main__":
    main()
