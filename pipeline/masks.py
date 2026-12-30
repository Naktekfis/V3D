"""Object silhouettes from isnet-general-use on a crop that follows the object."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

import cv2
import numpy as np
import onnxruntime

from frames import CaptureError
from geometry import NO_OBJECT, nearest_point, outside_votes

MODEL = Path(os.environ.get("VT3D_MODEL", Path(__file__).with_name("isnet-general-use.onnx")))
ANCHORS = 8
SIZE = 1024


class Segmenter:
    """Runs on the GPU when VT3D_GPU names the helper and its engine, otherwise on the CPU."""

    def __init__(self, threads):
        self.threads = threads
        self.session = None
        self.lock = Lock()
        command = os.environ.get("VT3D_GPU", "").split(":")
        ready = len(command) == 2 and all(map(os.path.isfile, command))
        self.gpu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) if ready else None

    def close(self):
        with self.lock:
            self._close()

    def _close(self):
        if self.gpu:
            self.gpu.kill()
            self.gpu.communicate()
        self.gpu = self.session = None

    def on_gpu(self, payload):
        try:
            self.gpu.stdin.write(payload)
            self.gpu.stdin.flush()
            score = np.frombuffer(self.gpu.stdout.read(4 * SIZE * SIZE), np.float32)
        except OSError:
            return None
        return score.reshape(SIZE, SIZE) if score.size == SIZE * SIZE and np.isfinite(score).all() else None

    def on_cpu(self, batch):
        if not self.session:
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = self.threads
            # The arena would keep the peak of every layer for the whole stage.
            options.enable_cpu_mem_arena = False
            self.session = onnxruntime.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])
        return self.session.run(None, {self.session.get_inputs()[0].name: batch})[0][0, 0]

    def __call__(self, image):
        rgb = cv2.cvtColor(cv2.resize(image, (SIZE, SIZE), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        batch = (rgb.astype(np.float32) / 255 - 0.5).transpose(2, 0, 1)[None]
        payload = batch.tobytes() if self.gpu else None
        with self.lock:
            score = self.on_gpu(payload) if self.gpu else None
            if score is None:
                if self.gpu:
                    print("GPU segmentation failed, using the CPU", file=sys.stderr)
                    self._close()
                score = self.on_cpu(batch)
        score = (score - score.min()) / max(1e-6, np.ptp(score))
        return cv2.resize((score * 255).astype(np.uint8), image.shape[1::-1], interpolation=cv2.INTER_LINEAR)


def pieces(mask):
    """Labels, areas and centroids of blobs that are not specks."""
    count, labels, stats, centroids = cv2.connectedComponentsWithStats((mask > 127).astype(np.uint8))
    keep = [k for k in range(1, count) if stats[k, cv2.CC_STAT_AREA] > 0.002 * mask.size]
    return labels, stats[:, cv2.CC_STAT_AREA], centroids, keep


def locate(views, images, segment, centre):
    """Find the orbited object in a few whole frames: 3D centre, radius and rough points."""
    found = []
    for i in np.unique(np.linspace(0, len(views.names) - 1, ANCHORS).astype(int)):
        labels, _, centroids, keep = pieces(segment(cv2.imread(str(images / views.names[i]))))
        if keep:
            found.append((i, labels, centroids, keep))
    if len(found) < 3:
        raise CaptureError("no_object", NO_OBJECT)
    # Among several salient things, follow the one the cameras circle.
    for _ in range(3):
        chosen, rays = [], []
        for i, labels, centroids, keep in found:
            target = views.project(i, centre[None].astype(np.float32))[0][0]
            best = min(keep, key=lambda k: np.linalg.norm(centroids[k] - target))
            chosen.append(best)
            ray = np.linalg.solve(views.matrices[i, :, :3], [*centroids[best] + 0.5, 1])
            rays.append(ray / np.linalg.norm(ray))
        centre = nearest_point(views.eyes[[f[0] for f in found]], np.array(rays))
    sizes = []
    for (i, labels, _, _), best in zip(found, chosen):
        target, depth = views.project(i, centre[None].astype(np.float32))
        y, x = np.nonzero(labels == best)
        sizes.append(np.hypot(x - target[0, 0], y - target[0, 1]).max() * depth[0] / views.focal(i))
    radius = float(np.quantile(sizes, 0.75))
    # A rough carving from these few masks tells how tightly each photo can be cropped.
    side = np.linspace(-1, 1, 24)
    ball = (centre + radius * np.stack(np.meshgrid(side, side, side), -1).reshape(-1, 3)).astype(np.float32)
    votes = [outside_votes(views, i, np.uint8(labels == best) * 255, ball)[0]
             for (i, labels, _, _), best in zip(found, chosen)]
    rough = ball[np.mean(votes, axis=0) < 0.3]
    return centre, radius, rough if len(rough) >= 20 else ball


def segment_views(views, images, segment, rough):
    """One mask per photo. The model loses dark or clear parts unless the object fills the crop."""

    def segment_view(item):
        i, name = item
        image = cv2.imread(str(images / name))
        height, width = image.shape[:2]
        pixel, _ = views.project(i, rough)
        low, high = pixel.min(axis=0), pixel.max(axis=0)
        target, half = (low + high) / 2, 0.6 * (high - low).max()
        for _ in range(2):
            x0, y0 = np.clip((target - half).astype(int), 0, (width - 32, height - 32))
            x1, y1 = np.clip((target + half).astype(int), (x0 + 32, y0 + 32), (width, height))
            crop = segment(image[y0:y1, x0:x1])
            edge = crop > 127
            cut = (x0 > 0 and edge[:, 0].any() or y0 > 0 and edge[0].any()
                   or x1 < width and edge[:, -1].any() or y1 < height and edge[-1].any())
            if not cut:
                break
            half *= 1.4
        else:
            x0 = y0 = 0
            x1, y1 = width, height
            crop = segment(image)
        labels, areas, centroids, keep = pieces(crop)
        full = np.zeros((height, width), np.uint8)
        if keep:
            middle = target - (x0, y0)
            best = max(keep, key=lambda k: areas[k] / (1 + (np.linalg.norm(centroids[k] - middle) / half * 4) ** 2))
            # Keep the soft edge of the chosen blob, it carries sub-pixel shape.
            near = cv2.dilate((labels == best).astype(np.uint8), np.ones((9, 9), np.uint8))
            full[y0:y1, x0:x1] = np.where(near, crop, 0)
        return full

    # One worker prepares a photo while the GPU handles the other's.
    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(segment_view, enumerate(views.names)))
