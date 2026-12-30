"""Read COLMAP camera poses and isolate an object in the reconstructed mesh."""

import math
import struct
from dataclasses import dataclass

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from frames import CaptureError, NEED_VIEWS


@dataclass
class Poses:
    names: list
    eyes: np.ndarray
    rotations: np.ndarray
    points: int
    error: float


def read_poses(model):
    def unpack(f, spec):
        return spec.unpack(f.read(spec.size))

    names, eyes, rotations = [], [], []
    uint64 = struct.Struct("<Q")
    image = struct.Struct("<i7di")
    point = struct.Struct("<Q3d3BdQ")
    with (model / "images.bin").open("rb") as f:
        count, = unpack(f, uint64)
        for _ in range(count):
            _, w, x, y, z, tx, ty, tz, _ = unpack(f, image)
            rotation = np.array([
                [1-2*(y*y+z*z), 2*(x*y-w*z), 2*(x*z+w*y)],
                [2*(x*y+w*z), 1-2*(x*x+z*z), 2*(y*z-w*x)],
                [2*(x*z-w*y), 2*(y*z+w*x), 1-2*(x*x+y*y)],
            ])
            name = bytearray()
            while (char := f.read(1)) != b"\0":
                if not char or len(name) >= 512:
                    raise ValueError("Invalid COLMAP image name")
                name.extend(char)
            names.append(name.decode())
            eyes.append(-rotation.T @ (tx, ty, tz))
            rotations.append(rotation)
            observations, = unpack(f, uint64)
            f.seek(24 * observations, 1)
    errors = 0.0
    with (model / "points3D.bin").open("rb") as f:
        points, = unpack(f, uint64)
        for _ in range(points):
            *_, error, tracks = unpack(f, point)
            errors += error
            f.seek(8 * tracks, 1)
    return Poses(names, np.array(eyes), np.array(rotations), points, errors / max(1, points))


@dataclass
class Orbit:
    centre: np.ndarray
    up: np.ndarray
    scale: float
    reliable: bool


def estimate_orbit(poses):
    eyes = poses.eyes
    axes = poses.rotations[:, 2]
    rights = poses.rotations[:, 0]
    image_up = -poses.rotations[:, 1].mean(axis=0)
    if np.linalg.norm(image_up) < 1e-6:
        image_up = -poses.rotations[0, 1]
    image_up /= np.linalg.norm(image_up)
    # The camera right vectors give a better gravity prior than the tilted
    # image up vectors when there is enough azimuth range.
    covariance = rights.T @ rights / len(rights) - 0.035 * np.outer(image_up, image_up)
    up = np.linalg.eigh(covariance)[1][:, 0]
    if up @ image_up < 0:
        up = -up

    projectors = np.eye(3) - axes[:, :, None] * axes[:, None, :]
    weights = np.ones(len(axes))
    for _ in range(5):
        centre = np.linalg.lstsq(np.sum(projectors * weights[:, None, None], axis=0),
                                np.einsum("n,nij,nj->i", weights, projectors, eyes),
                                rcond=None)[0]
        deviations = np.linalg.norm(np.einsum("nij,nj->ni", projectors, centre - eyes), axis=1)
        weights = np.minimum(1, max(1e-9, 1.5 * np.median(deviations)) / (deviations + 1e-9))
    distances = np.linalg.norm(centre - eyes, axis=1)
    scale = float(np.median(distances))
    baseline = np.quantile(np.linalg.norm(eyes - np.median(eyes, axis=0), axis=1), 0.8)
    if not math.isfinite(scale) or scale < 1e-9 or baseline < 0.065 * scale:
        raise CaptureError("too_few_views", NEED_VIEWS)
    forward = np.einsum("ij,ij->i", axes, centre - eyes)
    reliable = (np.mean(forward > 0.10 * scale) >= 0.8
                and np.quantile(deviations, 0.75) / scale < 0.2)
    return Orbit(centre, up, scale, bool(reliable))


PLY_TYPES = {
    "char": "i1", "uchar": "u1", "short": "<i2", "ushort": "<u2",
    "int": "<i4", "uint": "<u4", "float": "<f4", "double": "<f8",
    "int8": "i1", "uint8": "u1", "int16": "<i2", "uint16": "<u2",
    "int32": "<i4", "uint32": "<u4", "float32": "<f4", "float64": "<f8",
}


