"""COLMAP cameras, support plane and silhouette carving."""

import math
import struct
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import cv2
import fast_simplification
import numpy as np
from scipy import ndimage as nd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from skimage.measure import marching_cubes

from frames import NEED_VIEWS, CaptureError

NO_OBJECT = "Rekam ulang satu benda di tengah layar, dengan latar kontras dan cahaya merata."
TILT_WARNING = "Bidang alas tidak ditemukan, jadi arah tegak model diperkirakan dari gerak kamera."
THIN_WARNING = "Sebagian bentuk tipis atau tembus pandang tidak terbentuk utuh."


@dataclass
class Views:
    names: list
    rotations: np.ndarray
    eyes: np.ndarray
    matrices: np.ndarray
    points: np.ndarray
    error: float

    def subset(self, index):
        return Views([self.names[i] for i in index], self.rotations[index], self.eyes[index],
                     self.matrices[index], self.points, self.error)

    def project(self, i, xyz):
        """Pixel coordinates (centre of the first pixel at 0, 0) and depth."""
        p = xyz @ self.matrices[i, :, :3].T.astype(np.float32) + self.matrices[i, :, 3].astype(np.float32)
        return p[:, :2] / p[:, 2:] - 0.5, p[:, 2]

    def focal(self, i):
        return np.linalg.norm(np.cross(self.matrices[i, 0, :3], self.matrices[i, 2, :3]))


def read_views(model):
    def unpack(f, spec):
        return struct.unpack("<" + spec, f.read(struct.calcsize("<" + spec)))

    cameras = {}
    with (model / "cameras.bin").open("rb") as f:
        for _ in range(unpack(f, "Q")[0]):
            key, kind, _, _ = unpack(f, "iiQQ")
            # SIMPLE_RADIAL before undistortion, PINHOLE after it.
            if kind == 1:
                fx, fy, cx, cy = unpack(f, "4d")
            elif kind == 2:
                fx, cx, cy, _ = unpack(f, "4d")
                fy = fx
            else:
                raise ValueError("Unexpected COLMAP camera model")
            cameras[key] = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]])
    images = []
    with (model / "images.bin").open("rb") as f:
        for _ in range(unpack(f, "Q")[0]):
            _, w, x, y, z, tx, ty, tz, camera = unpack(f, "i7di")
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
            f.seek(24 * unpack(f, "Q")[0], 1)
            shift = np.array([tx, ty, tz])
            images.append((name.decode(), rotation, -rotation.T @ shift,
                           cameras[camera] @ np.column_stack([rotation, shift])))
    points, errors = [], []
    with (model / "points3D.bin").open("rb") as f:
        for _ in range(unpack(f, "Q")[0]):
            _, x, y, z, _, _, _, error, tracks = unpack(f, "Q3d3BdQ")
            f.seek(8 * tracks, 1)
            points.append((x, y, z))
            errors.append(error)
    images.sort(key=lambda item: item[0])
    names, rotations, eyes, matrices = zip(*images)
    return Views(list(names), np.array(rotations), np.array(eyes), np.array(matrices),
                 np.array(points).reshape(-1, 3), float(np.mean(errors)) if errors else 0.0)


def nearest_point(origins, directions):
    """Robust least-squares intersection of rays."""
    projectors = np.eye(3) - directions[:, :, None] * directions[:, None, :]
    weights = np.ones(len(origins))
    for _ in range(8):
        centre = np.linalg.lstsq(np.einsum("n,nij->ij", weights, projectors),
                                 np.einsum("n,nij,nj->i", weights, projectors, origins), rcond=None)[0]
        miss = np.linalg.norm(np.einsum("nij,nj->ni", projectors, centre - origins), axis=1)
        weights = np.minimum(1, max(1e-9, 1.5 * np.median(miss)) / (miss + 1e-9))
    return centre


