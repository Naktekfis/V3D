"""Check that parallel carving and segmentation preserve their results."""

import io
import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import patch

os.environ["OPENBLAS_NUM_THREADS"] = os.environ["MKL_NUM_THREADS"] = "1"

import cv2
import numpy as np

from carving import scene
from segmenter import HELPER

import geometry
import masks
import texture


def carve_scene(count=12, resolution=96):
    views, silhouettes, _ = scene(np.random.default_rng(7), count=count)
    args = (views, silhouettes, views.world @ [0, 0, .8] + views.shift,
            views.world[:, 2], 1.05, None, resolution, .07)
    return args


def test_carve():
    args = carve_scene()
    warnings = [], []
    fields = []
    marching_cubes = geometry.marching_cubes

    def capture_field(field, tolerance):
        fields.append(field.copy())
        return marching_cubes(field, tolerance)

    before = cv2.getNumThreads()
    with patch.object(geometry, "marching_cubes", capture_field):
        serial = geometry.carve(*args, warnings[0], threads=1)
        parallel = geometry.carve(*args, warnings[1], threads=4)
    assert cv2.getNumThreads() == before
    for a, b in zip((*serial[:2], *serial[2], *serial[3:], fields[0]),
                    (*parallel[:2], *parallel[2], *parallel[3:], fields[1])):
        assert np.array_equal(a, b)
    assert warnings[0] == warnings[1]


def rod_scene():
    """Two balls joined by a rod about two voxels thick, which sampling only some voxels would miss."""
    views, silhouettes, _ = scene(np.random.default_rng(7), count=24)
    line = np.linspace((-.45, -.3, .6), (.45, .31, 1.05), 400)
    for i, mask in enumerate(silhouettes):
        mask[:] = 0
        pixel, depth = views.project(i, (line @ views.world.T + views.shift).astype(np.float32))
        for (x, y), width in zip(pixel, np.r_[.16, np.full(398, .024), .16] * views.focal(i) / depth):
            cv2.circle(mask, (round(x * 16), round(y * 16)), round(width * 16), 255, -1, cv2.LINE_AA, 4)
    return (views, silhouettes, views.world @ [0, 0, .8] + views.shift, views.world[:, 2], 1.05,
            (views.world[:, 2], views.world[:, 2] @ views.shift), 96, .07)


def every_block(views, i, mask, centres, radius):
    """Bounds that prove nothing, so every voxel gets its own vote."""
    yes = np.ones(len(centres), bool)
    return np.zeros(len(centres)), yes, yes, yes


def striped_scene():
    """A grid that ends inside the object, and a mask with gaps, so blocks deep inside differ from voxel votes."""
    views, silhouettes, _, up, _, plane, _, tolerance = carve_scene(20)
    silhouettes[0][::11] = 0
    return views, silhouettes, views.world @ [0, 0, .4] + views.shift, up, .16, plane, 112, tolerance


def notch_scene():
    """Gaps near the ground that are filled from a layer deep inside the object."""
    views, _, _ = scene(np.random.default_rng(7), count=20)
    views.matrices = np.tile([[20000, 320.5, 0, 32050], [0, 320.5, -20000, 32050], [0, 1, 0, 100.]], (20, 1, 1))
    views.eyes = np.tile([0, -100., 0], (20, 1))
    silhouettes = [np.full((640, 640), 255, np.uint8) for _ in range(20)]
    silhouettes[0][518:526] = silhouettes[0][474] = 0
    for mask in silhouettes[1:5]:
        mask[518:526, 322:380] = 0
    return views, silhouettes, np.zeros(3), np.array([0, 0, 1.]), 1 / 1.15, None, 160, .07


def blur_scene():
    """Votes just above the tolerance beside votes below it, so the blur moves the surface by several voxels."""
    views, _, _ = scene(np.random.default_rng(7), count=25)
    focal = 60000 / (134 / 63 / 160)
    views.matrices = np.tile([[focal, 640.5, 0, 6405000], [0, 640.5, -focal, 6405000], [0, 1, 0, 10000.]], (25, 1, 1))
    views.eyes = np.tile([0, -10000., 0], (25, 1))
    silhouettes = [np.full((1280, 1280), 255, np.uint8) for _ in range(25)]
    for mask in silhouettes[:2]:
        mask[:, 967:] = 26
    for mask in silhouettes[2:4]:
        mask[:, 997:] = 0
    return views, silhouettes, np.zeros(3), np.array([0, 0, 1.]), 1 / 1.15, None, 160, .07