def read_mesh(path):
    with path.open("rb") as f:
        if f.readline().strip() != b"ply" or f.readline().strip() != b"format binary_little_endian 1.0":
            raise ValueError("Expected an OpenMVS binary PLY mesh")
        elements = {}
        for _ in range(64):
            fields = f.readline().decode("ascii").split()
            if fields[0] == "end_header":
                break
            if fields[0] == "element":
                _, name, count = fields
                elements[name] = (int(count), [])
            if fields[0] == "property":
                elements[name][1].append(fields[1:])
        else:
            raise ValueError("Unexpected PLY header")
        nv, vertex_props = elements["vertex"]
        nf, face_props = elements["face"]
        vertex_dtype = np.dtype([(name, PLY_TYPES[dtype]) for dtype, name in vertex_props])
        _, count_t, index_t, _ = face_props[0]
        if len(face_props) != 1 or nv > 5_000_000 or nf > 10_000_000:
            raise ValueError("Unexpected OpenMVS mesh properties")
        vertex_data = np.fromfile(f, vertex_dtype, nv)
        face_dtype = np.dtype([("n", PLY_TYPES[count_t]), ("indices", PLY_TYPES[index_t], (3,))])
        face_data = np.fromfile(f, face_dtype, nf)
        if len(vertex_data) != nv or len(face_data) != nf or np.any(face_data["n"] != 3):
            raise ValueError("Invalid OpenMVS mesh")
        vertices = np.column_stack([vertex_data[k] for k in "xyz"]).astype(np.float32)
        faces = np.ascontiguousarray(face_data["indices"], dtype=np.int32)
        if not np.isfinite(vertices).all() or (nf and (faces.min() < 0 or faces.max() >= nv)):
            raise ValueError("Invalid OpenMVS vertex data")
    return vertices, faces


def write_mesh(path, vertices, faces):
    header = (
        f"ply\nformat binary_little_endian 1.0\nelement vertex {len(vertices)}\n"
        "property float x\nproperty float y\nproperty float z\n"
        f"element face {len(faces)}\nproperty list uchar uint vertex_indices\nend_header\n"
    )
    face_data = np.empty(len(faces), dtype=[("n", "u1"), ("indices", "<u4", (3,))])
    face_data["n"] = 3
    face_data["indices"] = faces
    with path.open("wb") as f:
        f.write(header.encode("ascii"))
        np.asarray(vertices, dtype="<f4").tofile(f)
        face_data.tofile(f)


def subset(vertices, faces):
    indices, mapping = np.unique(faces, return_inverse=True)
    return vertices[indices], mapping.reshape(-1, 3).astype(np.int32)


def components(vertices, faces):
    start, end = faces.ravel(), faces[:, [1, 2, 0]].ravel()
    graph = coo_matrix((np.ones(len(start), dtype=np.bool_), (start, end)),
                       shape=(len(vertices), len(vertices))).tocsr()
    count, labels = connected_components(graph, directed=False)
    return count, labels[faces[:, 0]]


def support_plane(points, faces, up):
    rng = np.random.default_rng(184)
    near = (np.linalg.norm(points, axis=1) < 0.85) & (points @ up < 0.08)
    triangles = points[faces[near[faces].all(axis=1)]]
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    area = np.linalg.norm(normals, axis=1)
    flat = (area > 1e-12) & (np.abs(normals @ up) > 0.72 * area)
    if flat.sum() < 60:
        return None
    # Sample the surface by area because OpenMVS can tessellate a smooth table
    # with far fewer vertices than the object it supports.
    weights = area[flat]
    sample = triangles[flat][rng.choice(len(weights), 9500, p=weights / weights.sum())]
    uv = rng.random((len(sample), 2))
    reflected = uv.sum(axis=1) > 1
    uv[reflected] = 1 - uv[reflected]
    candidates = sample[:, 0] + np.einsum("ni,nij->nj", uv, sample[:, 1:] - sample[:, :1])
    tolerance = 0.010
    best_count = 0
    best = None
    for _ in range(250):
        a, b, c = candidates[rng.integers(len(candidates), size=3)]
        normal = np.cross(b - a, c - a)
        magnitude = np.linalg.norm(normal)
        if magnitude < 1e-5:
            continue
        normal /= magnitude
        if normal @ up < 0:
            normal = -normal
        offset = a @ normal
        if normal @ up < 0.72 or not -0.55 < offset < -0.015:
            continue
        inliers = np.abs(candidates @ normal - offset) < tolerance
        count = int(inliers.sum())
        if count > best_count:
            best_count, best = count, inliers
    if best_count < max(220, 0.22 * len(candidates)):
        return None
    plane = candidates[best]
    origin = plane.mean(axis=0)
    _, _, axes = np.linalg.svd(plane - origin, full_matrices=False)
    normal = axes[-1]
    if normal @ up < 0:
        normal = -normal
    offset = origin @ normal
    lateral = plane @ axes[:2].T
    lo, hi = np.quantile(lateral, [0.10, 0.90], axis=0)
    # Avoid choosing the object's own planar side or a distant table patch.
    if np.min(hi - lo) < 0.22 or np.any(lo > 0.04) or np.any(hi < -0.04):
        return None
    return normal, float(offset)


