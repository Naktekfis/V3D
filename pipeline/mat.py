"""Fast camera poses from a printed tracking mat, when one lies under the object."""

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from geometry import Views

# The image holds make_mat.py beside this file, a checkout has it in mat/.
sys.path.append(str(Path(__file__).resolve().parents[1] / "mat"))
from make_mat import FAMILY, MATS, SQUARES, page_of
from printed import THREADS, Print, find_art

UP = np.array([0.0, 0.0, 1.0])
MIN_TAGS = 2
CALIBRATION_VIEWS = 40


def tag_corners(x, y, side):
    """Clockwise from the top left like the detector, page y turned so that z is up."""
    return np.array([(x, -y, 0), (x + side, -y, 0), (x + side, -y - side, 0), (x, -y - side, 0)], np.float32)


def find_tags(paths):
    """Per photo the corners on the mat and in the image, for the mat seen most."""
    options = cv2.aruco.DetectorParameters()
    options.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    detector = cv2.aruco.ArucoDetector(FAMILY, options)
    seen = []
    for path in paths:
        corners, ids, _ = detector.detectMarkers(cv2.imread(str(path), cv2.IMREAD_GRAYSCALE))
        seen.append({} if ids is None else dict(zip(ids.ravel().tolist(), corners)))
    name = max(MATS, key=lambda mat: sum(len(MATS[mat].keys() & tags) for tags in seen))
    found = {}
    for path, tags in zip(paths, seen):
        known = sorted(MATS[name].keys() & tags)
        if len(known) >= MIN_TAGS:
            found[path] = (np.concatenate([tag_corners(*MATS[name][k]) for k in known]),
                           np.concatenate([tags[k].reshape(4, 2) for k in known]).astype(np.float32))
    return name, found


def calibrate(found, size):
    """One camera for all photos, refitted without the corners that disagree."""
    views = list(found.values())
    views = [views[i] for i in np.unique(np.linspace(0, len(views) - 1, CALIBRATION_VIEWS).astype(int))]
    guess = 0.8 * max(size)
    camera, bend = np.array([[guess, 0, size[0] / 2], [0, guess, size[1] / 2], [0, 0, 1.0]]), np.zeros(5)
    flags = (cv2.CALIB_USE_INTRINSIC_GUESS | cv2.CALIB_FIX_ASPECT_RATIO | cv2.CALIB_FIX_PRINCIPAL_POINT
             | cv2.CALIB_ZERO_TANGENT_DIST | cv2.CALIB_FIX_K2 | cv2.CALIB_FIX_K3)
    for _ in range(3):
        _, camera, bend, turns, shifts = cv2.calibrateCamera(
            [v[0] for v in views], [v[1] for v in views], size, camera, bend, flags=flags)
        kept = []
        for (mat, image), turn, shift in zip(views, turns, shifts):
            good = agreeing(mat, image, turn, shift, camera, bend)
            if good.sum() >= 4 * MIN_TAGS:
                kept.append((mat[good], image[good]))
        if len(kept) < 8:
            return None
        views = kept
    return camera, bend


def misses(mat, image, turn, shift, camera, bend):
    return np.linalg.norm(cv2.projectPoints(mat, turn, shift, camera, bend)[0][:, 0] - image, axis=1)


def agreeing(mat, image, turn, shift, camera, bend):
    miss = misses(mat, image, turn, shift, camera, bend)
    return miss < max(1.0, 3 * np.median(miss))


def erase_prints(photo, matrix, prints):
    """Paint uncovered black prints paper white."""
    grey = cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY)
    along = np.linspace(0.15, 0.85, 8)
    for x, y, side in prints:
        # Samples just inside and just outside the four edges, then the corners.
        rings = [[(along, 0 * along + edge), (along, 0 * along + 1 - edge),
                  (0 * along + edge, along), (0 * along + 1 - edge, along)] for edge in (0.06, -0.1)]
        u, v = np.array(rings).transpose(2, 0, 1, 3).reshape(2, -1)
        spots = np.column_stack([x + side * u, -y - side * v, 0 * u])
        pixel = np.vstack([spots, tag_corners(x, y, side)]) @ matrix[:, :3].T + matrix[:, 3]
        pixel = np.int32(np.round(pixel[:, :2] / pixel[:, 2:] - 0.5))
        column, row = pixel[:-4].T
        if pixel.min() < 0 or (pixel.max(axis=0) >= photo.shape[1::-1]).any():
            continue
        inside, outside = grey[row, column].reshape(2, -1)
        ink, paper = np.median(inside), np.median(outside)
        middle = (ink + paper) / 2
        # The object cannot cover part of a print without crossing its edge; blur may spoil a few samples.
        if paper - ink > 20 and max(np.sum(inside >= middle), np.sum(outside <= middle)) <= 3:
            colour = np.median(photo[row, column][len(inside):], axis=0).tolist()
            cv2.fillConvexPoly(photo, pixel[-4:], colour)
            cv2.polylines(photo, [pixel[-4:]], True, colour, 3)


