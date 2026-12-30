"""Isolate OpenMVS and export in a real calibrated Blender benchmark."""

import json
import shutil
import sys
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compare import load_truth
from pipeline import Metrics, configure, densify, reconstruct, texture, write_json
from export import export_model
from geometry import Poses, estimate_orbit


def prepare(fixture, work):
    doc = json.loads((fixture / "cameras.json").read_text())
    dense = work / "dense"
    (dense / "sparse").mkdir(parents=True)
    shutil.copytree(fixture / "photos", dense / "images")
    views = doc["views"]
    width, height, focal = doc["width"], doc["height"], doc["focal"]
    with (dense / "sparse" / "cameras.txt").open("w") as stream:
        print("1 PINHOLE", width, height, focal, focal, width/2, height/2, file=stream)

    object_points = load_truth(fixture / "truth.obj")[0][::8]
    grid = np.linspace(-2.7, 2.7, 29)
    x, y = np.meshgrid(grid, grid)
    table_points = np.stack((x.ravel(), y.ravel(), np.full(x.size, -0.006)), axis=1)
    points = np.concatenate([object_points, table_points])
    tracks = [[] for _ in points]
    eyes = np.asarray([view["eye"] for view in views])
    rotations = np.asarray([view["rotation"] for view in views])
    with (dense / "sparse" / "images.txt").open("w") as stream:
        for i, (view, eye, rotation) in enumerate(zip(views, eyes, rotations), start=1):
            a, b, c, w = Rotation.from_matrix(rotation).as_quat()
            translation = -rotation @ eye
            print(i, w, a, b, c, *translation, 1, view["name"], file=stream)
            projected = (points - eye) @ rotation.T
            zz = projected[:, 2]
            xy = focal * projected[:, :2] / np.maximum(zz[:, None], 1e-6) + (width/2, height/2)
            valid = (zz > 0) & (xy[:, 0] > 0) & (xy[:, 0] < width) & (xy[:, 1] > 0) & (xy[:, 1] < height)
            valid[:len(object_points)] &= object_points[:, :2] @ eye[:2] > -0.1
            observations = []
            for j, idx in enumerate(np.flatnonzero(valid)):
                observations.extend((f"{xy[idx, 0]:.6f}", f"{xy[idx, 1]:.6f}", str(idx + 1)))
                tracks[idx].extend((i, j))
            print(" ".join(observations), file=stream)
    with (dense / "sparse" / "points3D.txt").open("w") as stream:
        for i, (position, track) in enumerate(zip(points, tracks), start=1):
            if len(track) >= 4:
                print(i, *position, 128, 128, 128, 0, *track, file=stream)
    return estimate_orbit(Poses([v["name"] for v in views], eyes, rotations, len(points), 0))


if __name__ == "__main__":
    fixture, work = (Path(arg).resolve() for arg in sys.argv[1:])
    work.mkdir()
    warnings, compromises = [], []
    settings = configure("preview", compromises)
    settings.depth, settings.neighbors = 480, 3
    metrics = Metrics(work)
    with metrics.stage("poses"):
        orbit = prepare(fixture, work)
    with metrics.stage("dense"):
        densify(work, settings)
    with metrics.stage("mesh"):
        initial_faces, up, isolated = reconstruct(work, settings, orbit, warnings)
    with metrics.stage("texture"):
        texture(work, settings, initial_faces, compromises)
    with metrics.stage("export"):
        triangles, atlas, vertices, uncovered = export_model(
            work / "model.glb", work / "textured.obj", up, settings, compromises, warnings,
        )
    result = {"seconds": metrics.seconds, "stage_peak_rss_mb": metrics.stage_rss,
              "stage_work_bytes": metrics.stage_disk, "triangles": triangles, "atlas_px": atlas,
              "vertices": vertices, "glb_bytes": (work / "model.glb").stat().st_size,
              "untextured_surface_fraction": uncovered, "object_isolated": isolated,
              "warnings": warnings, "compromises": compromises}
    write_json(work / "metrics.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