def estimate_orbit(views):
    """Point the cameras circle, and the up axis implied by a level horizon."""
    rights = views.rotations[:, 0]
    image_up = -views.rotations[:, 1].mean(axis=0)
    image_up /= np.linalg.norm(image_up)
    # Camera right vectors stay level while the phone looks down at the object.
    covariance = rights.T @ rights / len(rights) - 0.035 * np.outer(image_up, image_up)
    up = np.linalg.eigh(covariance)[1][:, 0]
    up = up if up @ image_up > 0 else -up
    centre = nearest_point(views.eyes, views.rotations[:, 2])
    scale = np.median(np.linalg.norm(centre - views.eyes, axis=1))
    baseline = np.quantile(np.linalg.norm(views.eyes - np.median(views.eyes, axis=0), axis=1), 0.8)
    if not math.isfinite(scale) or scale < 1e-9 or baseline < 0.065 * scale:
        raise CaptureError("too_few_views", NEED_VIEWS)
    return centre, up


def arc_degrees(views, centre, up):
    offsets = views.eyes - centre
    axes = level_axes(up, offsets)
    side = offsets @ axes[:, :2]
    seen = np.linalg.norm(side, axis=1) > 1e-9 * np.linalg.norm(offsets, axis=1)
    if not seen.any():
        return 0.0
    angles = np.sort(np.degrees(np.arctan2(side[seen, 1], side[seen, 0])))
    return float(360 - np.max(np.diff(angles, append=angles[0] + 360)))


def level_axes(up, offsets):
    """Columns x, y, z with z up and the first usable camera on the -y side."""
    side = np.cross(up, offsets)
    length = np.linalg.norm(side, axis=1)
    index = 0 if length[0] > 1e-9 * np.linalg.norm(offsets[0]) else length.argmax()
    x = side[index]
    if length[index] <= 1e-9 * np.linalg.norm(offsets[index]):
        x = np.cross(up, np.eye(3)[np.abs(up).argmin()])
    x /= np.linalg.norm(x)
    return np.column_stack([x, np.cross(up, x), up])


def support_plane(points, centre, up, radius):
    """RANSAC plane below the object, as (normal, offset), or None."""
    q = (points - centre) / radius
    height = q @ up
    near = (height < 0) & (height > -3) & (np.linalg.norm(q - height[:, None] * up, axis=1) < 4)
    q = q[near]
    if len(q) < 60:
        return None
    rng = np.random.default_rng(184)
    best, count = None, 0
    for _ in range(1500):
        a, b, c = q[rng.choice(len(q), 3, replace=False)]
        normal = np.cross(b - a, c - a)
        length = np.linalg.norm(normal)
        if length < 0.05 or abs(normal @ up) < 0.9 * length:
            continue
        normal /= length
        inliers = np.abs((q - a) @ normal) < 0.03
        if inliers.sum() > count:
            best, count = inliers, inliers.sum()
    if count < max(60, 0.15 * len(q)):
        return None
    for _ in range(3):
        origin = q[best].mean(axis=0)
        axes = np.linalg.svd(q[best] - origin, full_matrices=False)[2]
        best = np.abs((q - origin) @ axes[2]) < 0.02
    normal = axes[2] if axes[2] @ up > 0 else -axes[2]
    # A narrow strip of points cannot fix the tilt.
    low, high = np.quantile((q[best] - origin) @ axes[:2].T, [0.05, 0.95], axis=0)
    if normal @ up < 0.9 or np.min(high - low) < 0.5:
        return None
    return normal, float((centre + radius * origin) @ normal)


def run_workers(work, items, workers):
    """Call work on every item from several threads, with OpenCV held to one thread each."""
    if workers <= 1:
        for item in items:
            work(item)
        return
    previous = cv2.getNumThreads()
    cv2.setNumThreads(1)
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for _ in pool.map(work, items):
                pass
    finally:
        cv2.setNumThreads(previous)


def trusted_area(mask):
    """Lowest and highest pixel position whose vote counts."""
    size = mask.shape[1], mask.shape[0]
    # Outside the photo is unknown, and so is a band along an edge that cuts the object.
    band = 0.02 * max(size)
    left, right = (band * bool(np.any(line > 127)) for line in (mask[:, 0], mask[:, -1]))
    top, bottom = (band * bool(np.any(line > 127)) for line in (mask[0], mask[-1]))
    # Array bounds preserve the float64 comparison from the broadcast tuple bounds.
    return np.array([left, top]), np.array([size[0] - 1 - right, size[1] - 1 - bottom])