def mat_poses(work, count):
    """Views in millimetres with the mat on z=0, undistorted photos and the mat's name.

    For mats with a blank middle work/known holds what trust_print needs, one picture per photo.
    Returns None when the mat is missing or too rarely seen to trust.
    """
    paths = sorted((work / "images").glob("*.jpg"))
    name, found = find_tags(paths)
    enough = max(12, 0.7 * count)
    if len(found) < enough:
        name, found = find_art(paths)
    sizes = {cv2.imread(str(path)).shape[1::-1] for path in found}
    if len(found) < enough or len(sizes) != 1:
        return None
    size = sizes.pop()
    result = calibrate(found, size)
    if not result:
        return None
    camera, bend = result
    # Only pixels that exist everywhere, so masks never meet a black border.
    flat, _ = cv2.getOptimalNewCameraMatrix(camera, bend, size, 0)
    matrix = flat + [[0, 0, 0.5], [0, 0, 0.5], [0, 0, 0]]
    prints = [*MATS.get(name, {}).values(), *((x, y, 40.0) for x, y in SQUARES if name.startswith("c"))]
    target = work / "flat"
    target.mkdir()
    names, rotations, eyes, matrices, errors = [], [], [], [], []
    for path, (mat, image) in found.items():
        # The RANSAC variant is unstable on a plane; wrong tag ids are rare enough to trim.
        ok, turn, shift = cv2.solvePnP(mat, image, camera, bend)
        if not ok:
            continue
        for _ in range(2):
            good = agreeing(mat, image, turn, shift, camera, bend)
            if good.sum() < 4 * MIN_TAGS:
                break
            turn, shift = cv2.solvePnPRefineLM(mat[good], image[good], camera, bend, turn, shift)
        error = np.median(misses(mat, image, turn, shift, camera, bend))
        rotation = cv2.Rodrigues(turn)[0]
        eye = -rotation.T @ shift[:, 0]
        if good.sum() < 4 * MIN_TAGS or error > 3 or eye[2] <= 0:
            continue
        view = matrix @ np.column_stack([rotation, shift])
        photo = cv2.undistort(cv2.imread(str(path)), camera, bend, None, flat)
        cv2.imwrite(str(target / path.name), photo, [cv2.IMWRITE_JPEG_QUALITY, 98])
        names.append(path.name)
        rotations.append(rotation)
        eyes.append(eye)
        matrices.append(view)
        errors.append(error)
    if len(names) < enough:
        return None
    width, height = page_of(name)
    views = Views(names, np.array(rotations), np.array(eyes), np.array(matrices),
                  np.array([(0, 0, 0), (width, 0, 0), (width, -height, 0), (0, -height, 0)], float), float(np.mean(errors)))
    clear_mat(views, target, name, prints)
    return views, target, name


def clear_mat(views, folder, name, prints):
    """Take the prints out of the photos, or the segmentation takes them for part of the object."""
    shots = [(folder / photo, view, eye) for photo, view, eye in zip(views.names, views.matrices, views.eyes)]
    # Around a dark object, only a mat without print next to it can be told apart.
    known = Print(name) if name not in MATS or "tengah-kosong" in name else None
    if known:
        (folder.parent / "known").mkdir()
        few = np.unique(np.linspace(0, len(shots) - 1, 8).astype(int))
        known.measure((cv2.imread(str(shots[i][0])), shots[i][1]) for i in few)

    def compare(shot):
        photo = cv2.imread(str(shot[0]))
        labels, clean = known.compare(photo, *shot[1:]) if known else (None, None)
        # Tags have edges to test, which is safer than the comparison.
        return labels, photo if name in MATS else clean

    with ThreadPoolExecutor(THREADS) as pool:
        for (path, view, _), (labels, photo) in zip(shots, pool.map(compare, shots)):
            erase_prints(photo, view, prints)
            cv2.imwrite(str(path), photo, [cv2.IMWRITE_JPEG_QUALITY, 95])
            if known:
                cv2.imwrite(str((folder.parent / "known" / path.name).with_suffix(".png")), labels)