def test_blocks():
    for make in (carve_scene, rod_scene, striped_scene, notch_scene, blur_scene):
        args = make()
        fields, meshes = [], []
        marching_cubes = geometry.marching_cubes

        def capture_field(field, tolerance):
            fields.append(field < tolerance)
            return marching_cubes(field, tolerance)

        with patch.object(geometry, "marching_cubes", capture_field):
            meshes.append(geometry.carve(*args, []))
            with patch.object(geometry, "block_votes", every_block):
                meshes.append(geometry.carve(*args, []))
        assert np.array_equal(*fields), (fields[0] != fields[1]).sum()
        (vertices, faces, _, _, step), (expected, same, _, _, _) = meshes
        assert np.array_equal(faces, same)
        assert np.abs(vertices - expected).max() < .01 * step, np.abs(vertices - expected).max() / step
        assert make is not rod_scene or np.ptp(vertices, axis=0).max() > 1, "the rod no longer joins the balls"


def test_block_bounds():
    """Votes of points in a block stay within its bounds, also far off axis and close to the camera."""
    rng = np.random.default_rng(7)
    matrix = np.array([[200, 0, 600, 0], [0, 260, 300, 0], [0, 0, 1, 0]], float)
    views = geometry.Views.__new__(geometry.Views)
    mask = np.zeros((600, 1200), np.uint8)
    for x, y, r in rng.uniform((0, 0, 5), (1200, 600, 200), (12, 3)):
        cv2.circle(mask, (int(x), int(y)), int(r), 255, -1)
    mask[:, 1184:] = 0
    far = np.vstack([[[285, 0, 100]], rng.uniform((-300, -150, -5), (300, 150, 120), (3000, 3))])
    near = rng.uniform((-30, -15, 6), (30, 15, 20), (3000, 3))
    offsets = np.vstack([np.argwhere(np.ones((2, 2, 2))) * 5 - 2.5, rng.uniform(-2.5, 2.5, (40, 3))])
    tight = 0
    for scale, centres in ((1, far), (10, far), (1, near), (10, near)):
        views.matrices = scale * matrix[None]
        least, most, sure, maybe = geometry.block_votes(views, 0, mask, centres.astype(np.float32), 2.5 * np.sqrt(3))
        for offset in offsets:
            vote, seen = geometry.outside_votes(views, 0, mask, (centres + offset).astype(np.float32))
            assert (vote >= least).all() and (vote <= most).all() and seen[sure].all() and not seen[~maybe].any()
        tight += (least[sure] == most[sure]).sum()
    assert tight > 100, "no bound is tight, so this proves nothing"


def test_bake(folder):
    views, silhouettes, photos = scene(np.random.default_rng(7), count=12)
    for name, photo in zip(views.names, photos):
        cv2.imwrite(str(folder / name), photo)
    vertices, faces, frame, used, step = geometry.carve(
        views, silhouettes, views.world @ [0, 0, .8] + views.shift, views.world[:, 2], 1.05, None, 64, .07, [])
    vertices, faces = geometry.build_mesh(vertices, faces, step, 1500)
    one, four = (texture.bake(views, folder, silhouettes, used, frame, vertices, faces, 256, threads)
                 for threads in (1, 4))
    assert np.array_equal(one[0], four[0]) and np.array_equal(one[1], four[1]) and one[2] == four[2]