def mask_votes(mask, pixel):
    maps = np.pad(pixel, ((0, -len(pixel) % 1024), (0, 0))).reshape(-1, 1024, 2).astype(np.float32)
    inside = cv2.remap(mask, maps, None, cv2.INTER_LINEAR).ravel()[:len(pixel)]
    return np.clip((127.5 - inside) / 116, 0, 1)


def outside_votes(views, i, mask, points):
    """0 inside the silhouette to 1 outside, and whether the view sees the point."""
    pixel, depth = views.project(i, points)
    low, high = trusted_area(mask)
    x, y = pixel.T
    seen = (x > low[:1]) & (y > low[1:]) & (x < high[:1]) & (y < high[1:]) & (depth > 0)
    return np.where(seen, mask_votes(mask, pixel), 0).astype(np.float32), seen


def block_votes(views, i, mask, centres, radius):
    """Least and most outside vote anywhere within a radius of each centre, and whether
    the view surely and possibly sees all of it."""
    pixel, depth = views.project(i, centres)
    # How far a point within the radius can lie from its centre in the photo: for a pixel row u = a.p / c.p
    # of the matrix, that is |a - u c| radius / (depth - |c| radius). One pixel more covers interpolation.
    a, c = views.matrices[i, :2, :3], views.matrices[i, 2, :3]
    middle, nearer = a @ c / (c @ c), np.linalg.norm(c) * radius
    front = depth > 1.5 * nearer
    slant = np.sqrt((a ** 2).sum(axis=1) - middle ** 2 * (c @ c) + (c @ c) * (pixel + 0.5 - middle) ** 2)
    reach = 1 + slant * (radius / (np.where(front, depth, np.inf) - nearer))[:, None]
    low, high = trusted_area(mask)
    sure = front & ((pixel > low + reach) & (pixel < high - reach)).all(axis=1)
    maybe = ~front | ((pixel > low - reach) & (pixel < high + reach)).all(axis=1)
    least, most = np.zeros(len(pixel), np.float32), maybe.astype(np.float32)
    if sure.any():
        kernel = np.ones((2 * int(np.ceil(reach[sure].max())) + 1,) * 2, np.uint8)
        least[sure] = mask_votes(cv2.dilate(mask, kernel), pixel[sure])
        most[sure] = mask_votes(cv2.erode(mask, kernel), pixel[sure])
    return least, most, sure, maybe


def grid_points(axes, origin, low, shape, step):
    grid = np.stack(np.meshgrid(*(l + step * np.arange(n) for l, n in zip(low, shape)), indexing="ij"), -1)
    return (grid.reshape(-1, 3) @ axes.T + origin).astype(np.float32)


def main_piece(solid):
    labels, count = nd.label(solid)
    if not count:
        raise CaptureError("no_object", NO_OBJECT)
    sizes = np.bincount(labels.ravel())[1:]
    return labels == 1 + sizes.argmax(), 1 - sizes.max() / sizes.sum()


