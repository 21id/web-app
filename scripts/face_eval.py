"""Measure Face ID matching and attack the camera check with the real models.

    .venv/bin/python -m scripts.face_eval [--images 3000] [--faces 40]

Models (OpenCV Zoo YuNet and SFace, about 39 MB) go to a temporary directory
that is removed afterwards. LFW images are streamed into memory and never written
to disk. Nothing here is a real student's photo. The server check is
``face_engine._inspect_frames`` with the production detector and recogniser; only
the Linux tmpfs spool around it is left out.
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

import cv2
import numpy as np

from web21 import face_engine

ZOO = "https://huggingface.co/opencv/{}/resolve/main/{}"
DETECTOR = ("face_detection_yunet", "face_detection_yunet_2023mar.onnx")
RECOGNIZER = ("face_recognition_sface", "face_recognition_sface_2021dec.onnx")
LFW = "https://huggingface.co/datasets/marcelohaps/lfw"
LFW_API = "https://huggingface.co/api/datasets/marcelohaps/lfw/tree/main/train/images/"
THRESHOLDS = (0.30, 0.363, 0.40, 0.45, 0.50, 0.55)
ASKED = ["left", "up", "right", "down"]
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


def lfw(count):
    """The first ``count`` images in alphabetical order, as ``(person, bytes)``."""
    paths = []
    shard = 0
    while len(paths) < count:
        listing = json.loads(fetch(f"{LFW_API}{shard:03d}?limit=1000"))
        paths += sorted(e["path"] for e in listing if e["path"].endswith(".jpg"))
        shard += 1
    paths = paths[:count]
    with ThreadPoolExecutor(12) as pool:
        data = list(pool.map(lambda p: fetch(f"{LFW}/resolve/main/{p}"), paths))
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


def matching(detector, recognizer, images):
    people, vectors, usable = [], [], []
    for person, data in images:
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        face = main_face(detector, image)
        if face is None:
            continue
        vector = recognizer.feature(recognizer.alignCrop(image, face)).flatten()
        people.append(person)
        vectors.append(vector / np.linalg.norm(vector))
        usable.append(image)
    vectors = np.array(vectors, np.float32)
    ids = np.unique(people, return_inverse=True)[1]
    pairs = np.triu_indices(len(ids), 1)
    scores = (vectors @ vectors.T)[pairs]
    same = ids[pairs[0]] == ids[pairs[1]]
    genuine, impostor = scores[same], scores[~same]
    print(
        f"\nMATCHING: {len(images)} images, {len(vectors)} with a face, "
        f"{ids.max() + 1} people, {len(genuine)} genuine and "
        f"{len(impostor)} impostor pairs"
    )
    print("threshold  false-accept        false-reject")
    for t in THRESHOLDS:
        fa = int((impostor >= t).sum())
        fr = int((genuine < t).sum())
        print(
            f"{t:<9}  {fa / len(impostor):.2e} ({fa:>5})  "
            f"{fr / len(genuine):.2%} ({fr})"
        )
    # Distinct images for the attacks, one per person.
    first = {}
    for person, image in zip(people, usable, strict=True):
        first.setdefault(person, image)
    return list(first.values())


class Clip:
    """What ``_inspect_frames`` reads from a decoder."""

    def __init__(self, frames, fourcc="VP80"):
        self.frames = frames
        self.fourcc = float(int.from_bytes(fourcc.encode(), "little"))
        self.index = -1

    def get(self, prop):
        return {
            cv2.CAP_PROP_POS_MSEC: self.index * 160.0,
            cv2.CAP_PROP_FOURCC: self.fourcc,
            cv2.CAP_PROP_FRAME_WIDTH: WIDTH,
            cv2.CAP_PROP_FRAME_HEIGHT: HEIGHT,
        }[prop]

    def grab(self):
        self.index += 1
        return self.index < len(self.frames)

    def retrieve(self):
        return True, self.frames[self.index]


def portrait(image):
    """An LFW picture held in front of a 640x480 camera."""
    canvas = np.full((HEIGHT, WIDTH, 3), 128, np.uint8)
    canvas[20:460, 100:540] = cv2.resize(image, (440, 440))
    return canvas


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
HEAD_MOVES = [
    *({"yaw": s * 28} for s in (1, -1)),
    *({"pitch": s * a} for a in (30, 45) for s in (1, -1)),
    *({"pitch": s * 30, "roll": r} for s in (1, -1) for r in (12, -12)),
]
PHOTO_MOVES = [
    *(
        {axis: s * a}
        for axis, a in (("roll", 22), ("yaw", 45), ("pitch", 45))
        for s in (1, -1)
    ),
    *({"pitch": p, "roll": r} for p in (-55, 55) for r in (30, -30)),
    *({"pitch": 40, "roll": r, "yaw": y} for r in (30, -30) for y in (40, -40)),
]


def turn(render, move, steps=5, hold=3):
    ramp = [
        render(**{k: v * (i + 1) / steps for k, v in move.items()})
        for i in range(steps)
    ]
    return ramp + [ramp[-1]] * hold + ramp[::-2] + [render()]


def segments(detector, render, moves):
    """Per prompt, the move that fills the live ring, as an attacker would pick it."""
    still = [render()] * 6
    found = {}
    for direction in ASKED:
        best = None
        for move in moves:
            attempt = turn(render, move)
            track = face_engine.Track([direction])
            # Recordings are not mirrored, so the sideways sign matters.
            track.state["mirror"] = 1
            for frame in still + attempt:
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


def clip(start, parts, order=ASKED):
    return [start] * 6 + [frame for d in order for frame in parts[d]]


def check(detector, recognizer, frames, asked=ASKED, fourcc="VP80", threshold=0.45):
    """``pass`` or the rejection code of the real server check."""
    cfg = SimpleNamespace(face_threshold=threshold)
    try:
        face_engine._inspect_frames(
            cfg,
            Clip(frames, fourcc),
            detector,
            recognizer,
            face_engine.WEBM_CODECS,
            asked,
        )
    except face_engine.CaptureError as error:
        return error.code
    return "pass"


def reencoded(frames, directory):
    """A recording of the clip played again: lossy VP8 and back through FFmpeg."""
    path = str(Path(directory) / "replay.webm")
    writer = cv2.VideoWriter(
        path, cv2.VideoWriter_fourcc(*"vp80"), 1000 / 160, (WIDTH, HEIGHT)
    )
    if not writer.isOpened():
        raise RuntimeError("This OpenCV build cannot write VP8")
    for frame in frames:
        writer.write(frame)
    writer.release()
    cap = cv2.VideoCapture(path, cv2.CAP_FFMPEG)
    decoded = []
    while True:
        ok, frame = cap.read()
        if not ok:
            cap.release()
            return decoded
        decoded.append(frame)


def attacks(detector, recognizer, images, count, directory):
    subjects = [s for s in (Subject(detector, i) for i in images[: count * 2]) if s.ok]
    subjects = subjects[: count + 1]
    results = {}

    def record(name, outcome):
        results.setdefault(name, []).append(outcome)

    parts = [segments(detector, s.head, HEAD_MOVES) for s in subjects]
    for i, (subject, other) in enumerate(zip(subjects, subjects[1:], strict=False)):

        def run(frames, asked=ASKED):
            return check(detector, recognizer, frames, asked)

        genuine = clip(subject.head(), parts[i])
        record("control: rendered 3D head / mask", run(genuine))
        record("still photo", run([subject.flat] * 80))
        printed = segments(detector, subject.photo, PHOTO_MOVES)
        record("printed photo, tilted and rotated", run(clip(subject.photo(), printed)))
        replay = reencoded(genuine, directory)
        record("replayed recording, same order", run(replay))
        record(
            "replayed recording, another order",
            run(replay, ["down", "left", "up", "right"]),
        )
        record("wrong order", run(clip(subject.head(), parts[i], ASKED[::-1])))
        swapped = {**parts[i], **{d: parts[i + 1][d] for d in ASKED[2:]}}
        record("other face takes over mid-session", run(clip(subject.head(), swapped)))
        both = [
            np.hstack([cv2.resize(a, (320, 480)), cv2.resize(b, (320, 480))])
            for a, b in zip(genuine, clip(other.head(), parts[i + 1]), strict=True)
        ]
        record("two faces", run(both))
    print(f"\nLIVENESS: {len(subjects) - 1} faces, threshold 0.45, order {ASKED}")
    for name, outcomes in results.items():
        rejected = {o: outcomes.count(o) for o in sorted(set(outcomes)) if o != "pass"}
        print(
            f"{name:<40} passed {outcomes.count('pass'):>3}/{len(outcomes)}  {rejected}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--images", type=int, default=3000, help="LFW images to stream")
    parser.add_argument("--faces", type=int, default=40, help="faces per attack")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        paths = []
        for repo, name in (DETECTOR, RECOGNIZER):
            data = fetch(ZOO.format(repo, name))
            path = Path(directory) / name
            path.write_bytes(data)
            paths.append(str(path))
            print(f"{name} sha256 {hashlib.sha256(data).hexdigest()}")
        detector = cv2.FaceDetectorYN.create(paths[0], "", (320, 320), 0.85, 0.3, 5000)
        recognizer = cv2.FaceRecognizerSF.create(paths[1], "")
        images = matching(detector, recognizer, lfw(args.images))
        attacks(detector, recognizer, images, args.faces, directory)


if __name__ == "__main__":
    main()