def old_outside_votes(views, mask, points):
    size = mask.shape[1], mask.shape[0]
    pixel, depth = views.project(0, points)
    band = 0.02 * max(size)
    left, right = (band * bool(np.any(line > 127)) for line in (mask[:, 0], mask[:, -1]))
    top, bottom = (band * bool(np.any(line > 127)) for line in (mask[0], mask[-1]))
    seen = ((pixel > (left, top)) & (pixel < (size[0] - 1 - right, size[1] - 1 - bottom))).all(axis=1) & (depth > 0)
    maps = np.pad(pixel, ((0, -len(pixel) % 1024), (0, 0))).reshape(-1, 1024, 2).astype(np.float32)
    inside = cv2.remap(mask, maps, None, cv2.INTER_LINEAR).ravel()[:len(pixel)]
    return np.where(seen, np.clip((127.5 - inside) / 116, 0, 1), 0).astype(np.float32), seen


def test_outside_votes():
    views = SimpleNamespace(project=lambda i, xyz: (xyz[:, :2], xyz[:, 2]))
    mask = np.zeros((71, 137), np.uint8)
    mask[20:40, :30] = 255
    mask[35:, 40:60] = 180
    special = [[6, 6, -1], [6, 6, 0], [-1, 6, 1], [6, 100, 1],
               [2, 25, 1], [2.74, 25, 1], [15.5, 19.6, 1], [50, 69, 1]]
    random = np.random.default_rng(7).uniform((-2, -2, -1), (140, 73, 1), (1800, 3))
    points = np.vstack([special, random]).astype(np.float32)
    for m in (mask, np.pad(mask, 1), np.flip(mask)):
        a, b = old_outside_votes(views, m, points), geometry.outside_votes(views, 0, m, points)
        for old, new in zip(a, b):
            assert old.dtype == new.dtype and np.array_equal(old, new)


def test_segment_order(folder):
    names = [f"{value}.png" for value in (200, 220, 240)]
    for name, value in zip(names, (200, 220, 240)):
        assert cv2.imwrite(str(folder / name), np.full((64, 64, 3), value, np.uint8))
    views = SimpleNamespace(names=names, project=lambda i, xyz: (xyz, None))
    rough = np.array([[16., 16.], [48., 48.]])
    second = Event()

    def segment(image):
        value = image[0, 0, 0]
        if value == 200:
            assert second.wait(2), "the next view must run while this one is waiting"
        score = np.zeros(image.shape[:2], np.uint8)
        score[8:-8, 8:-8] = value
        if value == 220:
            second.set()
        return score

    result = masks.segment_views(views, folder, segment, rough)
    assert [mask.max() for mask in result] == [200, 220, 240]

    def broken(image):
        raise ValueError("worker failed")

    try:
        masks.segment_views(views, folder, broken, rough)
    except ValueError as error:
        assert str(error) == "worker failed"
    else:
        raise AssertionError("worker exception was lost")


def test_gpu_failure(folder):
    helper, engine = folder / "helper", folder / "engine"
    helper.write_text(HELPER.format(python=sys.executable, size=64))
    helper.chmod(0o700)
    engine.write_text("1")
    images = []
    for i in range(4):
        image = np.zeros((64, 64, 3), np.uint8)
        image[8 + 8 * i:16 + 8 * i, 20:38] = 255
        images.append(image)

    with patch.object(masks, "SIZE", 64), patch.dict(os.environ, {"V3D_GPU": f"{helper}:{engine}"}):
        segment = masks.Segmenter(1)
        calls, warning, together = [], io.StringIO(), Barrier(2, timeout=3)

        def on_cpu(batch):
            calls.append(1)
            return batch[0, 0]

        def worker(image):
            together.wait()
            return segment(image)

        segment.on_cpu = on_cpu
        try:
            with redirect_stderr(warning), ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(worker, images))
            assert len(calls) == 3 and segment.gpu is None
            assert warning.getvalue().splitlines() == ["GPU segmentation failed, using the CPU"]
            assert all(np.array_equal(mask, image[:, :, 0]) for mask, image in zip(results, images))
        finally:
            segment.close()


if __name__ == "__main__":
    test_outside_votes()
    test_carve()
    test_blocks()
    test_block_bounds()
    with tempfile.TemporaryDirectory() as directory:
        test_segment_order(Path(directory))
        test_gpu_failure(Path(directory))
        test_bake(Path(directory))
    print("PASS parallel")
