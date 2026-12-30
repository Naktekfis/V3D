"""Photograph every printed mat with a known camera and check the poses found.

Pass mat names to run only those. Needs no Docker, COLMAP or real footage.
"""

import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mat
from mat import MATS, find_tags, mat_poses
from make_mat import FAMILY, PAGE, SQUARES

SIZE, FOCAL, BEND, DENSITY = (720, 1280), 1050.0, np.array([0.06, 0, 0, 0, 0]), 5
CAMERA = np.array([[FOCAL, 0, 359.5], [0, FOCAL, 639.5], [0, 0, 1]])
COUNT = 24


def sheet(name):
    page = np.full([round(side * DENSITY) for side in PAGE[::-1]], 255, np.uint8)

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


def photograph(page, i, rng):
    turn, height = 2 * np.pi * i / COUNT, np.radians(38 + 14 * np.sin(1.7 * i))
    middle = np.array([PAGE[0] / 2, -PAGE[1] / 2, 30])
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
    photo = cv2.remap(cv2.GaussianBlur(page, (0, 0), 1.2), spot, None, cv2.INTER_LINEAR, borderValue=120)
    cv2.circle(photo, (360, 600), 130, 60, -1)
    photo = np.clip(photo * 0.8 + rng.normal(10, 3, photo.shape), 0, 255).astype(np.uint8)
    return photo, eye


def test_mat(name):
    rng, page = np.random.default_rng(3), sheet(name)
    with tempfile.TemporaryDirectory(prefix="abadi3d-mat-") as scratch:
        work = Path(scratch)
        (work / "images").mkdir()
        eyes = {}
        for i in range(COUNT):
            photo, eyes[f"{i:04}.jpg"] = photograph(page, i, rng)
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


def test_no_mat():
    with tempfile.TemporaryDirectory(prefix="abadi3d-mat-") as scratch:
        work = Path(scratch)
        (work / "images").mkdir()
        page = np.random.default_rng(1).integers(0, 255, (1485, 2100), np.uint8)
        for i in range(COUNT):
            cv2.imwrite(str(work / "images" / f"{i:04}.jpg"), photograph(page, i, np.random.default_rng(i))[0])
        assert mat_poses(work, COUNT) is None


if __name__ == "__main__":
    for name in sys.argv[1:] or MATS:
        test_mat(name)
    test_no_mat()
    print("ok")
