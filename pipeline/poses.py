"""Camera poses from the COLMAP command line, with pairs chosen by appearance."""

import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from frames import MIN_VIEWS, NEED_VIEWS, CaptureError
from geometry import read_views

PAIR_BASE = 2147483647  # COLMAP's pair_id is first image * this + second image.


def command(work, args, pose_failure=False):
    log = work / "command.log"
    with log.open("wb") as stream:
        result = subprocess.run([str(a) for a in args], cwd=work, stdout=stream,
                                stderr=subprocess.STDOUT, timeout=10_800)
    if result.returncode == 0:
        return
    with log.open("rb") as stream:
        stream.seek(max(0, log.stat().st_size - 8192))
        tail = stream.read().decode("utf-8", errors="replace")
    if pose_failure and result.returncode > 0 and "failed to create sparse model" in tail.lower():
        raise CaptureError("no_poses", NEED_VIEWS)
    print(tail, file=sys.stderr)
    raise RuntimeError(f"{args[0]} {args[1]} exited with status {result.returncode}")


def strongest_features(database, limit=500):
    """Names and unit descriptors of the largest features in each image."""
    with sqlite3.connect(database) as db:
        rows = db.execute(
            "SELECT i.name, k.rows, k.cols, k.data, d.data FROM images i JOIN keypoints k USING (image_id)"
            " JOIN descriptors d USING (image_id)"
            " WHERE k.rows > 0 AND d.rows > 0 AND k.data IS NOT NULL AND d.data IS NOT NULL"
            " ORDER BY i.name")
        for name, count, columns, keypoints, descriptors in rows:
            shape = np.frombuffer(keypoints, np.float32).reshape(count, columns)[:, 2:]
            size = np.abs(shape[:, 0] * shape[:, 3] - shape[:, 1] * shape[:, 2]) if columns == 6 else shape[:, 0]
            top = np.argsort(-size)[:limit]
            values = np.frombuffer(descriptors, np.uint8).reshape(count, 128)[top].astype(np.float32)
            yield name, values / np.maximum(np.linalg.norm(values, axis=1, keepdims=True), 1)


def likely_pairs(features, ordered, partners=8, threads=1):
    """Neighbours in time plus the images that look most alike.

    Several loops around an object meet the same side again, which a purely
    sequential matcher would miss and an exhaustive one pays for with every pair.
    """
    count = len(features)
    alike = np.zeros((count, count), int)

    def compare(i):
        for j in range(i + 1, count):
            if min(len(features[i]), len(features[j])) < 2:
                continue
            scores = features[i] @ features[j].T
            match = scores.argmax(axis=1)
            rows = np.flatnonzero(scores.argmax(axis=0)[match] == np.arange(len(match)))
            columns = match[rows]
            distance = np.sqrt(np.maximum(0, 2 - 2 * scores[rows, columns]))
            scores[rows, columns] = -np.inf
            second = scores[rows].max(axis=1)
            good = distance < 0.85 * np.sqrt(np.maximum(0, 2 - 2 * second))
            alike[i, j] = alike[j, i] = good.sum()

    with ThreadPoolExecutor(threads) as workers:
        list(workers.map(compare, range(count)))
    pairs = set()
    for i in range(count):
        best = [j for j in np.argsort(-alike[i], kind="stable")[:partners] if alike[i, j] >= 4]
        near = range(i + 1, min(i + 4, count)) if ordered else ()
        pairs.update((min(i, int(j)), max(i, int(j))) for j in [*best, *near] if j != i)
    return sorted(pairs)


def keep_shared_points(database, limit=600):
    """Drop verified matches except those of the points that most pairs agree on.

    Mapping time grows with the points, and a patterned table gives ten times what the poses need.
    """
    with sqlite3.connect(database) as db:
        pairs = [(pair, np.frombuffer(data, np.uint32).reshape(-1, 2)) for pair, data in
                 db.execute("SELECT pair_id, data FROM two_view_geometries WHERE rows > 0")]
        seen = {image: np.zeros(rows, int) for image, rows in db.execute("SELECT image_id, rows FROM keypoints")}
        for pair, matches in pairs:
            for image, column in zip(divmod(pair, PAIR_BASE), matches.T):
                seen[image][column] += 1
        kept = {}
        for image, count in seen.items():
            kept[image] = np.zeros(len(count), bool)
            kept[image][np.argsort(-count, kind="stable")[:limit]] = True
        for pair, matches in pairs:
            first, second = divmod(pair, PAIR_BASE)
            matches = matches[kept[first][matches[:, 0]] & kept[second][matches[:, 1]]]
            db.execute("UPDATE two_view_geometries SET rows = ?, data = ? WHERE pair_id = ?",
                       (len(matches), matches.tobytes(), pair))


def solve_poses(work, kind, count, settings):
    """Register the frames and write undistorted images. Returns the views."""
    command(work, [
        "colmap", "feature_extractor", "--database_path", "features.sqlite",
        "--image_path", "images", "--ImageReader.single_camera", int(kind == "video"),
        "--ImageReader.camera_model", "SIMPLE_RADIAL", "--SiftExtraction.use_gpu", 0,
        "--SiftExtraction.num_threads", settings.threads,
        "--SiftExtraction.max_image_size", settings.edge,
        "--SiftExtraction.max_num_features", settings.features,
    ])
    found = list(strongest_features(work / "features.sqlite"))
    if not found:
        raise CaptureError("no_poses", NEED_VIEWS)
    names, features = zip(*found)
    pairs = likely_pairs(features, kind == "video", threads=settings.threads)
    if not pairs:
        raise CaptureError("no_poses", NEED_VIEWS)
    (work / "pairs.txt").write_text("".join(f"{names[i]} {names[j]}\n" for i, j in pairs))
    command(work, [
        "colmap", "matches_importer", "--database_path", "features.sqlite",
        "--match_list_path", "pairs.txt", "--match_type", "pairs",
        "--SiftMatching.use_gpu", 0, "--SiftMatching.num_threads", settings.threads,
    ])
    keep_shared_points(work / "features.sqlite")
    (work / "sparse").mkdir()
    command(work, [
        "colmap", "mapper", "--database_path", "features.sqlite", "--image_path", "images",
        "--output_path", "sparse", "--Mapper.num_threads", settings.threads,
        "--Mapper.min_model_size", MIN_VIEWS,
        # Quick turns leave few shared points; a wrong pose is caught later by its silhouette.
        "--Mapper.abs_pose_min_num_inliers", 15, "--Mapper.abs_pose_min_inlier_ratio", 0.15,
        "--Mapper.tri_ignore_two_view_tracks", 0,
        "--Mapper.ba_global_images_ratio", 1.3, "--Mapper.ba_global_points_ratio", 1.3,
    ], pose_failure=True)
    models = [(read_views(p.parent), p.parent) for p in (work / "sparse").glob("*/images.bin")]
    if not models:
        raise CaptureError("no_poses", NEED_VIEWS)
    views, model = max(models, key=lambda item: (len(item[0].names), len(item[0].points)))
    if len(views.names) < max(MIN_VIEWS, 0.45 * count) or len(views.points) < 100 or not views.error <= 3:
        raise CaptureError("no_poses", "Rekam ulang lebih pelan, dengan alas bermotif di bawah benda.")
    command(work, [
        "colmap", "image_undistorter", "--image_path", "images", "--input_path", model,
        "--output_path", "dense", "--output_type", "COLMAP", "--max_image_size", settings.edge,
    ])
    error = views.error
    views = read_views(work / "dense" / "sparse")
    views.error = error
    return views, work / "dense" / "images"
