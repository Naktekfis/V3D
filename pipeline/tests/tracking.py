"""Photograph every printed mat with a known camera and check the poses found.

Pass mat names to run only those. Needs no Docker, COLMAP or real footage.
"""

import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mat
import poses
from frames import CaptureError
from mat import MATS, find_tags, mat_poses
from art import art_files
from make_mat import FAMILY, PAGE, SQUARES, page_of
from printed import trust_print

SIZE, FOCAL, BEND, DENSITY = (720, 1280), 1050.0, np.array([0.06, 0, 0, 0, 0]), 5
CAMERA = np.array([[FOCAL, 0, 359.5], [0, FOCAL, 639.5], [0, 0, 1]])
COUNT = 24


def sheet(name):
    page = np.full([round(side * DENSITY) for side in page_of(name)[::-1]], 255, np.uint8)

    def put(x, y, side, picture):
        n = round(side * DENSITY)
        x, y = round(x * DENSITY), round(y * DENSITY)
        page[y:y + n, x:x + n] = cv2.resize(picture, (n, n), interpolation=cv2.INTER_NEAREST)

    for x, y in SQUARES if name.startswith("c") else ():
        put(x, y, 40, np.zeros((8, 8), np.uint8))
    for tag, (x, y, side) in MATS[name].items():
        put(x, y, side, cv2.aruco.generateImageMarker(FAMILY, tag, 8))
    # A tag no mat owns, printed where it would ruin the poses if it were used.
    put(2, 240, 16, cv2.aruco.generateImageMarker(FAMILY, 580, 8))
    return page


def photograph(page, i, rng, size=PAGE):
    turn, height = 2 * np.pi * i / COUNT, np.radians(38 + 14 * np.sin(1.7 * i))
    middle = np.array([size[0] / 2, -size[1] / 2, 30])
    eye = middle + (430 + 60 * np.sin(i)) * np.array(
        [np.cos(turn) * np.cos(height), np.sin(turn) * np.cos(height), np.sin(height)])
    ahead = (middle - eye) / np.linalg.norm(middle - eye)
    right = np.cross(ahead, (0, 0, 1))
    right /= np.linalg.norm(right)
    rotation = np.array([right, np.cross(ahead, right), ahead])
    grid = np.stack(np.meshgrid(np.arange(SIZE[0]), np.arange(SIZE[1])), -1).reshape(-1, 1, 2).astype(np.float64)
    flat = cv2.undistortPoints(grid, CAMERA, BEND)[:, 0]
    rays = np.column_stack([flat, np.ones(len(flat))]) @ rotation
    ground = eye + rays * (-eye[2] / rays[:, 2:])
    ground[rays[:, 2] >= 0] = -1e6
    # Texel k covers k to k + 1, so its centre lies half a texel further.
    spot = (ground[:, :2] * (1, -1) * DENSITY - 0.5).reshape(SIZE[1], SIZE[0], 2).astype(np.float32)
    photo = cv2.remap(cv2.GaussianBlur(page, (0, 0), 1.2), spot, None, cv2.INTER_LINEAR, borderValue=(120, 120, 120))
    cv2.circle(photo, (360, 600), 130, (60, 60, 60), -1)
    photo = np.clip(photo * 0.8 + rng.normal(10, 3, photo.shape), 0, 255).astype(np.uint8)
    return photo, eye


