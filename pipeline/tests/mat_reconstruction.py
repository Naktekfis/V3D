"""Synthetic printed-mat regressions without a model or network."""

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geometry import Views, silhouette_scores
from masks import locate, segment_views
from pipeline import carve_shape, configure
from printed import OBJECT, locate_on_print


def scene(points, count=24):
    aim = np.array([105, -148.5, 27])
    eyes, rotations, matrices = [], [], []
    camera = np.array([[420, 0, 240.5], [0, 420, 240.5], [0, 0, 1]])
    elevation = np.radians(30)
    for turn in np.linspace(0.13, 2 * np.pi + 0.13, count, endpoint=False):
        eye = aim + 265 * np.array([np.cos(turn) * np.cos(elevation),
                                    np.sin(turn) * np.cos(elevation), np.sin(elevation)])
        ahead = (aim - eye) / np.linalg.norm(aim - eye)
        right = np.cross(ahead, [0, 0, 1])
        right /= np.linalg.norm(right)
        rotation = np.array([right, np.cross(ahead, right), ahead])
        eyes.append(eye)
        rotations.append(rotation)
        matrices.append(camera @ np.c_[rotation, -rotation @ eye])
    mat = np.float32([(0, 0, 0), (210, 0, 0), (210, -297, 0), (0, -297, 0)])
    views = Views([f"{i:03}.png" for i in range(count)], np.array(rotations), np.array(eyes),
                  np.array(matrices), mat, 0.0)
    masks = [draw(views, i, np.float32(points + [*aim[:2], 0])) for i in range(count)]
    return views, masks, aim


def draw(views, i, points):
    pixel, _ = views.project(i, points)
    mask = np.zeros((480, 480), np.uint8)
    cv2.fillConvexPoly(mask, np.round(cv2.convexHull(pixel) * 16).astype(np.int32), 255, cv2.LINE_AA, 4)
    return mask


def box():
    return np.array([(x, y, z) for x in (-27, 27) for y in (-27, 27) for z in (0, 54)])


def rings(radii, heights):
    angle = np.linspace(0, 2 * np.pi, 64, endpoint=False)
    return np.vstack([np.column_stack((radius * np.cos(angle), radius * np.sin(angle),
                                       np.full(len(angle), height)))
                      for radius, height in zip(radii, heights)])


def test_top(shapes):
    settings = configure("fast")
    settings.resolution = 112
    angle = np.linspace(0, np.pi / 2, 25)
    cases = {
        "box": (box(), 1.5),
        "dome": (rings(27 * np.cos(angle), 27 + 27 * np.sin(angle)), 2.0),
        "cone": (rings([27, 0], [0, 54]), 1.5),
    }
    for shape in shapes:
        points, limit = cases[shape]
        if shape == "dome":
            points = np.vstack((points, rings([27], [0])))
        views, masks, aim = scene(points)
        vertices, faces, frame, used = carve_shape(views, masks, aim, np.array([0, 0, 1]), 52., settings, True, [])
        fitted = np.ptp(vertices[:, 2])
        scores = silhouette_scores(views.subset(used), [masks[i] for i in used], frame, vertices, faces, [])
        print(f"{shape} {fitted:.2f} mm, IoU {np.median(scores):.4f}", flush=True)
        assert abs(fitted - 54) < limit, (shape, fitted)
        assert np.median(scores) > 0.96


def test_crop():
    views, masks, aim = scene(box(), 8)
    with tempfile.TemporaryDirectory(prefix="v3d-print-crop-") as scratch:
        root = Path(scratch)
        for i, (name, mask) in enumerate(zip(views.names, masks)):
            mat = draw(views, i, views.points)
            photo = np.where(mask > 127, 110, np.where(mat > 127, 240, 30)).astype(np.uint8)
            cv2.imwrite(str(root / name), photo)
        labels = [np.uint8(mask > 127) * OBJECT for mask in masks]

        def segment(crop):
            grey = crop[..., 0]
            return np.uint8((grey == 110) if max(grey.shape) < 200 else (grey > 100)) * 255

        centre, _, old = locate(views, root, segment, aim)
        assert centre[2] < 0
        with patch("printed.cv2.imread", side_effect=labels):
            _, _, rough = locate_on_print(views, root, aim)
        for cloud, threshold in ((old, 0.6), (rough, 0.96)):
            measured = segment_views(views, root, segment, cloud)
            wanted = np.asarray(masks) > 127
            found = np.asarray(measured) > 127
            iou = (wanted & found).sum() / (wanted | found).sum()
            print(f"crop IoU {iou:.4f}", flush=True)
            if cloud is old:
                assert iou < threshold
            else:
                assert iou > threshold


def test_fragmented_crop():
    views, masks, aim = scene(box())
    labels = [np.uint8(mask > 127) * OBJECT for mask in masks]
    for i, label in enumerate(labels):
        rows = np.flatnonzero(label.any(axis=1))
        middle = (rows[0] + rows[-1]) // 2
        if i % 4 == 0:
            label[:middle] = 0
        else:
            label[middle - 5:middle + 5] = 0
    by_name = dict(zip(views.names, labels))
    with patch("printed.cv2.imread", side_effect=lambda name, _: by_name[Path(name).name]):
        crop = locate_on_print(views, Path("."), aim)
    assert crop is not None
    centre, radius, rough = crop
    corners = box() + [*aim[:2], 0]
    assert np.linalg.norm(centre[:2] - aim[:2]) < 10, centre
    assert 45 < radius < 90, radius
    assert np.all(rough.min(axis=0) <= corners.min(axis=0) + 5)
    assert np.all(rough.max(axis=0) >= corners.max(axis=0) - 5)


if __name__ == "__main__":
    requested = sys.argv[1:] or ["crop", "box", "dome", "cone"]
    if "crop" in requested:
        test_crop()
        test_fragmented_crop()
    test_top([case for case in requested if case != "crop"])
    print("ok")
