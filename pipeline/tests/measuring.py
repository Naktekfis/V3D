"""Measure known objects reconstructed from photographs of printed A4 mats."""

import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import carve_shape, configure, size_mm, volume_ml

import cv2
import numpy as np

import geometry
import mat
from make_mat import page_of
from masks import locate
from scipy.spatial import ConvexHull, HalfspaceIntersection
from tracking import BEND, DENSITY, sheet

MATS = ("a4-a-tengah-kosong", "a4-b-tag-rapat")
OBJECTS = {
    "box": ((70, 30, 110), 231.0, [(35, 15, 0, 110)]),
    "cylinder": ((70, 70, 120), np.pi * 35**2 * 120 / 1000, [(35, None, 0, 120)]),
    "bottle": ((60, 60, 170), np.pi * (30**2 * 130 + 13**2 * 40) / 1000,
               [(30, None, 0, 130), (13, None, 130, 170)]),
}


def silhouette(eye, rays, parts):
    x, y, z = eye
    dx, dy, dz = rays.T
    mask = np.zeros(len(rays), bool)
    with np.errstate(divide="ignore", invalid="ignore"):
        for width, depth, bottom, top in parts:
            z1, z2 = (bottom - z) / dz, (top - z) / dz
            near, far = np.minimum(z1, z2), np.maximum(z1, z2)
            if depth is None:
                a, b = dx**2 + dy**2, x * dx + y * dy
                det = b**2 - a * (x**2 + y**2 - width**2)
                reach = np.sqrt(np.maximum(det, 0))
                near = np.maximum(near, (-b - reach) / a)
                far = np.minimum(far, (-b + reach) / a)
                mask |= (det >= 0) & (far >= np.maximum(0, near))
            else:
                x1, x2 = (-width - x) / dx, (width - x) / dx
                y1, y2 = (-depth - y) / dy, (depth - y) / dy
                near = np.maximum.reduce([near, np.minimum(x1, x2), np.minimum(y1, y2)])
                far = np.minimum.reduce([far, np.maximum(x1, x2), np.maximum(y1, y2)])
                mask |= far >= np.maximum(0, near)
    return mask


def phone(i, count, centre, height):
    loop = count // 2
    turn = 2 * np.pi * (i + (0.5 if i >= loop else 0)) / loop + 0.17
    elevation = np.radians((25 if i < loop else 50) + 2 * np.sin(i))
    eye = np.r_[centre, height / 2] + (550 + 100 * np.sin(1.3 * i)) * np.array(
        [np.cos(turn) * np.cos(elevation), np.sin(turn) * np.cos(elevation), np.sin(elevation)])
    ahead = np.r_[centre, height / 2] - eye
    ahead /= np.linalg.norm(ahead)
    right = np.cross(ahead, mat.UP)
    right /= np.linalg.norm(right)
    return eye, np.array([right, np.cross(ahead, right), ahead])


