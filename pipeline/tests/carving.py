"""Carve a known shape from drawn silhouettes and check the finished GLB.

Needs the packages in requirements.txt, but no Docker, COLMAP or mask model.
Pass full, partial or plane to run one case.
"""

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import geometry
from capture import describe, pick_views
from export import export_model, read_glb
from texture import bake

WIDTH, HEIGHT, FOCAL = 480, 640, 620
TOLERANCE = .07


def ring(radius, z, count=40):
    angle = np.linspace(0, 2 * np.pi, count, endpoint=False)
    return np.column_stack([radius * np.cos(angle), radius * np.sin(angle), np.full(count, z)])


# Convex parts standing on z=0: a box, a neck and a thin rod, each with its colour.
PARTS = [
    (np.array([(x, y, z) for x in (-.5, .5) for y in (-.25, .25) for z in (0, .9)]), (40, 60, 200)),
    (np.vstack([ring(.18, .85), ring(.18, 1.2)]), (60, 180, 60)),
    (np.vstack([ring(.035, 1.15) + (.05, 0, 0), ring(.035, 1.8) + (.05, 0, 0)]), (200, 120, 40)),
]


def ideal_hull(points, views, masks, tolerance):
    """Exact carving that lets the same share of views disagree. Silhouettes
    cannot show a flat top seen from above, so the true shape is smaller."""
    outside, seen = np.zeros(len(points)), np.zeros(len(points))
    for i, mask in enumerate(masks):
        pixel, _ = views.project(i, points @ views.world.T + views.shift)
        x, y = np.round(pixel).astype(int).T
        within = (x >= 0) & (x < WIDTH) & (y >= 0) & (y < HEIGHT)
        outside[within] += mask[y[within], x[within]] <= 127
        seen += within
    return (points[:, 2] >= 0) & (outside < tolerance * seen)


def scene(rng, arc=360, count=40):
    # A tilted world: nothing may rely on COLMAP's arbitrary axes being upright.
    world = np.linalg.qr(rng.normal(size=(3, 3)))[0]
    world *= np.sign(np.linalg.det(world))
    shift = np.array([3., -2., 5.])
    names, rotations, eyes, matrices, photos = [], [], [], [], []
    for i in range(count):
        azimuth, height = np.radians(arc) * i / count, np.radians(25 + 12 * np.sin(i))
        eye = (3.6 + 0.4 * np.sin(2.3 * i)) * np.array(
            [np.cos(azimuth) * np.cos(height), np.sin(azimuth) * np.cos(height), np.sin(height)]) + (0, 0, .8)
        ahead = np.array([0, 0, .8]) - eye
        ahead /= np.linalg.norm(ahead)
        right = np.cross(ahead, (0, 0, 1))
        right /= np.linalg.norm(right)
        rotation = np.array([right, np.cross(ahead, right), ahead]) @ world.T
        eye = world @ eye + shift
        # Two photos are framed so badly that the object is cut off.
        centre = WIDTH / 2 + (190 if i in (5, 20) else 0)
        camera = np.array([[FOCAL, 0, centre], [0, FOCAL, HEIGHT / 2], [0, 0, 1]])
        names.append(f"{i:04}.jpg")
        rotations.append(rotation)
        eyes.append(eye)
        matrices.append(camera @ np.column_stack([rotation, -rotation @ eye]))
    side = rng.uniform(-3, 3, (900, 2))
    side = side[np.abs(side).max(axis=1) > .6]
    ground = np.column_stack([side, rng.normal(0, .004, len(side))])
    clutter = rng.uniform((-3, -3, -.3), (3, 3, 2), (250, 3))
    points = np.vstack([ground, clutter]) @ world.T + shift
    views = geometry.Views(names, np.array(rotations), np.array(eyes), np.array(matrices), points, 0.5)
    masks = []
    for i in range(count):
        photo = np.full((HEIGHT, WIDTH, 3), 230, np.uint8)
        mask = np.zeros((HEIGHT, WIDTH), np.uint8)
        # The thinnest part is highest and never hidden by the others.
        for corners, colour in PARTS:
            pixel, _ = views.project(i, (corners @ world.T + shift).astype(np.float32))
            outline = np.round(cv2.convexHull(pixel) * 16).astype(np.int32)
            cv2.fillConvexPoly(photo, outline, colour, shift=4)
            cv2.fillConvexPoly(mask, outline, 255, cv2.LINE_AA, shift=4)
        # A changing exposure, as phones do.
        photos.append(np.clip(photo * (1 + .25 * np.sin(i)), 0, 255).astype(np.uint8))
        masks.append(mask)
    views.world, views.shift = world, shift
    return views, masks, photos


