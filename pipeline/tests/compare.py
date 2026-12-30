"""Measure the synthetic fixture and render contact sheets of reconstructed GLBs."""

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from export import read_glb

cv2.setNumThreads(4)


def load_truth(path):
    vertices, faces = [], []
    for line in path.read_text().splitlines():
        key, *values = line.split()
        if key == "v":
            vertices.append([float(v) for v in values])
        elif key == "f":
            faces.append([int(v) - 1 for v in values])
    return np.asarray(vertices), np.asarray(faces)


def sample_surface(vertices, faces, count, rng):
    triangles = vertices[faces]
    edges = triangles[:, 1:] - triangles[:, :1]
    weights = np.linalg.norm(np.cross(edges[:, 0], edges[:, 1]), axis=1)
    chosen = rng.choice(len(faces), count, p=weights / weights.sum())
    barycentric = rng.uniform(size=(count, 2))
    outside = barycentric.sum(axis=1) > 1
    barycentric[outside] = 1 - barycentric[outside]
    return triangles[chosen, 0] + np.einsum("ni,nij->nj", barycentric, edges[chosen])


def fit_similarity(source, target):
    x, y = source.mean(axis=0), target.mean(axis=0)
    a, b = source - x, target - y
    u, s, vh = np.linalg.svd(a.T @ b)
    handedness = np.ones(3)
    handedness[-1] = np.linalg.det(u @ vh)
    rotation = (u * handedness) @ vh
    scale = (s @ handedness) / np.sum(a**2)
    return scale * rotation, y - scale * x @ rotation


def align(source, target):
    source = source[:5000]
    target = target[:12_000]
    tree = cKDTree(target)
    low_s, high_s = np.quantile(source, [0.05, 0.95], axis=0)
    low_t, high_t = np.quantile(target, [0.05, 0.95], axis=0)
    scale = (high_t[2] - low_t[2]) / (high_s[2] - low_s[2])
    centre_s = (low_s + high_s) / 2
    centre_t = (low_t + high_t) / 2
    starts = []
    for azimuth in np.arange(0, 360, 15):
        matrix = Rotation.from_euler("z", azimuth, degrees=True).as_matrix() * scale
        offset = centre_t - centre_s @ matrix
        for _ in range(16):
            xyz = source @ matrix + offset
            distance, nearest = tree.query(xyz)
            keep = distance <= np.quantile(distance, 0.83)
            matrix, offset = fit_similarity(source[keep], target[nearest[keep]])
        xyz = source @ matrix + offset
        forward = tree.query(xyz)[0]
        backward = cKDTree(xyz).query(target)[0]
        score = np.median(forward) + np.median(backward)
        starts.append((score, matrix, offset))
    _, matrix, offset = min(starts, key=lambda item: item[0])
    for _ in range(30):
        distance, nearest = tree.query(source @ matrix + offset)
        keep = distance <= np.quantile(distance, 0.9)
        matrix, offset = fit_similarity(source[keep], target[nearest[keep]])
    return matrix, offset