def bottom_level(solid):
    """Below the real base, a hull seen from above shrinks to a point."""
    area = solid.sum(axis=(0, 1))
    used = np.flatnonzero(area)
    lower = area[used[:max(1, len(used) // 2)]]
    return used[np.flatnonzero(lower >= 0.6 * np.median(lower))[0]]


def lone_cuts(votes, used, shape, kept):
    """Views that alone cut a thick part off what the others keep, as a mask missing a part does.

    A good photo along a flat side also cuts alone, but only a thin layer.
    """
    block = np.ones((3, 3, 3), bool)
    return [k for k, i in enumerate(used)
            if nd.binary_erosion((kept & (votes[i] > 0.5)).reshape(shape), block).any()]


def carve(views, masks, centre, up, radius, plane, resolution, tolerance, warnings, *,
          exact=False, threads=1):
    """Soft-vote visual hull. Returns object-frame mesh, its frame and the used views.

    Exact poses and plane, as from a mat, let fewer photos decide the shape.
    """
    threads = min(4, threads)

    vertical = plane[0] if plane else up
    axes = level_axes(vertical, views.eyes - centre)
    ground = (plane[1] - centre @ vertical) if plane else -1.15 * radius
    reach = 1.15 * radius
    step = 2 * reach / 63
    low = np.array([-reach, -reach, ground])
    shape = (64, 64, max(8, int(np.ceil((reach - ground) / step)) + 1))
    points = grid_points(axes, centre, low, shape, step)
    votes = np.empty((len(masks), len(points)), np.float32)
    seen = np.empty(votes.shape, bool)

    def coarse_votes(i):
        votes[i], seen[i] = outside_votes(views, i, masks[i], points)

    run_workers(coarse_votes, range(len(masks)), threads)
    enough = seen.sum(axis=0) >= 0.25 * len(masks)
    # Drop the worst mask as long as it cuts away much of what the others agree on.
    used = np.arange(len(masks))
    while True:
        average = votes[used].sum(axis=0) / np.maximum(seen[used].sum(axis=0), 1)
        cores = [core for level in (0.1, 0.15, 0.25) if (core := enough & (average < level)).sum() >= 50]
        if not cores or len(used) < max(8, 0.5 * len(masks)):
            raise CaptureError("no_object", NO_OBJECT)
        missing = (votes[used] * cores[0]).sum(axis=1) / np.maximum((seen[used] * cores[0]).sum(axis=1), 1)
        if missing.max() < 0.2:
            break
        used = np.delete(used, missing.argmax())
    if exact:
        odd = lone_cuts(votes, used, shape, enough & (average < tolerance))
        if len(odd) <= 0.1 * len(used):
            used = np.delete(used, odd)
            # Two photos must still agree, since one alone also cuts by its pixel errors.
            tolerance = min(tolerance, 1.5 / len(used))
    solid = main_piece((enough & (average < 0.25)).reshape(shape))[0]
    del votes, seen, points
    if plane and not exact:
        # Small silhouette fringes at the table cannot justify keeping a deep section.
        footprint = np.argwhere(solid[:, :, 0] & (average.reshape(shape)[:, :, 0] < tolerance))
        if len(footprint) >= 50:
            probe = centre + np.column_stack([
                low[:2] + footprint * step, np.full(len(footprint), ground - 0.18 * radius)
            ]) @ axes.T
            probe = probe.astype(np.float32)
            outside = np.zeros(len(probe), np.float32)
            visible = np.zeros(len(probe), int)
            for i in used:
                vote, seen = outside_votes(views, i, masks[i], probe)
                outside += vote
                visible += seen
            supported = (visible >= 0.75 * len(used)) & (outside < tolerance * visible)
            if supported.mean() > 0.5:
                return carve(views, masks, centre, up, radius, None, resolution, tolerance, warnings,
                             threads=threads)
    base = bottom_level(solid)
    if not plane:
        warnings.append(TILT_WARNING)
    if not plane or base * step > 0.4 * radius:
        low[2] += base * step
        solid[:, :, :base] = False

    # Fine grid only around the coarse shape, with its first layer on the base.
    filled = np.argwhere(solid)
    first, last = filled.min(axis=0) - 2, filled.max(axis=0) + 2
    first[2] = base if low[2] > ground else 0
    corner = np.array([low[0] + first[0] * step, low[1] + first[1] * step, low[2]])
    extent = (last - first) * step
    step = float(extent.max() / resolution)
    shape = tuple(np.ceil(extent / step).astype(int) + 1)
    foot = round(0.1 * shape[2])

    # Most blocks of voxels lie wholly inside or outside. Bounds on their votes prove which,
    # so only blocks that the surface may cross need a vote for every voxel.
    size = 4
    blocks = tuple(-(-n // size) for n in shape)
    field = np.empty([n * size for n in blocks], np.float32)
    crossed = np.empty(blocks, bool)
    # From the middle of a block to its outermost voxels.
    radius = (size - 1) / 2 * np.sqrt(3) * step

    def sort_blocks(start):
        slab = (min(4, blocks[0] - start), *blocks[1:])
        centres = grid_points(axes, centre, corner + (size - 1) / 2 * step + (start * size * step, 0, 0),
                              slab, size * step)
        least, most = np.zeros((2, len(centres)), np.float32)
        surely, possibly = np.zeros((2, len(centres)), np.int16)
        for i in used:
            low_vote, high_vote, sure, maybe = block_votes(views, i, masks[i], centres, radius)
            least += low_vote
            most += high_vote
            surely += sure
            possibly += maybe
        count = np.maximum(possibly, 1)
        least, most = least / count, most / count
        least[possibly < 0.25 * len(used)] = 1
        most[surely < 0.25 * len(used)] = 1
        # The layers near the ground also need exact votes up to the level that fills notches.
        limit = np.full(slab, tolerance, np.float32)
        limit[:, :, :foot // size + 1] = max(tolerance, 0.2)
        outside = least.reshape(slab) >= limit
        part = slice(start, start + slab[0])
        crossed[part] = ~outside & (most.reshape(slab) >= tolerance)
        value = np.where(outside, least.reshape(slab), most.reshape(slab))
        field[start * size:(start + slab[0]) * size] = value.repeat(size, 0).repeat(size, 1).repeat(size, 2)

    run_workers(sort_blocks, range(0, blocks[0], 4), threads)
    # The surface also runs between blocks and along the edge of the grid. The blur moves it by at most 3 voxels
    # and reads 3 more, so two blocks around it cover every value that counts.
    inside = field[::size, ::size, ::size] < tolerance
    crossed = nd.binary_dilation(crossed | inside & ~nd.binary_erosion(inside), np.ones((3, 3, 3)), iterations=2)
    # Notches are filled with the votes of this layer.
    crossed[:, :, foot // size] = True
    crossed = np.argwhere(crossed) * size
    offsets = np.argwhere(np.ones((size,) * 3))

    def fill_blocks(start):
        index = (crossed[start:start + 1024, None] + offsets).reshape(-1, 3)
        points = ((corner + index * step) @ axes.T + centre).astype(np.float32)
        total, visible = np.zeros(len(points), np.float32), np.zeros(len(points), np.int16)
        for i in used:
            outside, inside_frame = outside_votes(views, i, masks[i], points)
            total += outside
            visible += inside_frame
        total /= np.maximum(visible, 1)
        total[visible < 0.25 * len(used)] = 1
        field[tuple(index.T)] = total

    run_workers(fill_blocks, range(0, len(crossed), 1024), threads)
    field = field[:shape[0], :shape[1], :shape[2]]
    # Some masks lose a dark or clear edge on the ground, which leaves a notch between the points
    # that stand. Fill it from just above unless many views see through it.
    for layer in range(foot):
        level = field[:, :, layer]
        standing = np.argwhere(level < tolerance)[:, ::-1].astype(np.int32)
        if len(standing):
            between = cv2.fillConvexPoly(np.zeros(shape[:2], np.uint8), cv2.convexHull(standing), 1) > 0
            notch = between & (level < 0.2)
            level[notch] = np.minimum(level, field[:, :, foot])[notch]
    field = nd.gaussian_filter(field, 0.7, mode="nearest")
    solid, dropped = main_piece(field < tolerance)
    if dropped > 0.01:
        warnings.append(THIN_WARNING)
    field[~nd.binary_dilation(solid, iterations=2)] = 1
    field[nd.binary_fill_holes(solid) & ~solid] = 0
    field = np.pad(field, 1, constant_values=1)
    vertices, faces, _, _ = marching_cubes(field, tolerance)
    vertices = (vertices - 1) * step + corner
    return vertices, faces, (axes, centre), used, step


def smooth(vertices, faces, base, rounds):
    """Taubin smoothing that keeps the volume and a flat base."""
    n = len(vertices)
    a, b = faces.ravel(), faces[:, [1, 2, 0]].ravel()
    links = coo_matrix((np.ones(2 * len(a)), (np.r_[a, b], np.r_[b, a])), shape=(n, n)).tocsr()
    links.data[:] = 1
    degree = np.asarray(links.sum(axis=1))
    flat = vertices[:, 2] <= base + 1e-9
    vertices = vertices.copy()
    vertices[flat, 2] = base
    for _ in range(rounds):
        for factor in (0.5, -0.53):
            vertices += factor * (links @ vertices / degree - vertices)
            vertices[flat, 2] = base
    vertices[:, 2] = np.maximum(vertices[:, 2], base)
    return vertices


def largest_piece(vertices, faces):
    """Drop crumbs, bubbles and slivers, also those that touch the object along an edge."""
    edges = np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    _, edge, uses = np.unique(edges, axis=0, return_inverse=True, return_counts=True)
    plain = np.flatnonzero(uses[edge.ravel()] == 2)
    pairs = plain[np.argsort(edge.ravel()[plain], kind="stable")].reshape(-1, 2) // 3
    graph = coo_matrix((np.ones(len(pairs)), pairs.T), shape=(len(faces),) * 2)
    labels = connected_components(graph, directed=False)[1]
    used, corner = np.unique(faces[labels == np.bincount(labels).argmax()], return_inverse=True)
    return vertices[used], corner.reshape(-1, 3)


def closed_pieces(vertices, faces):
    """Number of connected pieces, or 0 if the surface is not closed."""
    edges = np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    _, uses = np.unique(edges, axis=0, return_counts=True)
    if np.any(uses != 2):
        return 0
    graph = coo_matrix((np.ones(len(edges)), edges.T), shape=(len(vertices),) * 2)
    return connected_components(graph, directed=False)[0]


def signed_volume(vertices, faces):
    """Enclosed volume in cubic mesh units, positive for outward winding."""
    a, b, c = np.asarray(vertices[faces], dtype=np.float64).transpose(1, 0, 2)
    return float(np.einsum("ij,ij->", a, np.cross(b, c)) / 6)


def build_mesh(vertices, faces, step, triangles):
    base = vertices[:, 2].min() + step
    vertices = smooth(vertices, faces, base, 15)
    # The simplifier stops at an absolute error, so millimetres would keep too many faces.
    scale = np.ptp(vertices, axis=0).max()
    # A gentle simplifier can stall just above the limit whatever the target, so later tries are firmer.
    for part, firmness in ((1, 3), (0.9, 3), (0.75, 3), (1, 5), (0.9, 5), (0.75, 7)):
        target = part * triangles
        reduced, small = vertices, faces
        if len(faces) > target:
            reduced, small = fast_simplification.simplify(
                (vertices / scale).astype(np.float32), faces.astype(np.int32), target_count=int(target), agg=firmness)
            reduced = np.asarray(reduced, np.float64) * scale
        reduced, small = largest_piece(reduced, small)
        reduced[reduced[:, 2] < base + 0.6 * step, 2] = base
        if len(small) <= triangles and closed_pieces(reduced, small) == 1:
            break
    else:
        raise ValueError("Mesh is not one closed piece")
    if signed_volume(reduced, small) < 0:
        small = small[:, ::-1]
    return reduced, small


def draw_silhouette(pixel, faces, shape):
    drawn = np.zeros(shape, np.uint8)
    for corners in np.round(pixel[faces] * 16).astype(np.int32):
        cv2.fillConvexPoly(drawn, corners, 255, shift=4)
    return drawn


def section_outline(vertices, faces, level):
    a = vertices[faces.ravel()]
    b = vertices[faces[:, [1, 2, 0]].ravel()]
    crossed = (a[:, 2] < level) != (b[:, 2] < level)
    a, b = a[crossed], b[crossed]
    part = (level - a[:, 2]) / (b[:, 2] - a[:, 2])
    return cv2.convexHull(np.float32(a[:, :2] + part[:, None] * (b - a)[:, :2]))


def trim_hidden(views, masks, frame, vertices, faces, step):
    """Remove redundant extremes of the hull while keeping the visible outline."""
    axes, origin = frame
    world = (vertices @ axes.T + origin).astype(np.float32)
    checks = []
    sample = np.unique(np.linspace(0, len(masks) - 1, 20).astype(int))
    for i in sample:
        pixel, _ = views.project(i, world)
        x, y, width, height = cv2.boundingRect(pixel)
        x1 = min(masks[i].shape[1], x + width + 2)
        y1 = min(masks[i].shape[0], y + height + 2)
        x, y = max(0, x - 2), max(0, y - 2)
        wanted = masks[i][y:y1, x:x1] > 127
        if not wanted.any() or (y == 0 and wanted[0].any()):
            continue
        offset = np.float32([x, y])
        drawn = draw_silhouette(pixel - offset, faces, wanted.shape) > 0
        covered = drawn & wanted
        if covered.sum() < 0.9 * (drawn | wanted).sum():
            continue
        top = np.flatnonzero(covered.any(axis=1))[0]
        checks.append((i, offset, covered, top, max(1, 0.001 * covered.sum())))
    if len(checks) < max(8, 0.6 * len(sample)):
        return vertices

    def fits(candidate):
        world = (candidate @ axes.T + origin).astype(np.float32)
        failed = 0
        for i, offset, covered, top, limit in checks:
            pixel, _ = views.project(i, world)
            drawn = draw_silhouette(pixel - offset, faces, covered.shape) > 0
            if (covered & ~drawn).sum() > limit or not (covered & drawn)[:top + 2].any():
                failed += 1
                if failed > len(checks) // 5:
                    return False
        return True

    def clip(points, normal, minimum):
        along = points @ normal
        high = along.max()

        def at(level):
            return points - np.maximum(0, along - level)[:, None] * normal

        if not fits(at(high - minimum)):
            return points
        low, high = along.mean(), high - minimum
        while high - low > 0.5 * step:
            middle = (low + high) / 2
            if fits(at(middle)):
                high = middle
            else:
                low = middle
        return at(high)

    roof = clip(vertices, np.array([0, 0, 1]), 2 * step)
    if roof is not vertices:
        height = roof[:, 2].max()
        # A hidden apex can be rounded, so check wall taper away from the edge of the cut.
        span = height - vertices[:, 2].min()
        lower, upper = (cv2.contourArea(section_outline(vertices, faces, height - part * span))
                        for part in (0.20, 0.10))
        radius_loss = (np.sqrt(lower) - np.sqrt(upper)) / np.sqrt(np.pi)
        if radius_loss <= 0.1 * span * np.tan(np.radians(15)):
            vertices = roof
    # A caliper direction describes a plane only where the hull has a broad, straight side.
    angle = np.radians(cv2.minAreaRect(vertices[:, :2].astype(np.float32))[2])
    right = np.array([np.cos(angle), np.sin(angle), 0])
    ahead = np.array([-right[1], right[0], 0])
    section = section_outline(vertices, faces, (vertices[:, 2].max() + vertices[:, 2].min()) / 2)[:, 0]
    for normal in (right, -right, ahead, -ahead):
        depth = section @ normal[:2]
        across = section @ [-normal[1], normal[0]]
        if np.ptp(across[depth >= depth.max() - step]) >= 0.5 * np.ptp(across):
            vertices = clip(vertices, normal, 0.5 * step)
    return vertices


def silhouette_scores(views, masks, frame, vertices, faces, warnings):
    axes, origin = frame
    world = (vertices @ axes.T + origin).astype(np.float32)
    scores, lost = [], []
    for i, mask in enumerate(masks):
        pixel, _ = views.project(i, world)
        drawn = draw_silhouette(pixel, faces, mask.shape)
        wanted = mask > 127
        scores.append(np.sum(wanted & (drawn > 0)) / max(1, np.sum(wanted | (drawn > 0))))
        margin = max(3, round(0.01 * max(mask.shape))) | 1
        near = cv2.dilate(drawn, np.ones((margin, margin), np.uint8)) > 0
        lost.append(np.sum(wanted & ~near) / max(1, wanted.sum()))
    if np.median(lost) > 0.01 and THIN_WARNING not in warnings:
        warnings.append(THIN_WARNING)
    return scores