def test_mat(name):
    rng, page = np.random.default_rng(3), sheet(name)
    with tempfile.TemporaryDirectory(prefix="vt3d-mat-") as scratch:
        work = Path(scratch)
        (work / "images").mkdir()
        eyes = {}
        for i in range(COUNT):
            photo, eyes[f"{i:04}.jpg"] = photograph(page, i, rng, page_of(name))
            cv2.imwrite(str(work / "images" / f"{i:04}.jpg"), photo)
        # Keep the undistorted photos as they were before the prints are painted over.
        (work / "printed").mkdir()
        erase, before = mat.erase_prints, []

        def record(photo, *rest):
            before.append(photo.copy())
            erase(photo, *rest)

        mat.erase_prints = record
        views, images, found = mat_poses(work, COUNT)
        mat.erase_prints = erase
        for photo_name, photo in zip(views.names, before):
            cv2.imwrite(str(work / "printed" / photo_name), photo)
        assert found == name and len(views.names) == COUNT == len(list(images.iterdir()))
        off = np.linalg.norm(views.eyes - [eyes[n] for n in views.names], axis=1)
        assert off.max() < 4 and views.error < 0.5, (off, views.error)
        # The undistorted photos show the tags where the views say they are.
        _, again = find_tags(sorted((work / "printed").iterdir()))
        shift = np.concatenate([views.project(i, again[work / "printed" / n][0])[0] - again[work / "printed" / n][1]
                                for i, n in enumerate(views.names)])
        assert np.abs(np.median(shift, axis=0)).max() < 0.15 and np.median(np.abs(shift)) < 0.4, shift
        # Free tags are gone, while the disc that stands for the object is untouched.
        left = sum(len(corners) for corners, _ in find_tags(sorted(images.iterdir()))[1].values())
        assert left < 0.2 * sum(len(corners) for corners, _ in again.values()), left
        for photo_name, photo in zip(views.names, before):
            clean = cv2.imread(str(images / photo_name))
            assert np.abs(clean[520:680, 280:440].astype(int) - photo[520:680, 280:440]).max() < 40
        print(f"{name}: camera off by {np.median(off):.2f} mm, at most {off.max():.2f}, "
              f"error {views.error:.2f} px")