def render(vertices, faces, uv, atlas, eye, rotation, focal, size):
    width, height = size
    xyz = (vertices - eye) @ rotation.T
    z = xyz[:, 2]
    projected = xyz[:, :2] * (focal / np.maximum(z[:, None], 1e-6)) + (width/2, height/2)
    depth = np.full((height, width), np.inf, np.float32)
    tex = np.zeros((height, width, 2), np.float32)
    for face in faces:
        if z[face].min() <= 0:
            continue
        a, b, c = projected[face]
        low = np.maximum(0, np.floor(np.minimum(np.minimum(a, b), c)).astype(int))
        high = np.minimum((width, height), 1 + np.ceil(np.maximum(np.maximum(a, b), c)).astype(int))
        if np.any(low >= high):
            continue
        x, y = np.meshgrid(np.arange(low[0], high[0]) + 0.5, np.arange(low[1], high[1]) + 0.5)
        vx, vy = b - a, c - a
        denom = vx[0]*vy[1] - vx[1]*vy[0]
        if abs(denom) < 1e-8:
            continue
        p = ((x-a[0])*vy[1] - (y-a[1])*vy[0]) / denom
        q = (vx[0]*(y-a[1]) - vx[1]*(x-a[0])) / denom
        r = 1 - p - q
        inside = (p >= 0) & (q >= 0) & (r >= 0)
        if not inside.any():
            continue
        rows = slice(low[1], high[1])
        cols = slice(low[0], high[0])
        weights = np.stack([r[inside], p[inside], q[inside]], axis=1) / z[face]
        inv_depth = weights.sum(axis=1)
        current = 1 / inv_depth
        update = current < depth[rows, cols][inside]
        row, col = np.nonzero(inside)
        row, col = row[update] + low[1], col[update] + low[0]
        depth[row, col] = current[update]
        tex[row, col] = (weights[update] @ uv[face]) / inv_depth[update, None]
    pixels = tex * np.asarray(atlas.shape[1::-1], np.float32) - 0.5
    image = cv2.remap(atlas, pixels[:, :, 0], pixels[:, :, 1],
                      cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    mask = np.isfinite(depth)
    image[~mask] = 40
    return image, mask


def caption(image, title):
    header = np.full((32, image.shape[1], 3), 40, np.uint8)
    cv2.putText(header, title, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.53, (225, 225, 225), 1, cv2.LINE_AA)
    return np.vstack([header, image])


def synthetic(args):
    fixture = args.source
    vertices, faces, uv, atlas = read_glb(args.glb)
    vertices = vertices[:, [0, 2, 1]] * [1, -1, 1]
    truth, truth_faces = load_truth(fixture / "truth.obj")
    rng = np.random.default_rng(7824)
    target_samples = sample_surface(truth, truth_faces, 55_000, rng)
    samples = sample_surface(vertices, faces, 55_000, rng)
    matrix, offset = align(samples, target_samples)
    diagonal = np.linalg.norm(np.ptp(truth, axis=0))
    aligned = samples @ matrix + offset
    distance = cKDTree(target_samples).query(aligned)[0] / diagonal
    reciprocal = cKDTree(aligned).query(target_samples)[0] / diagonal
    table = (np.abs(aligned[:, 2] - truth[:, 2].min()) <= 0.035 * diagonal) & (distance > 0.02)
    stats = {
        "chamfer_fraction_of_diagonal": float((distance.mean() + reciprocal.mean()) / 2),
        "completeness_within_2pct": float(np.mean(reciprocal <= 0.02)),
        "accuracy_within_2pct": float(np.mean(distance <= 0.02)),
        "off_object_area_fraction": float(np.mean(distance > 0.02)),
        "possible_table_area_fraction": float(np.mean(table)),
    }
    cameras = json.loads((fixture / "cameras.json").read_text())
    reference = cv2.imread(str(fixture / "heldout.jpg"))
    reference_mask = cv2.imread(str(fixture / "heldout-object.png"), cv2.IMREAD_UNCHANGED)
    size = (960, round(cameras["height"] * 960 / cameras["width"]))
    reference = cv2.resize(reference, size, interpolation=cv2.INTER_AREA)
    reference_mask = cv2.resize(reference_mask[:, :, 3], size, interpolation=cv2.INTER_AREA) > 127
    view = cameras["heldout"]
    reconstructed, mask = render(vertices @ matrix + offset, faces, uv, atlas,
                                  np.array(view["eye"]), np.array(view["rotation"]),
                                  cameras["focal"] * size[0] / cameras["width"], size)
    overlap = reference_mask & mask
    stats["heldout_mask_iou"] = float(overlap.sum() / (reference_mask | mask).sum())
    if overlap.any():
        error = reference[overlap].astype(np.float32) - reconstructed[overlap]
        rmse = np.sqrt(np.mean(error**2))
        stats["heldout_object_psnr_db"] = float(20 * np.log10(255 / max(rmse, 1e-6)))
    else:
        stats["heldout_object_psnr_db"] = None
    masked = reference.copy()
    masked[~reference_mask] = 40
    comparison = np.hstack([caption(reference, "Blender held-out view"),
                            caption(masked, "True object"),
                            caption(reconstructed, "Reconstructed mesh")])
    return comparison, stats


def cup(args):
    xyz, faces, uv, atlas = read_glb(args.glb)
    video = cv2.VideoCapture(str(args.source))
    count = video.get(cv2.CAP_PROP_FRAME_COUNT)
    size = (300, 534)
    reference, results = [], []
    focal = 470
    radius = np.linalg.norm(np.ptp(xyz, axis=0))
    centre = xyz.mean(axis=0)
    centre[1] = xyz[:, 1].max() / 2
    for fraction, azimuth in zip([0.12, 0.45, 0.82], [0, 65, 130]):
        video.set(cv2.CAP_PROP_POS_FRAMES, int(count*fraction))
        ok, frame = video.read()
        if not ok:
            raise ValueError("Cannot read source frame")
        reference.append(caption(cv2.resize(frame, size, interpolation=cv2.INTER_AREA),
                                 f"Video frame {fraction:.0%}"))
        angle = np.deg2rad(azimuth)
        eye = centre + radius * np.array([np.cos(angle), 0.65, np.sin(angle)])
        direction = centre - eye
        direction /= np.linalg.norm(direction)
        right = np.cross(direction, [0, 1, 0])
        right /= np.linalg.norm(right)
        rotation = np.stack([right, np.cross(direction, right), direction])
        image, _ = render(xyz, faces, uv, atlas, eye, rotation, focal, size)
        results.append(caption(image, f"GLB angle {azimuth} deg"))
    video.release()
    return np.vstack([np.hstack(reference), np.hstack(results)]), None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["synthetic", "cup"])
    parser.add_argument("source", type=Path)
    parser.add_argument("glb", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    comparison, stats = (synthetic if args.mode == "synthetic" else cup)(args)
    if not cv2.imwrite(str(args.output), comparison):
        raise RuntimeError("Could not write comparison image")
    if stats is not None:
        args.output.with_suffix(".json").write_text(json.dumps(stats, indent=2) + "\n")
        print(json.dumps(stats, indent=2))
