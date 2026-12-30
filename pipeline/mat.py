"""Fast camera poses from a printed tracking mat, when one lies under the object."""

import sys
from pathlib import Path

import cv2
import numpy as np

from geometry import Views

# The image holds make_mat.py beside this file, a checkout has it in mat/.
sys.path.append(str(Path(__file__).resolve().parents[1] / "mat"))
from make_mat import FAMILY, MATS, SQUARES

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
    """Paint uncovered black prints paper white, or the segmentation takes them for part of the object."""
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

    Returns None when the mat is missing or too rarely seen to trust.
    """
    paths = sorted((work / "images").glob("*.jpg"))
    name, found = find_tags(paths)
    enough = max(12, 0.7 * count)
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
    prints = [*MATS[name].values(), *((x, y, 40.0) for x, y in SQUARES if name.startswith("c"))]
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
        erase_prints(photo, view, prints)
        cv2.imwrite(str(target / path.name), photo, [cv2.IMWRITE_JPEG_QUALITY, 95])
        names.append(path.name)
        rotations.append(rotation)
        eyes.append(eye)
        matrices.append(view)
        errors.append(error)
    if len(names) < enough:
        return None
    points = np.concatenate([tag_corners(*tag) for tag in MATS[name].values()]).astype(float)
    return Views(names, np.array(rotations), np.array(eyes), np.array(matrices), points,
                 float(np.mean(errors))), target, name
