"""Use the known picture of a mat: find an illustrated one, and tell print from object."""

from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from geometry import grid_points

from art import DENSITY, INKS, art_files, rgb
from make_mat import FAMILY, MATS, page_of

THREADS = 4
SIDE = 720  # photos are matched at this size and followed at full size
PRINT, OBJECT = 1, 2


def tilted(picture, turn, tilt):
    """The flat picture as a camera sees it from the side, and the way back to the picture."""
    height, width = picture.shape
    c, s = np.cos(np.radians(turn)), np.sin(np.radians(turn))
    corners = np.array([(0, 0), (width, 0), (width, height), (0, height)], float)
    turned = np.array([[c, -s], [s, c]])
    low, span = (corners @ turned.T).min(axis=0), np.ptp(corners @ turned.T, axis=0)
    view = cv2.warpAffine(picture, np.c_[turned, -low], tuple(np.ceil(span).astype(int)), borderValue=255)
    if tilt > 1:
        view = cv2.resize(cv2.GaussianBlur(view, (0, 0), sigmaX=0.01, sigmaY=0.5 * tilt), None,
                          fx=1, fy=1 / tilt, interpolation=cv2.INTER_AREA)
    return view, lambda points: (points * (1, tilt) + low) @ turned


def art_features(path):
    """Feature places in page millimetres (y down) and descriptors, from several viewing angles."""
    grey = cv2.resize(cv2.imread(str(path), cv2.IMREAD_GRAYSCALE), None, fx=3 / DENSITY, fy=3 / DENSITY,
                      interpolation=cv2.INTER_AREA)
    angles = [(0, 1), *((turn, 2) for turn in range(0, 180, 45)), *((turn, 3.4) for turn in range(0, 180, 30))]

    def describe(angle):
        view, back = tilted(grey, *angle)
        keys, words = detector().detectAndCompute(view, None)
        return (back(np.array([key.pt for key in keys])) + 0.5) / 3, words

    with ThreadPoolExecutor(THREADS) as pool:
        places, words = zip(*pool.map(describe, angles))
    return np.vstack(places).astype(np.float32), np.vstack(words)


def detector():
    return cv2.SIFT_create(3000, contrastThreshold=0.02)


def spot_art(grey, places, index):
    """Rough map from page millimetres to this photo, or None."""
    shrink = min(1, SIDE / max(grey.shape))
    keys, words = detector().detectAndCompute(cv2.resize(grey, None, fx=shrink, fy=shrink,
                                                         interpolation=cv2.INTER_AREA), None)
    if words is None:
        return None
    pairs = [pair for pair in index.knnMatch(words, k=2) if len(pair) == 2]
    # The second best may be the same spot seen from another angle.
    good = [(a.queryIdx, a.trainIdx) for a, b in pairs if a.distance < 0.8 * b.distance
            or np.linalg.norm(places[a.trainIdx] - places[b.trainIdx]) < 2]
    if len(good) < 12:
        return None
    photo, page = np.array(good).T
    spots = np.float32([keys[i].pt for i in photo]) / shrink
    plane, kept = cv2.findHomography(places[page], spots, cv2.RANSAC, 4 / shrink, maxIters=3000, confidence=0.999)
    return plane if plane is not None and kept.sum() >= 12 else None