def render(work, name, settings, height, parts):
    width, tall = round(settings.edge * 9 / 16), settings.edge
    size = width, tall
    camera = np.array([[0.75 * tall, 0, (width - 1) / 2], [0, 0.75 * tall, (tall - 1) / 2], [0, 0, 1]])
    page = cv2.GaussianBlur(sheet(name), (0, 0), 1.2)
    centre = np.asarray(page_of(name)) * (0.5, -0.5)
    pixels = np.stack(np.meshgrid(np.arange(width), np.arange(tall)), -1).reshape(-1, 1, 2).astype(np.float32)
    flat = cv2.undistortPoints(pixels, camera, BEND)[:, 0]
    raw_rays = np.column_stack([flat, np.ones(len(flat), np.float32)])
    rng = np.random.default_rng(7)
    # The phone aims at the object centre, so a bounding sphere gives a safe pixel crop.
    sphere = np.linalg.norm([max(part[0] for part in parts), max(part[1] or part[0] for part in parts),
                             height / 2])
    pad = int(np.ceil(1.1 * camera[0, 0] * sphere / (450 - sphere)))
    crop = np.s_[tall // 2 - pad:tall // 2 + pad, width // 2 - pad:width // 2 + pad]
    folder = work / "images"
    folder.mkdir()
    poses = {}
    for i in range(settings.frames):
        filename = f"{i:04}.jpg"
        eye, rotation = poses[filename] = phone(i, settings.frames, centre, height)
        rays = raw_rays @ rotation.astype(np.float32)
        ground = eye[:2].astype(np.float32) - np.float32(eye[2]) * rays[:, :2] / np.minimum(rays[:, 2:], -1e-6)
        spots = (ground * np.float32([DENSITY, -DENSITY]) - 0.5).reshape(tall, width, 2)
        photo = cv2.remap(page, spots, None, cv2.INTER_LINEAR, borderValue=120)
        region = photo[crop]
        hit = silhouette(eye - np.r_[centre, 0], rays.reshape(tall, width, 3)[crop].reshape(-1, 3), parts)
        region[hit.reshape(region.shape)] = 60
        photo = np.clip(photo * 0.8 + rng.normal(10, 3, photo.shape), 0, 255).astype(np.uint8)
        assert cv2.imwrite(str(folder / filename), photo)
    calibrate, calibration = mat.calibrate, []

    def record(*args):
        result = calibrate(*args)
        if result is not None:
            calibration.extend(result)
        return result

    with patch.object(mat, "calibrate", record):
        result = mat.mat_poses(work, settings.frames)
    assert result is not None, name
    views, images, detected = result
    assert detected == name and len(views.names) == settings.frames, (detected, len(views.names))
    fitted, bend = calibration
    flat, _ = cv2.getOptimalNewCameraMatrix(fitted, bend, size, 0)
    map_x, map_y = cv2.initUndistortRectifyMap(fitted, bend, None, flat, size, cv2.CV_32FC1)
    raw_pixels = np.stack([map_x[crop], map_y[crop]], -1).reshape(-1, 1, 2)
    xy = cv2.undistortPoints(raw_pixels, camera, BEND)[:, 0]
    rays = np.column_stack([xy, np.ones(len(xy), np.float32)])
    masks = []
    for filename in views.names:
        eye, rotation = poses[filename]
        hit = silhouette(eye - np.r_[centre, 0], rays @ rotation.astype(np.float32), parts)
        mask = np.zeros((tall, width), np.uint8)
        mask[crop] = hit.reshape(mask[crop].shape) * 255
        masks.append(mask)
    return views, images, masks


def ideal_convex_hull(sides, count, box):
    """Intersect the silhouette cones in continuous space with no camera or pixel error."""
    length, width, height = sides
    if box:
        footprint = np.array([(x, y) for x in (-length / 2, length / 2) for y in (-width / 2, width / 2)])
    else:
        # A 48-sided inscribed circle is within 0.1 mm of the cylinder; more sides are too close for Qhull.
        angle = np.linspace(0, 2 * np.pi, 48, endpoint=False)
        footprint = length / 2 * np.column_stack([np.cos(angle), np.sin(angle)])
    points = np.vstack([np.column_stack([footprint, np.full(len(footprint), z)]) for z in (0, height)])
    centre = np.array([0., 0., height / 2])
    planes = [np.array([[0, 0, -1, 0]])]
    for i in range(count):
        eye, rotation = phone(i, count, np.zeros(2), height)
        rays = points - eye
        projected = rays @ rotation.T
        contour = cv2.convexHull(np.float32(projected[:, :2] / projected[:, 2:]), returnPoints=False).ravel()
        border = rays[contour]
        normal = np.cross(border, np.roll(border, -1, axis=0))
        normal *= np.sign(normal @ (eye - centre))[:, None]
        normal /= np.linalg.norm(normal, axis=1, keepdims=True)
        planes.append(np.column_stack([normal, -normal @ eye]))
    vertices = HalfspaceIntersection(np.vstack(planes), centre).intersections
    return np.asarray(size_mm(vertices)), ConvexHull(vertices).volume / 1000


def test_sides():
    """A tube on a round cap: the box of least area stands at 45 degrees and hides the wide flat end."""
    around = np.linspace(0, 2 * np.pi, 90, endpoint=False)
    cap = 25.5 * np.column_stack([np.cos(around), np.sin(around)])
    seam = np.array([(x, y) for x in (-34, 34) for y in (-1, 1)])
    box = np.array([(x, y) for x in (-35, 35) for y in (-15, 15)])
    rng = np.random.default_rng(3)
    for footprint, sides in ((np.vstack([cap, seam]), (68, 51)), (box, (70, 30)), (cap, (51, 51))):
        for degrees in range(0, 180, 7):
            c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
            turned = footprint @ [[c, s], [-s, c]] + rng.normal(0, 0.1, footprint.shape)
            measured = size_mm(np.column_stack([turned, np.linspace(0, 132, len(turned))]))
            assert np.abs(np.subtract(measured, (*sides, 132))).max() < 1.2, (measured, sides, degrees)


def test_object(preset, name, obj):
    settings = configure(preset)
    cv2.setNumThreads(1)
    sides, truth, parts = OBJECTS[obj]
    with tempfile.TemporaryDirectory(prefix="vt3d-measuring-") as scratch:
        views, images, masks = render(Path(scratch), name, settings, sides[2], parts)
        aim, up = geometry.estimate_orbit(views)
        by_path = dict(zip((str(images / filename) for filename in views.names), masks))
        with patch("masks.cv2.imread", side_effect=by_path.__getitem__):
            aim, radius, _ = locate(views, images, lambda mask: mask, aim)
        # Two photos whose mask lost the top of the object must be left out, not shorten it.
        hurt = [mask.copy() for mask in masks]
        for mask in hurt[3::settings.frames // 2]:
            rows = np.flatnonzero(mask.any(axis=1))
            mask[:rows[0] + len(rows) // 8] = 0
        shapes = []
        for silhouettes, bad in ((masks, 0), (hurt, 2)):
            vertices, faces, _, used = carve_shape(views, silhouettes, aim, up, radius, settings, name, [])
            shapes.append((np.asarray(size_mm(vertices)), volume_ml(vertices, faces)))
            assert len(used) == settings.frames - bad and geometry.closed_pieces(vertices, faces) == 1
    ideal, ideal_volume = ideal_convex_hull(sides, settings.frames, obj == "box") if obj != "bottle" else (sides, truth)
    ideal = np.asarray(ideal)
    # A flat top seen only from above keeps a low cone that no silhouette can remove.
    limits = np.maximum(0.05 * np.asarray(sides), 3)
    ceiling = np.maximum(ideal, sides) + limits
    for label, (measured, volume) in zip(("clean", "two bad masks"), shapes):
        print(f"{preset} {name} {obj}, {label}: {measured.tolist()} mm, {volume:.1f} mL ({100 * (volume / truth - 1):+.1f}%), "
              f"ideal {ideal.tolist()} mm / {ideal_volume:.1f} mL", flush=True)
        assert ((measured >= sides - limits) & (measured <= ceiling)).all(), (measured, sides, ideal)
        assert abs(volume - truth) <= 0.1 * truth, (volume, truth)


if __name__ == "__main__":
    test_sides()
    cases = [(preset, name, obj) for preset, names in (("preview", MATS), ("fast", MATS[1:]))
             for name in names for obj in sys.argv[1:] or OBJECTS]
    with ProcessPoolExecutor(max_workers=min(6, len(cases))) as workers:
        futures = [workers.submit(test_object, *case) for case in cases]
        for future in futures:
            future.result()
    print("ok")
