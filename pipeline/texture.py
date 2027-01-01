"""UV charts and a blended, occlusion-aware texture bake."""

import cv2
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from geometry import run_workers

GUTTER = 3


def face_normals(vertices, faces):
    a, b, c = vertices[faces].transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    return normals / np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-30)


def vertex_normals(vertices, faces):
    a, b, c = vertices[faces].transpose(1, 0, 2)
    normals = np.zeros_like(vertices)
    np.add.at(normals, faces.ravel(), np.repeat(np.cross(b - a, c - a), 3, axis=0))
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    return np.where(lengths > 0, normals / np.maximum(lengths, 1e-30), (0, 0, 1))


def face_links(faces):
    """Pairs of faces that share an edge of a closed mesh."""
    edges = np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    order = np.lexsort(edges.T)
    return np.repeat(np.arange(len(faces)), 3)[order].reshape(-1, 2)


def charts(vertices, faces):
    """Split the surface into flat projections that do not overlap themselves."""
    links = face_links(faces)
    normals = face_normals(vertices, faces)
    score = np.column_stack([normals, -normals])
    side = score.argmax(axis=1)
    for _ in range(4):
        # Follow the neighbours near a tie, which removes ragged chart borders.
        votes = score.copy()
        np.add.at(votes, links[:, 0], 0.15 * np.eye(6)[side[links[:, 1]]])
        np.add.at(votes, links[:, 1], 0.15 * np.eye(6)[side[links[:, 0]]])
        side = np.where(score > 0.35, votes, -9).argmax(axis=1)

    size = np.ptp(vertices, axis=0).max()
    pending = np.arange(len(faces))
    result = []
    while len(pending):
        index = np.full(len(faces), -1)
        index[pending] = np.arange(len(pending))
        pair = index[links]
        pair = pair[(pair >= 0).all(axis=1) & (side[links[:, 0]] == side[links[:, 1]])]
        _, labels = connected_components(
            coo_matrix((np.ones(len(pair)), pair.T), shape=(len(pending),) * 2), directed=False)
        order = np.argsort(labels, kind="stable")
        later = []
        for members in np.split(pending[order], np.flatnonzero(np.diff(labels[order])) + 1):
            axis = side[members[0]]
            # Axes in this order keep the winding of every side counter-clockwise.
            flat = vertices[:, [(axis + 1) % 3, (axis + 2) % 3]] * ((1 if axis < 3 else -1), 1)
            corners = flat[faces[members]]
            pixels = np.round((corners - corners.min(axis=(0, 1))) / size * 1000 * 16).astype(np.int32)
            # Draw smaller triangles so that shared edges do not count as overlap.
            pixels = np.round(pixels.mean(axis=1, keepdims=True) * 0.3 + pixels * 0.7).astype(np.int32)
            owner = np.zeros((pixels[..., 1].max() // 16 + 2, pixels[..., 0].max() // 16 + 2), np.uint8)
            keep = np.ones(len(members), bool)
            for k, triangle in enumerate(pixels):
                x0, y0 = triangle.min(axis=0) // 16
                x1, y1 = triangle.max(axis=0) // 16 + 2
                patch = np.zeros((y1 - y0, x1 - x0), np.uint8)
                cv2.fillConvexPoly(patch, triangle - np.array([x0, y0]) * 16, 1, shift=4)
                window = owner[y0:y1, x0:x1]
                if np.sum(window & patch) > 0.4 * patch.sum() and patch.sum() > 6:
                    keep[k] = False
                else:
                    window |= patch
            later.append(members[~keep])
            result.append((members[keep], corners[keep]))
        pending = np.concatenate(later)
    return result


def unwrap(vertices, faces, edge):
    """Returns pixel UVs per face corner in a square atlas of the given edge."""
    parts = charts(vertices, faces)
    boxes = np.array([np.ptp(c.reshape(-1, 2), axis=0) for _, c in parts])
    turn = boxes[:, 0] > boxes[:, 1]
    boxes[turn] = boxes[turn][:, ::-1]
    order = np.argsort(-boxes[:, 1])

    def pack(scale):
        x = y = shelf = 0
        places = np.empty((len(parts), 2))
        for k in order:
            width, height = np.ceil(boxes[k] * scale) + 2 * GUTTER + 1
            if x + width > edge:
                x, y, shelf = 0, y + shelf, 0
            if x + width > edge or y + height > edge:
                return None
            places[k] = x + GUTTER, y + GUTTER
            x, shelf = x + width, max(shelf, height)
        return places

    low, high = 0.0, edge / boxes.max()
    for _ in range(24):
        middle = (low + high) / 2
        low, high = (middle, high) if pack(middle) is not None else (low, middle)
    places = pack(low)
    if low == 0 or places is None:
        raise ValueError("UV charts do not fit the atlas")
    uv = np.empty((len(faces), 3, 2), np.float32)
    for k, (members, corners) in enumerate(parts):
        local = (corners - corners.min(axis=(0, 1))) * low
        if turn[k]:
            # Rotate by a quarter turn, a plain swap would mirror the chart.
            local = np.stack([local[..., 1].max() - local[..., 1], local[..., 0]], axis=-1)
        uv[members] = local + places[k]
    return uv


def rasterize(uv, edge):
    """Face index and barycentric weights for each atlas texel, with a small bleed."""
    owner = np.full((edge, edge), -1, np.int32)
    weights = np.zeros((edge, edge, 3), np.float32)
    inside = np.full((edge, edge), -np.inf, np.float32)
    for k, (a, b, c) in enumerate(uv):
        area = (b[0]-a[0]) * (c[1]-a[1]) - (b[1]-a[1]) * (c[0]-a[0])
        if abs(area) < 1e-9:
            continue
        x0, y0 = np.maximum(np.floor(np.minimum(np.minimum(a, b), c)).astype(int) - 1, 0)
        x1, y1 = np.minimum(np.ceil(np.maximum(np.maximum(a, b), c)).astype(int) + 2, edge)
        x, y = np.arange(x0, x1), np.arange(y0, y1)[:, None]
        v = ((x-a[0]) * (c[1]-a[1]) - (y-a[1]) * (c[0]-a[0])) / area
        w = ((b[0]-a[0]) * (y-a[1]) - (b[1]-a[1]) * (x-a[0])) / area
        bary = np.stack([1 - v - w, v, w], axis=-1)
        # Distance to the triangle in texels, so bleed is equal for all shapes.
        sides = np.linalg.norm([c - b, a - c, b - a], axis=1)
        depth = np.min(bary * abs(area) / np.maximum(sides, 1e-9), axis=-1)
        window = inside[y0:y1, x0:x1]
        better = (depth > -1.2) & (depth > window) & (window < 0)
        window[better] = depth[better]
        owner[y0:y1, x0:x1][better] = k
        weights[y0:y1, x0:x1][better] = bary[better]
    return owner, weights


def sample(image, pixel):
    if not len(pixel):
        return np.empty((0, 1 if image.ndim == 2 else image.shape[2]), image.dtype)
    maps = np.pad(pixel, ((0, -len(pixel) % 1024), (0, 0))).reshape(-1, 1024, 2).astype(np.float32)
    values = cv2.remap(image, maps, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return values.reshape(len(maps) * 1024, -1)[:len(pixel)]


def vertex_links(faces, count):
    a, b = faces.ravel(), faces[:, [1, 2, 0]].ravel()
    links = coo_matrix((np.ones(2 * len(a), np.float32), (np.r_[a, b], np.r_[b, a])), shape=(count, count)).tocsr()
    links.data[:] = 1
    return links


def spread(colours, known, links):
    """Diffuse vertex colours over the surface into vertices nobody saw."""
    if not known.any():
        raise ValueError("No surface was seen by any camera")
    colours = np.where(known[:, None], colours, 0).astype(np.float64)
    # Grow outwards first so the averaging below starts from nearby colours.
    ready = known.copy()
    while not ready.all():
        count = links @ ready.astype(np.float64)
        front = ~ready & (count > 0)
        if not front.any():
            raise ValueError("Mesh is not connected")
        colours[front] = (links @ colours)[front] / count[front, None]
        ready |= front
    degree = np.asarray(links.sum(axis=1))
    for _ in range(300):
        colours[~known] = (links @ colours / degree)[~known]
    return colours


def balance(colours, quality):
    """Per-view colour gains that make views agree where they see the same surface."""
    known = quality > 0
    logs = np.log(np.maximum(colours, 4))
    gains = np.zeros((logs.shape[0], 1, 3))
    for _ in range(10):
        weight = quality[..., None]
        target = ((logs + gains) * weight).sum(axis=0) / np.maximum(weight.sum(axis=0), 1e-9)
        for i, mask in enumerate(known):
            if mask.sum() >= 20:
                gains[i, 0] = np.median(target[mask] - logs[i, mask], axis=0)
        gains -= gains.mean(axis=0)
    return np.exp(gains.clip(-0.7, 0.7)).astype(np.float32)


def choose_views(quality, links):
    """Give neighbouring vertices the same source photo where that costs little.

    Averaging many photos blurs lettering, so each region takes one photo and
    only the borders between regions are blended. Returns views by vertices.
    """
    score = quality / max(1e-9, quality.max())
    reached = score.max(axis=0)
    label = np.full(score.shape[1], -1)
    while np.any(open_ := (label < 0) & (reached > 0)):
        # The photo that suits most of what is left takes all of it at once.
        suits = open_ & (score > 0.45 * reached)
        view = np.where(suits, score, 0).sum(axis=1).argmax()
        label[suits[view]] = view
    label[label < 0] = 0
    columns = np.arange(score.shape[1])
    degree = np.asarray(links.sum(axis=1)).ravel()
    for _ in range(5):
        # Straighten ragged region borders.
        one_hot = np.zeros_like(score)
        one_hot[label, columns] = 1
        label = np.where(score > 0, score + 3 * (links @ one_hot.T).T / degree, -1).argmax(axis=0)
    share = np.zeros_like(score)
    share[label, columns] = 1
    for _ in range(2):
        share = 0.5 * share + 0.5 * (links @ share.T).T / degree
    share *= score > 0
    return share / np.maximum(share.sum(axis=0), 1e-9)


def photo_pixels(pixel, depth, shape):
    height, width = shape[:2]
    return ((depth > 0) & (pixel[:, 0] >= 0) & (pixel[:, 0] <= width - 1)
            & (pixel[:, 1] >= 0) & (pixel[:, 1] <= height - 1))


def depth_cells(pixel, width):
    return (pixel[:, 1] * (1 / 6)).astype(int) * (width // 6 + 1) + (pixel[:, 0] * (1 / 6)).astype(int)


def safe_mask(mask):
    # Stay off the silhouette edge, where the background bleeds in.
    margin = max(3, round(0.006 * max(mask.shape))) | 1
    return cv2.erode(mask, np.ones((margin, margin), np.uint8))


def visible(views, i, mask, photo, points, normals, texels, tolerance):
    """Quality of view i for each vertex and the depth buffer for the texels."""
    height, width = mask.shape
    bounds = min(height, photo.shape[0]), min(width, photo.shape[1])
    # Atlas texels cover the surface densely enough to act as a depth buffer.
    pixel, depth = views.project(i, texels)
    at = photo_pixels(pixel, depth, bounds)
    nearest = np.full((height // 6 + 1) * (width // 6 + 1), np.inf, np.float32)
    np.minimum.at(nearest, depth_cells(pixel[at], width), depth[at])
    pixel, depth = views.project(i, points)
    at = np.flatnonzero(photo_pixels(pixel, depth, bounds))
    key = depth_cells(pixel[at], width)
    ray = views.eyes[i].astype(np.float32) - points[at]
    facing = np.einsum("ij,ij->i", ray, normals[at]) / np.linalg.norm(ray, axis=1)
    good = ((depth[at] < nearest[key] + tolerance) & (facing > 0.2)
            & (sample(safe_mask(mask), pixel[at])[:, 0] > 127))
    quality = np.zeros(len(points), np.float32)
    # Facing decides first, then how many photo pixels the surface gets.
    quality[at[good]] = facing[good] ** 3 * views.focal(i) / depth[at[good]]
    return quality, pixel, nearest


def bake(views, images, masks, used, frame, vertices, faces, edge, threads=1):
    """Returns atlas, UVs per face corner, and the share of surface texels seen."""
    axes, origin = frame
    uv = unwrap(vertices, faces, edge)
    owner, weights = rasterize(uv, edge)
    rows, columns = np.nonzero(owner >= 0)
    corners, weight = faces[owner[rows, columns]], weights[rows, columns]
    del owner, weights
    world = (vertices @ axes.T + origin).astype(np.float32)
    normals = (vertex_normals(vertices, faces) @ axes.T).astype(np.float32)
    texels = np.einsum("ni,nij->nj", weight, world[corners])
    tolerance = 0.02 * np.ptp(vertices, axis=0).max()
    links = vertex_links(faces, len(vertices))

    quality = np.zeros((len(used), len(vertices)), np.float32)
    colours = np.zeros((len(used), len(vertices), 3), np.float32)
    depths = [None] * len(used)

    def look(job):
        k, i = job
        photo = cv2.imread(str(images / views.names[i]))
        quality[k], pixel, nearest = visible(views, i, masks[i], photo, world, normals, texels, tolerance)
        depths[k] = nearest
        # Compare views on blurred photos, which tolerates small misalignment.
        seen = quality[k] > 0
        colours[k, seen] = sample(cv2.GaussianBlur(photo, (0, 0), 3), pixel[seen])

    jobs = list(enumerate(used))
    run_workers(look, jobs, threads)
    gains = balance(colours, quality)
    share = choose_views(quality, links)
    known = quality.max(axis=0) > 0
    base = spread(np.einsum("vn,vnc->nc", share, colours * gains), known, links).astype(np.float32)

    colour = np.zeros((len(texels), 3), np.float32)
    total = np.zeros(len(texels), np.float32)
    painted = {}

    def paint(job):
        k, i = job
        amount = np.einsum("ni,ni->n", weight, share[k][corners])
        at = np.flatnonzero(amount > 1e-3)
        if not len(at):
            return
        photo = cv2.imread(str(images / views.names[i]))
        mask = masks[i]
        pixel, depth = views.project(i, texels[at])
        bounds = min(mask.shape[0], photo.shape[0]), min(mask.shape[1], photo.shape[1])
        within = photo_pixels(pixel, depth, bounds)
        at, pixel, depth = at[within], pixel[within], depth[within]
        good = ((depth < depths[k][depth_cells(pixel, mask.shape[1])] + tolerance)
                & (sample(safe_mask(mask), pixel)[:, 0] > 127))
        at = at[good]
        painted[k] = at, amount[at, None] * gains[k] * sample(photo, pixel[good]), amount[at]

    # Add a few photos at a time and in order, so memory stays low and the sums never change.
    for start in range(0, len(jobs), 8):
        run_workers(paint, jobs[start:start + 8], threads)
        for k in sorted(painted):
            at, light, amount = painted.pop(k)
            colour[at] += light
            total[at] += amount
    # Fade in diffuse colour without copying three vertex colours per atlas texel at once.
    del depths
    for start in range(0, len(total), 65536):
        part = slice(start, start + 65536)
        missing = (1 - total[part].clip(0, 1))[:, None]
        colour[part] += missing * np.einsum("ni,nij->nj", weight[part], base[corners[part]])
    atlas = np.zeros((edge, edge, 3), np.uint8)
    atlas[rows, columns] = colour.clip(0, 255)
    # Fill gutters so mipmaps and JPEG blocks do not pull in black.
    empty = np.ones((edge, edge), np.uint8)
    empty[rows, columns] = 0
    _, labels = cv2.distanceTransformWithLabels(empty, cv2.DIST_L2, 3, labelType=cv2.DIST_LABEL_PIXEL)
    lookup = np.zeros((labels.max() + 1, 3), np.uint8)
    lookup[labels[rows, columns]] = atlas[rows, columns]
    return lookup[labels], (uv + 0.5) / edge, float((total > 0.5).mean())
