"""Carve a known shape from drawn silhouettes and check the finished GLB.

Needs the packages in requirements.txt, but no Docker, COLMAP or mask model.
Pass test names to run individual cases.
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
from masks import segment_views
from texture import bake, sample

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


def test_distinct_views(folder):
    rng = np.random.default_rng(7)
    views, _, _ = scene(rng)
    photo = np.full((HEIGHT, WIDTH), 128, np.uint8)
    for i, name in enumerate(views.names):
        image = photo if i else rng.integers(0, 256, photo.shape, np.uint8)
        assert cv2.imwrite(str(folder / name), image)
    centre = frame_centre(views)
    with np.errstate(divide="raise", invalid="raise", over="raise"):
        picked = pick_views(views, folder, centre, .9, 12)
        assert len(picked) == len(set(picked)) == 12 and 0 in picked, picked
        views.eyes[:] = centre + (0, 0, 4)
        picked = pick_views(views, folder, centre, .9, 12)
        assert len(picked) == len(set(picked)) == 12, picked


def frame_centre(views):
    return geometry.estimate_orbit(views)[0]


def test_partial(folder):
    _, _, _, _, capture, *_ = build(folder, arc=170)
    assert capture["arc_deg"] < 200 and "titik awal" in capture["tips"][0]


def test_no_plane(folder):
    _, _, tilt, truth, _, warnings, *_ = build(folder, plane=False)
    assert warnings == [geometry.TILT_WARNING] and tilt < 8 and abs(truth[:, 2].min()) < .12


def test_false_plane(_):
    rng = np.random.default_rng(7)
    views, masks, _ = scene(rng, count=36)
    xy = rng.uniform(-2.6, 2.6, (2500, 2))
    xy = xy[np.abs(xy).max(axis=1) > .8]
    tabletop = np.column_stack([xy, np.full(len(xy), .45)])
    views.points = np.vstack([views.points, tabletop @ views.world.T + views.shift])
    centre, up = geometry.estimate_orbit(views)
    radius = 1.05
    plane = geometry.support_plane(views.points, centre, up, radius)
    assert abs(plane[1] - views.shift @ plane[0] - .45) < .01
    warnings = []
    vertices, faces, frame, used, _ = geometry.carve(
        views, masks, centre, up, radius, plane, 96, TOLERANCE, warnings)
    truth = (vertices @ frame[0].T + frame[1] - views.shift) @ views.world
    assert abs(truth[:, 2].min()) < .12, truth[:, 2].min()
    scores = geometry.silhouette_scores(views.subset(used), [masks[i] for i in used],
                                        frame, vertices, faces, warnings)
    assert np.median(scores) > .92, np.median(scores)
    print(f"false plane: base {truth[:, 2].min():.3f}, IoU {np.median(scores):.3f}")


def test_crop(folder):
    name = "crop.png"
    for left, right, centre, radius, calls in ((100, 300, 200, 40, 3), (0, 200, 80, 110, 1)):
        image = np.zeros((400, 400), np.uint8)
        image[100:300, left:right] = 255
        assert cv2.imwrite(str(folder / name), image)
        rough = np.array([[centre - radius, 200 - radius], [centre + radius, 200 + radius]])
        views = SimpleNamespace(names=[name], project=lambda i, points: (points, None))
        shapes = []

        def segment(crop):
            shapes.append(crop.shape[:2])
            return crop[:, :, 0].copy()

        mask, = segment_views(views, folder, segment, rough)
        assert np.array_equal(mask, image), np.count_nonzero(mask) / np.count_nonzero(image)
        assert len(shapes) == calls, shapes
        if calls == 3:
            assert shapes[-1] == image.shape


def test_texture(folder):
    views, masks, _ = scene(np.random.default_rng(7), count=1)
    vertices = PARTS[0][0].astype(np.float32)
    faces = np.array([[0, 1, 3], [0, 3, 2], [4, 6, 7], [4, 7, 5],
                      [0, 4, 5], [0, 5, 1], [2, 3, 7], [2, 7, 6],
                      [0, 2, 6], [0, 6, 4], [1, 5, 7], [1, 7, 3]])
    middle = vertices[faces[2]].mean(axis=0)
    pixel, _ = views.project(0, (middle[None] @ views.world.T + views.shift).astype(np.float32))
    x, y = np.rint(pixel[0]).astype(int)
    edge = 256
    for clipped in (False, True):
        photo = np.full((HEIGHT, WIDTH, 3), (0, 0, 220), np.uint8)
        mask = np.full((HEIGHT, WIDTH), 255, np.uint8)
        if clipped:
            photo = photo[:, :x - 5]
            photo[:, -1] = (220, 0, 0)
        else:
            cv2.circle(photo, (x, y), 25, (220, 0, 0), -1)
            cv2.circle(mask, (x, y), 25, 0, -1)
        assert cv2.imwrite(str(folder / views.names[0]), photo)
        atlas, uv, _ = bake(views, folder, [mask], [0], (views.world, views.shift), vertices, faces, edge)
        col, row = (uv[2].mean(axis=0) * edge).astype(int)
        assert atlas[row, col, 2] > 180 and atlas[row, col, 0] < 20, (clipped, atlas[row, col])


def test_empty_sample(_):
    for image, channels in ((np.zeros((4, 4), np.uint8), 1), (np.zeros((4, 4, 3), np.uint8), 3)):
        assert sample(image, np.empty((0, 2), np.float32)).shape == (0, channels)


def test_zenith(_):
    views, masks, _ = scene(np.random.default_rng(7), arc=100, count=12)
    centre, up = views.shift + .8 * views.world[:, 2], views.world[:, 2]
    views.eyes[0] = centre + 4 * up
    side_views = views.subset(np.arange(1, len(masks)))
    with np.errstate(divide="raise", invalid="raise"):
        vertices = np.vstack([part for part, _ in PARTS]) - (0, 0, .8)
        details = describe(views, [(WIDTH, HEIGHT)] * len(masks), (views.world, centre), vertices, 1, "video", 1)
        expected = geometry.arc_degrees(side_views, centre, up)
    assert details["arc_deg"] == round(expected, 1), details
    assert details["elevation_max"] == 90 and details["loops"] == .2, details


if __name__ == "__main__":
    tests = {"full": test_full_circle, "partial": test_partial, "plane": test_no_plane, "views": test_distinct_views,
             "false-plane": test_false_plane, "crop": test_crop,
             "texture": test_texture, "empty-sample": test_empty_sample, "zenith": test_zenith}
    for test in [tests[name] for name in sys.argv[1:] or tests]:
        with tempfile.TemporaryDirectory(prefix="abadi3d-carving-") as scratch:
            test(Path(scratch))
    print("ok")