ISOLATION_WARNING = (
    "Sebagian area sekitar dipertahankan karena benda sulit dipisahkan dari alas."
)
NO_OBJECT = "Rekam ulang benda buram bertekstur dari lebih banyak sudut dengan cahaya merata."


def isolate(vertices, faces, orbit, warnings):
    if len(faces) < 100:
        raise CaptureError("no_object", NO_OBJECT)
    # Bound the reconstruction by the camera range. Keep this version intact
    # for use when the geometric evidence for a tighter crop is weak.
    points = (vertices - orbit.centre) / orbit.scale
    bound = 0.9
    if not orbit.reliable:
        # In a partial or poorly centred scan, avoid bounding a spurious axis
        # intersection. Use the robust extent of the reconstructed surface.
        median = np.median(vertices, axis=0)
        offset = vertices - median
        bound = float(np.quantile(np.linalg.norm(offset, axis=1), 0.97))
        keep = np.linalg.norm(offset, axis=1) < bound
    else:
        keep = np.linalg.norm(points, axis=1) < bound
    fallback = faces[keep[faces].all(axis=1)]
    if len(fallback) < 100:
        raise CaptureError("no_object", NO_OBJECT)
    plane = support_plane(points, fallback, orbit.up) if orbit.reliable else None
    if plane is not None:
        up, offset = plane
        object_faces = isolate_above_plane(points, fallback, up, offset)
        if object_faces is not None:
            return *subset(vertices, object_faces), up, True
    warnings.append(ISOLATION_WARNING)
    return *subset(vertices, fallback), plane[0] if plane is not None else orbit.up, False


def isolate_above_plane(points, faces, up, offset):
    height = points @ up - offset
    radius = np.linalg.norm(points - (height + offset)[:, None] * up, axis=1)
    top = height[faces].max(axis=1)
    bottom = height[faces].min(axis=1)
    reach = radius[faces].max(axis=1)
    eligible = faces[(top > 0.021) & (bottom > -0.013) & (reach < 0.57)]
    if len(eligible) < 100:
        return None
    _, labels = components(points, eligible)
    counts = np.bincount(labels)
    near_centre = radius[eligible].mean(axis=1) < 0.18
    central_counts = np.bincount(labels[near_centre], minlength=len(counts))
    main = central_counts.argmax()
    mask = labels == main
    core = eligible[mask]
    if (len(core) < 100 or central_counts[main] < 35
            or np.any(central_counts[~(np.arange(len(counts)) == main)] > 0.36 * central_counts[main])):
        return None
    indices = np.unique(core)
    heights = height[indices]
    radii = radius[indices]
    # Require a coherent core meeting the support. Boundary contact at the
    # search radius may indicate that the crop would slice through the object.
    if (np.quantile(heights, 0.03) > 0.047 or np.quantile(heights, 0.92) < 0.06
            or np.max(radii) > 0.55):
        return None
    foot = indices[heights < 0.047]
    if len(foot) < 15:
        return None
    # Recover the low skirt adjacent to the detected object before exporting.
    # Only borrow table-height triangles close to actual object contact.
    horizontal = points - (height + offset)[:, None] * up
    low = faces[(top <= 0.029) & (bottom >= -0.013) & (reach <= 0.57)]
    nearby = cKDTree(horizontal[foot]).query(horizontal[low].reshape(-1, 3))[0].reshape(-1, 3)
    joined = np.unique(np.concatenate([core, low[nearby.max(axis=1) < 0.024]]), axis=0)
    _, labels = components(points, joined)
    return joined[labels == np.bincount(labels).argmax()]