def build(folder, arc=360, plane=True):
    rng = np.random.default_rng(7)
    views, masks, photos = scene(rng, arc)
    world, shift = views.world, views.shift
    drawn = [mask.copy() for mask in masks]
    for name, photo in zip(views.names, photos):
        cv2.imwrite(str(folder / name), photo, [cv2.IMWRITE_JPEG_QUALITY, 97])
    # One silhouette misses most of the object.
    masks[11][:] = 0
    masks[11][300:340, 220:260] = 255
    centre, up = geometry.estimate_orbit(views)
    assert up @ world[:, 2] > np.cos(np.radians(8)), up @ world[:, 2]
    radius = 1.05
    support = geometry.support_plane(views.points, centre, up, radius) if plane else None
    warnings, changes = [], []
    vertices, faces, frame, used, step = geometry.carve(
        views, masks, centre, up, radius, support, 160, TOLERANCE, warnings)
    assert 11 not in used and len(used) == len(masks) - 1, used
    # A mat gives millimetres, features an arbitrary unit; the detail must be the same.
    millimetres = geometry.build_mesh(150 * vertices, faces, 150 * step, 3000)[1]
    vertices, faces = geometry.build_mesh(vertices, faces, step, 3000)
    assert abs(len(millimetres) - len(faces)) < 30, (len(millimetres), len(faces))
    assert geometry.closed_pieces(vertices, faces) == 1 and len(faces) <= 3000
    scores = geometry.silhouette_scores(
        views.subset(used), [masks[i] for i in used], frame, vertices, faces, warnings)
    atlas, uv, textured = bake(views, folder, masks, used, frame, vertices, faces, 1024)
    path = folder / "model.glb"
    config = SimpleNamespace(atlas=1024, triangles=3000, glb_limit=4 << 20)
    export_model(path, vertices, faces, uv, atlas, config, changes)
    capture = describe(views, [(WIDTH, HEIGHT)] * len(masks), frame, vertices, np.median(scores), "video", 1)
    tilt = np.degrees(np.arccos(min(1, frame[0][:, 2] @ world[:, 2])))
    truth = (vertices @ frame[0].T + frame[1] - shift) @ world
    print(f"arc {arc} plane {plane}: IoU {np.median(scores):.3f}, tilt {tilt:.2f} deg, "
          f"top {truth[:, 2].max():.3f}, base {truth[:, 2].min():.3f}, textured {textured:.2f}, {capture}, {warnings}")
    return path, scores, tilt, truth, capture, warnings, views, drawn, step


def test_full_circle(folder):
    path, scores, tilt, truth, capture, warnings, views, drawn, step = build(folder)
    assert not warnings and tilt < 1 and np.median(scores) > .95
    # The rod survives at full height, and the base sits on the support plane.
    assert abs(truth[:, 2].max() - 1.8) < .04 and abs(truth[:, 2].min()) < .02
    assert capture["arc_deg"] > 340 and not capture["tips"] and 0 < capture["cropped_ratio"] < .2

    xyz, faces, uv, atlas = read_glb(path)
    assert abs(np.ptp(xyz, axis=0).max() - 1) < 1e-5
    triangles = xyz[faces]
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    base = (triangles[..., 1] == 0).all(axis=1)
    footprint = np.linalg.norm(normals[base], axis=1).sum() / 2 * 1.8 ** 2
    assert abs(footprint - .5) < .06 and np.all(normals[base, 1] < 0), footprint

    # The volume may differ from the ideal carving by less than one grid step of skin.
    scale = np.ptp(truth[:, 2])
    volume = np.einsum("ij,ij->", triangles[:, 0], np.cross(triangles[:, 1], triangles[:, 2])) / 6 * scale ** 3
    skin = np.linalg.norm(normals, axis=1).sum() / 2 * scale ** 2 * step
    box = np.array([(-.7, -.5, 0), (.7, .5, 1.95)])
    points = np.random.default_rng(1).uniform(*box, (200_000, 3))
    expected = ideal_hull(points, views, drawn, TOLERANCE).mean() * np.prod(box[1] - box[0])
    print(f"volume {volume:.3f}, ideal {expected:.3f}, one step of skin {skin:.3f}")
    assert abs(volume - expected) < skin

    # Each part keeps its own colour despite the exposure changes.
    centres = triangles.mean(axis=1)[:, 1] * 1.8
    at = (uv[faces].mean(axis=1) * atlas.shape[0]).astype(int)
    colours = atlas[at[:, 1], at[:, 0]].astype(float)
    for (low, high), (_, colour) in zip(((.1, .8), (.95, 1.1), (1.3, 1.7)), PARTS):
        found = np.median(colours[(centres > low) & (centres < high)], axis=0)
        cosine = found @ colour / np.linalg.norm(found) / np.linalg.norm(colour)
        assert cosine > .97, (found, colour)

    picked = pick_views(views, folder, frame_centre(views), 1.05, 12)
    assert len(set(picked)) == 12 and not {5, 20} & set(picked), picked


def frame_centre(views):
    return geometry.estimate_orbit(views)[0]


def test_partial(folder):
    _, _, _, _, capture, *_ = build(folder, arc=170)
    assert capture["arc_deg"] < 200 and "titik awal" in capture["tips"][0]


def test_no_plane(folder):
    _, _, tilt, truth, _, warnings, *_ = build(folder, plane=False)
    assert warnings == [geometry.TILT_WARNING] and tilt < 8 and abs(truth[:, 2].min()) < .12


if __name__ == "__main__":
    tests = {"full": test_full_circle, "partial": test_partial, "plane": test_no_plane}
    for test in [tests[name] for name in sys.argv[1:] or tests]:
        with tempfile.TemporaryDirectory(prefix="abadi3d-carving-") as scratch:
            test(Path(scratch))
    print("ok")
