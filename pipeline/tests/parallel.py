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

    with patch.object(masks, "SIZE", 64), patch.dict(os.environ, {"VT3D_GPU": f"{helper}:{engine}"}):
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
    with tempfile.TemporaryDirectory() as directory:
        test_segment_order(Path(directory))
        test_gpu_failure(Path(directory))
    print("PASS parallel")