def even(grey):
    """Same local brightness and contrast everywhere, whatever the lamp and the printer did."""
    grey, box = np.float32(grey), (2 * (max(grey.shape) // 50) + 1,) * 2
    centred = grey - cv2.blur(grey, box)
    return np.uint8(np.clip(128 + 45 * centred / (np.sqrt(np.maximum(cv2.blur(centred ** 2, box), 0)) + 4), 0, 255))


def follow_art(grey, plane, art):
    """Draw the art as this photo should see it and follow its corners into the photo."""
    size = grey.shape[::-1]
    texel = plane @ np.array([[1 / DENSITY, 0, 0.5 / DENSITY], [0, 1 / DENSITY, 0.5 / DENSITY], [0, 0, 1]])
    drawn = cv2.warpPerspective(art, texel, size, flags=cv2.INTER_AREA, borderValue=255)
    inside = cv2.erode(cv2.warpPerspective(np.full_like(art, 255), texel, size), np.ones((9, 9)))
    corners = cv2.goodFeaturesToTrack(drawn, 500, 0.02, max(size) / 120, mask=inside)
    if corners is None:
        return None
    drawn = even(drawn)
    options = {"winSize": (15, 15), "maxLevel": 2 if max(size) <= SIDE else 3}
    there, seen, _ = cv2.calcOpticalFlowPyrLK(drawn, grey, corners, None, **options)
    back, again, _ = cv2.calcOpticalFlowPyrLK(grey, drawn, there, None, **options)
    good = (seen & again)[:, 0].astype(bool) & (np.linalg.norm(back - corners, axis=2)[:, 0] < 0.5)
    if good.sum() < 20:
        return None
    page, spots = cv2.perspectiveTransform(corners[good], np.linalg.inv(plane))[:, 0], there[good][:, 0]
    plane, kept = cv2.findHomography(page, spots, cv2.RANSAC, 1.5 * max(size) / SIDE)
    if plane is None or kept.sum() < 20:
        return None
    kept = kept[:, 0].astype(bool)
    return plane, page[kept], spots[kept]


def find_art(paths):
    """Like find_tags for illustrated mats: per photo the places on the mat and in the image."""
    for name, path in art_files().items():
        places, words = art_features(path)
        art = cv2.GaussianBlur(cv2.imread(str(path), cv2.IMREAD_GRAYSCALE), (0, 0), 2)
        index = cv2.FlannBasedMatcher({"algorithm": 1, "trees": 4}, {"checks": 48})
        index.add([words])
        index.train()

        def look(photo):
            grey = cv2.imread(str(photo), cv2.IMREAD_GRAYSCALE)
            plane = spot_art(grey, places, index)
            grey = even(grey)
            match = None if plane is None else follow_art(grey, plane, art)
            return match and (follow_art(grey, match[0], art) or match)

        with ThreadPoolExecutor(THREADS) as pool:
            # A few photos tell whether this mat is there at all.
            probe = [paths[i] for i in np.unique(np.linspace(0, len(paths) - 1, 8).astype(int))]
            if sum(match is not None for match in pool.map(look, probe)) < 4:
                continue
            matches = list(pool.map(look, paths))
        return name, {path: (np.column_stack([page * (1, -1), 0 * page[:, 0]]).astype(np.float32), spots)
                      for path, (_, page, spots) in ((p, m) for p, m in zip(paths, matches) if m)}
    return None, {}


class Print:
    """What the mat should look like in each photo, with ink colours measured from the photos."""

    def __init__(self, name):
        art = art_files().get(name)
        if art:
            picture = cv2.imread(str(art)).astype(np.int32)
            colours = np.array([(255, 255, 255), *(rgb(ink)[::-1] for ink in INKS)])
            miss = np.stack([np.abs(picture - colour).sum(axis=2) for colour in colours])
            self.index = miss.argmin(axis=0).astype(np.uint8)
        else:
            colours = np.array([(255, 255, 255), (0, 0, 0)])
            self.index = np.zeros([round(side * DENSITY) for side in page_of(name)[::-1]], np.uint8)
            for tag, (x, y, side) in MATS[name].items():
                n, x, y = (round(v * DENSITY) for v in (side, x, y))
                self.index[y:y + n, x:x + n] = cv2.resize(cv2.aruco.generateImageMarker(FAMILY, tag, 8), (n, n),
                                                          interpolation=cv2.INTER_NEAREST) < 128
        # Even black ink reflects about an eighth of what paper does.
        self.inks = np.float32(colours / 255 * 0.88 + 0.12)
        self.middle = np.array([page_of(name)[0] / 2, -page_of(name)[1] / 2, 0])
        self.draw()

    def draw(self):
        self.page = cv2.GaussianBlur(self.inks[self.index], (0, 0), 1.5)

    def warp(self, picture, matrix, size, flags):
        texel = np.array([[1 / DENSITY, 0, 0.5 / DENSITY], [0, -1 / DENSITY, -0.5 / DENSITY], [0, 0, 1]])
        centre = np.array([[1, 0, -0.5], [0, 1, -0.5], [0, 0, 1]])
        return cv2.warpPerspective(picture, centre @ matrix[:, [0, 1, 3]] @ texel, size, flags=flags)

    def expect(self, photo, matrix):
        """The mat as this photo should show it, where it lies, and the photo with its lighting divided out."""
        size = photo.shape[1::-1]
        drawn = np.maximum(self.warp(self.page, matrix, size, cv2.INTER_AREA), 0.03)
        inside = cv2.erode(self.warp(np.ones(self.index.shape, np.uint8), matrix, size, cv2.INTER_NEAREST),
                           np.ones((7, 7))) > 0
        return drawn, inside, np.float32(photo) / 255 / lighting(np.float32(photo) / 255, drawn, inside)

    def measure(self, shots):
        """Printers and lamps shift colours, so take each ink from the photos themselves."""
        found = [[] for _ in self.inks]
        for photo, matrix in shots:
            _, inside, bare = self.expect(photo, matrix)
            # Index 0 is paper, so shift by one to tell it from outside the page.
            index = self.warp(self.index + 1, matrix, photo.shape[1::-1], cv2.INTER_NEAREST)
            pure = inside & (cv2.erode(index, np.ones((3, 3))) == cv2.dilate(index, np.ones((3, 3))))
            for ink in range(1, len(self.inks)):
                spots = bare[pure & (index == ink + 1)]
                if len(spots) >= 30:
                    found[ink].append(np.median(spots, axis=0))
        for ink, colours in enumerate(found):
            if len(colours) >= 3:
                self.inks[ink] = np.clip(np.median(colours, axis=0), 0.03, 1)
        self.draw()

    def compare(self, photo, matrix, eye):
        """Labels for pixels that surely show the print or surely something else, and the photo without ink."""
        drawn, inside, bare = self.expect(photo, matrix)
        cell = patch(matrix, eye, self.middle)
        # Half a patch of play forgives small pose errors and curled paper.
        play = np.ones((odd(0.8 * cell),) * 2, np.uint8)
        miss = np.maximum(cv2.erode(drawn, play) - bare, bare - cv2.dilate(drawn, play)).max(axis=2)
        shade = bare.mean(axis=2) / drawn.mean(axis=2)
        shadow = (shade > 0.42) & (shade < 1.02) & (np.ptp(bare / drawn, axis=2) < 0.2)
        other = cv2.morphologyEx(np.uint8((miss > 0.22) & ~shadow & inside), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

        def mean(values):
            return cv2.blur(values, (odd(cell),) * 2)

        a, b = bare.mean(axis=2), drawn.mean(axis=2)
        spread_a, spread_b = (np.maximum(mean(v * v) - mean(v) ** 2, 1e-5) for v in (a, b))
        alike = (mean(a * b) - mean(a) * mean(b)) / np.sqrt(spread_a * spread_b)
        same = inside & (spread_b > 0.01) & (spread_a > 0.15 * spread_b) & (alike > 0.8)
        # Paper in a narrow gap between prints is mat too, unless something there looks different.
        gaps = cv2.morphologyEx(np.uint8(same), cv2.MORPH_CLOSE, np.ones((odd(1.6 * cell),) * 2, np.uint8)) > 0
        same |= gaps & inside & (miss < 0.1)
        labels = np.where(same, PRINT, np.where(other > 0, OBJECT, 0)).astype(np.uint8)
        soft = cv2.GaussianBlur(np.float32(same), (0, 0), 1)[..., None]
        clean = np.float32(photo) * (1 - soft) + np.minimum(np.float32(photo) / np.maximum(drawn, 0.12), 255) * soft
        return labels, clean.astype(np.uint8)


def odd(value):
    return max(3, int(value) | 1)


def patch(matrix, eye, target):
    """Five millimetres near the target, in pixels."""
    return 5 * np.linalg.norm(np.cross(matrix[0, :3], matrix[2, :3])) / np.linalg.norm(eye - target)


def lighting(photo, drawn, inside):
    """Smooth brightness of bare paper over the whole photo, per channel."""
    height, width = inside.shape
    y, x = np.nonzero(inside & (drawn.min(axis=2) > 0.8))
    step = max(1, len(y) // 20000)
    y, x = y[::step], x[::step]

    def terms(u, v):
        return np.stack([np.ones_like(u), u, v, u * u, u * v, v * v], axis=-1)

    if len(y) < 200:
        return np.float32(1)
    basis, paper = terms(x / width - 0.5, y / height - 0.5), photo[y, x] / drawn[y, x]
    good = paper.max(axis=1) > np.quantile(paper.max(axis=1), 0.4)
    for _ in range(4):
        fit = np.linalg.lstsq(basis[good], paper[good], rcond=None)[0]
        level = basis @ fit
        near = np.abs(paper - level).mean(axis=1) < 0.1 * level.mean(axis=1)
        if near.sum() < 100:
            break
        good = near
    v, u = np.mgrid[:height, :width].astype(np.float32)
    return np.maximum(terms(u / width - 0.5, v / height - 0.5) @ np.float32(fit), 0.05)


def locate_on_print(views, folder, aim):
    """Crop around regions that cover the print consistently above the mat."""
    low, high = views.points.min(axis=0), views.points.max(axis=0)
    short_side = min((high - low)[:2])
    axis = np.float32([[*aim[:2], 0], [*aim[:2], short_side / 2]])
    matches = []
    for i in np.linspace(0, len(views.names) - 1, min(24, len(views.names)), dtype=int):
        known = cv2.imread(str((folder / views.names[i]).with_suffix(".png")), cv2.IMREAD_GRAYSCALE)
        if known is None:
            continue
        height, width = known.shape
        _, _, stats, centroids = cv2.connectedComponentsWithStats(np.uint8(known == OBJECT))
        x, y, w, h, area = stats.T
        keep = np.flatnonzero((x > 0) & (y > 0) & (x + w < width) & (y + h < height)
                              & (area > 0.0004 * known.size))
        if not len(keep):
            continue
        target, _ = views.project(i, axis)
        along = target[1] - target[0]
        offset = centroids[keep] - target[0]
        fraction = np.clip(offset @ along / max(along @ along, 1), 0, 1)
        distance = np.linalg.norm(offset - fraction[:, None] * along, axis=1)
        cell = patch(views.matrices[i], views.eyes[i], axis.mean(axis=0))
        best = keep[np.argmax(area[keep] / (1 + (distance / (4 * cell)) ** 2))]
        if area[best] < 0.001 * known.size:
            continue
        lower = stats[keep, :2]
        upper = lower + stats[keep, 2:4]
        best_lower = stats[best, :2]
        best_upper = best_lower + stats[best, 2:4]
        gap = np.maximum(best_lower - upper, lower - best_upper).max(axis=1)
        nearby = (gap <= 2 * cell) & (area[keep] >= 0.03 * area[best])
        matches.append((i, lower[nearby].min(axis=0), upper[nearby].max(axis=0), cell))
    if len(matches) < 5:
        return None
    # Compare apparent sizes at the same scale to drop partial views and stray foreground.
    typical = np.median([(upper - lower) / cell for _, lower, upper, cell in matches], axis=0)
    matches = [(i, lower, upper, cell) for i, lower, upper, cell in matches
               if np.all(((upper - lower) / cell >= 0.6 * typical)
                         & ((upper - lower) / cell <= 1.6 * typical))]
    if len(matches) < 5:
        return None
    step = short_side / 48
    high[2] = max((high - low)[:2])
    points = grid_points(np.eye(3), np.zeros(3), low, np.ceil((high - low) / step).astype(int) + 1, step)
    count = np.zeros(len(points), np.uint8)
    for i, lower, upper, cell in matches:
        pad = 0.1 * (upper - lower)
        # From low angles the top can project beyond the mat, where there are no labels.
        offset = views.eyes[i] - axis[0]
        elevation = offset[2] / np.linalg.norm(offset)
        lower = lower - pad - [0, max(0, 0.55 - elevation) * 12 * cell]
        upper = upper + pad
        pixel, depth = views.project(i, points)
        count += (depth > 0) & ((pixel >= lower) & (pixel <= upper)).all(axis=1)
    rough = points[count > 0.75 * len(matches)]
    if len(rough) < 20:
        return None
    centre = (rough.min(axis=0) + rough.max(axis=0)) / 2
    return centre, float(np.linalg.norm(rough - centre, axis=1).max()), rough


def trust_print(masks, views, folder, target, *, tight=False):
    """Correct masks where the comparison is sure: drop the print, add what covers it."""
    result = []
    for mask, name, matrix, eye in zip(masks, views.names, views.matrices, views.eyes):
        labels = cv2.imread(str((folder / name).with_suffix(".png")), cv2.IMREAD_GRAYSCALE)
        cell = patch(matrix, eye, target)
        mask = np.where(labels == PRINT, 0, mask).astype(np.uint8)
        if tight:
            # A foreground region on the paper can touch the object without belonging to it.
            mask[(mask >= 64) & (labels == OBJECT)] = 255
        else:
            near = cv2.dilate(np.uint8(mask > 127), np.ones((odd(1.5 * cell),) * 2)) > 0
            _, pieces = cv2.connectedComponents(np.uint8(labels == OBJECT))
            touching = np.unique(pieces[near & (pieces > 0)])
            mask[np.isin(pieces, touching[touching > 0])] = 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((odd(0.8 * cell),) * 2, np.uint8))
        count, pieces, stats, _ = cv2.connectedComponentsWithStats(np.uint8(mask > 127))
        if count > 1:
            largest = 1 + stats[1:, cv2.CC_STAT_AREA].argmax()
            mask[cv2.dilate(np.uint8(pieces == largest), np.ones((5, 5))) == 0] = 0
        result.append(mask)
    return result