def test_art(name):
    """The illustrated mat from a dull printer under a yellow lamp, with a dark object on it."""
    page = cv2.imread(str(art_files()[name])).astype(np.float32) / 255
    page = (0.8 * page + 0.2 * page.mean(axis=2, keepdims=True)) ** 0.8 * 0.85 + 0.15
    page = np.uint8(255 * page * (0.72, 0.9, 1))
    rng = np.random.default_rng(3)
    with tempfile.TemporaryDirectory(prefix="vt3d-mat-") as scratch:
        work = Path(scratch)
        (work / "images").mkdir()
        eyes = {}
        for i in range(COUNT):
            photo, eyes[f"{i:04}.jpg"] = photograph(page, i, rng, page_of(name))
            cv2.imwrite(str(work / "images" / f"{i:04}.jpg"), photo)
        views, images, found = mat_poses(work, COUNT)
        assert found == name and len(views.names) == COUNT
        off = np.linalg.norm(views.eyes - [eyes[n] for n in views.names], axis=1)
        assert off.max() < 4 and views.error < 0.6, (off, views.error)
        discs, spoiled = [], []
        for photo_name in views.names:
            grey = cv2.cvtColor(cv2.imread(str(images / photo_name)), cv2.COLOR_BGR2GRAY)
            around, _ = cv2.findContours(np.uint8(cv2.medianBlur(grey, 9) < 80) * 255, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            disc = cv2.drawContours(np.zeros(grey.shape, np.uint8), [max(around, key=cv2.contourArea)], -1, 255, -1)
            # A segmentation that lost the bottom of the object and took some print beside it.
            wrong = disc.copy()
            wrong[660:] = 0
            # Only on the mat; nothing is known about the table around it.
            corners = np.array([(0, 0, 0), (210, 0, 0), (210, -297, 0), (0, -297, 0)], np.float32)
            table = cv2.fillConvexPoly(np.ones(grey.shape, np.uint8), np.int32(views.project(len(discs), corners)[0]), 0)
            wrong[560:640, 470:600] = np.where(table[560:640, 470:600], 0, 255)
            discs.append(disc > 127)
            spoiled.append(wrong)
        fixed = trust_print(spoiled, views, work / "known", np.array([105., -148.5, 0]))
        before, after = ([((m > 127) & d).sum() / ((m > 127) | d).sum() for m, d in zip(masks, discs)]
                         for masks in (spoiled, fixed))
        print(f"{name}: camera off by {np.median(off):.2f} mm, at most {off.max():.2f}, error {views.error:.2f} px, "
              f"outline {np.median(before):.3f} -> {np.median(after):.3f}, worst {min(after):.3f}")
        assert np.median(after) > 0.95 and min(after) > 0.9, after


def test_no_mat():
    with tempfile.TemporaryDirectory(prefix="vt3d-mat-") as scratch:
        work = Path(scratch)
        (work / "images").mkdir()
        page = np.random.default_rng(1).integers(0, 255, (1485, 2100), np.uint8)
        for i in range(COUNT):
            cv2.imwrite(str(work / "images" / f"{i:04}.jpg"), photograph(page, i, np.random.default_rng(i))[0])
        assert mat_poses(work, COUNT) is None


def test_empty_features():
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE images (image_id INTEGER, name TEXT);
            CREATE TABLE keypoints (image_id INTEGER, rows INTEGER, cols INTEGER, data BLOB);
            CREATE TABLE descriptors (image_id INTEGER, rows INTEGER, data BLOB);
            INSERT INTO images VALUES (1, 'empty.jpg'), (2, 'usable.jpg');
            INSERT INTO keypoints VALUES (1, 0, 6, NULL);
            INSERT INTO descriptors VALUES (1, 0, NULL);
        """)
        keypoint = np.array([0, 0, 1, 0, 0, 1], np.float32)
        db.execute("INSERT INTO keypoints VALUES (2, 1, 6, ?)", (keypoint.tobytes(),))
        db.execute("INSERT INTO descriptors VALUES (2, 1, ?)", (bytes([1] * 128),))
        with patch.object(poses.sqlite3, "connect", return_value=db), patch.object(poses, "command") as command:
            (name, descriptors), = poses.strongest_features(Path("features.sqlite"))
            assert name == "usable.jpg" and descriptors.shape == (1, 128)
            assert np.isclose(np.linalg.norm(descriptors), 1)
            db.execute("DELETE FROM descriptors WHERE image_id = 2")
            try:
                poses.solve_poses(Path("."), "video", 8, SimpleNamespace(threads=1, edge=640, features=100))
            except CaptureError as exc:
                assert exc.code == "no_poses", exc
            else:
                raise AssertionError("Expected no_poses for an empty feature set")
            assert command.call_count == 1


def test_likely_pairs():
    def reference(features, ordered, partners):
        count = len(features)
        alike = np.zeros((count, count), int)
        for i in range(count):
            for j in range(i + 1, count):
                if min(len(features[i]), len(features[j])) < 2:
                    continue
                scores = features[i] @ features[j].T
                match = scores.argmax(axis=1)
                second = np.partition(scores, -2, axis=1)[:, -2]
                mutual = scores.argmax(axis=0)[match] == np.arange(len(match))
                distance = np.sqrt(np.maximum(0, 2 - 2 * scores.max(axis=1)))
                good = mutual & (distance < 0.85 * np.sqrt(np.maximum(0, 2 - 2 * second)))
                alike[i, j] = alike[j, i] = good.sum()
        pairs = set()
        for i in range(count):
            best = [j for j in np.argsort(-alike[i], kind="stable")[:partners] if alike[i, j] >= 4]
            near = range(i + 1, min(i + 4, count)) if ordered else ()
            pairs.update((min(i, int(j)), max(i, int(j))) for j in [*best, *near] if j != i)
        return sorted(pairs)

    rng = np.random.default_rng(7)
    groups = rng.normal(size=(4, 24, 128)).astype(np.float32)
    features = []
    for i in range(12):
        values = groups[i % 4] + rng.normal(0, .05, (24, 128)).astype(np.float32)
        if i % 3 == 0:
            values[1:4] = values[0]
        features.append(values / np.linalg.norm(values, axis=1, keepdims=True))
    features.extend([features[0][:0], features[0][:1], features[0]])
    for ordered in (False, True):
        for partners in (1, 8):
            expected = reference(features, ordered, partners)
            assert (0, 4) in expected
            assert all(poses.likely_pairs(features, ordered, partners, threads) == expected for threads in (1, 4))
            with patch.object(np, "partition", side_effect=AssertionError("Partitioned all score rows")):
                assert poses.likely_pairs(features, ordered, partners) == expected


if __name__ == "__main__":
    cases = sys.argv[1:]
    if not cases or "empty-features" in cases:
        test_empty_features()
    if not cases or "pairs" in cases:
        test_likely_pairs()
    for name in cases or [*MATS, *art_files()]:
        if name not in ("empty-features", "pairs"):
            (test_art if name in art_files() else test_mat)(name)
    if not cases:
        test_no_mat()
    print("ok")
