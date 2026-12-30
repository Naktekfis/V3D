"""Judge a handheld capture: which photos to use, and what to improve next time."""

import cv2
import numpy as np

from geometry import arc_degrees, level_axes


def angles(views, centre, up):
    """Azimuth and elevation of each camera in degrees, and its distance."""
    offset = views.eyes - centre
    distance = np.linalg.norm(offset, axis=1)
    side = offset @ level_axes(up, offset)
    azimuth = np.degrees(np.arctan2(side[:, 1], side[:, 0]))
    azimuth[np.linalg.norm(side[:, :2], axis=1) <= 1e-9 * distance] = np.nan
    elevation = np.degrees(np.arcsin((side[:, 2] / np.maximum(distance, 1e-9)).clip(-1, 1)))
    return azimuth, elevation, distance


def pick_views(views, images, centre, radius, limit):
    """Spread the photos over the angles seen, preferring sharp, whole, close ones.

    Time says little about angle when a hand sets the pace, and a second loop
    should improve the choice instead of doubling the work.
    """
    if limit <= 0 or len(views.names) <= limit:
        return np.arange(max(0, min(limit, len(views.names))))
    sharpness, whole, size = [], [], []
    for i, name in enumerate(views.names):
        photo = cv2.imread(str(images / name), cv2.IMREAD_GRAYSCALE)
        with np.errstate(divide="ignore", invalid="ignore"):
            pixel, depth = views.project(i, centre[None].astype(np.float32))
        if not np.isfinite(pixel).all() or not np.isfinite(depth[0]) or depth[0] <= 0:
            sharpness.append(0)
            whole.append(0)
            size.append(0)
            continue
        half = radius * views.focal(i) / depth[0]
        low, high = pixel[0] - half, pixel[0] + half
        x0, y0 = np.maximum(low, 0).astype(int)
        x1, y1 = np.minimum(high, photo.shape[::-1]).astype(int)
        shown = max(0, x1 - x0) * max(0, y1 - y0)
        whole.append(shown / (2 * half) ** 2)
        size.append(half)
        patch = photo[y0:y1, x0:x1] if shown > 400 else np.zeros((8, 8), np.uint8)
        # Compare at one object size, or close photos would always look blurry.
        patch = cv2.resize(patch, (256, 256), interpolation=cv2.INTER_AREA)
        sharpness.append(cv2.Laplacian(patch, cv2.CV_32F).var())
    sharpness, whole, size = map(np.array, (sharpness, whole, size))
    quality = ((sharpness / max(1e-6, np.median(sharpness))).clip(0.3, 1.2) * whole ** 2
               * (size / max(1e-6, np.median(size))).clip(0.6, 1.2))
    quality[~np.isfinite(quality)] = 0
    rays = views.eyes - centre
    rays[~np.isfinite(rays).all(axis=1)] = 0
    rays /= np.maximum(np.linalg.norm(rays, axis=1, keepdims=True), 1e-9)
    apart = np.degrees(np.arccos((rays @ rays.T).clip(-1, 1)))
    chosen = [int(quality.argmax())]
    while len(chosen) < limit:
        gain = apart[:, chosen].min(axis=1) * quality
        gain[chosen] = -1
        chosen.append(int(gain.argmax()))
    return np.sort(chosen)


def describe(views, sizes, frame, vertices, iou, kind, registered, *, video_quality=None, used=None):
    """The `capture` block of metrics.json."""
    axes, origin = frame
    middle = (vertices.min(axis=0) + vertices.max(axis=0)) / 2 @ axes.T + origin
    azimuth, elevation, distance = angles(views, middle, axes[:, 2])
    # Distance travelled, since people also turn back halfway.
    turns = np.abs(np.diff(np.unwrap(np.radians(azimuth[np.isfinite(azimuth)])))).sum() / (2 * np.pi)
    world = (vertices @ axes.T + origin).astype(np.float32)
    cropped = []
    for i, (width, height) in enumerate(sizes):
        pixel, _ = views.project(i, world)
        cropped.append(np.mean(((pixel < 0) | (pixel > (width - 1, height - 1))).any(axis=1)) > 0.01)
    recorded_arc = round(arc_degrees(views, middle, axes[:, 2]), 1)
    used_arc = round(arc_degrees(used, middle, axes[:, 2]), 1) if used is not None else recorded_arc
    result = {
        "arc_deg": recorded_arc,
        "used_arc_deg": used_arc,
        "loops": round(float(turns), 1) if kind == "video" else None,
        "distance_cv": round(float(distance.std() / distance.mean()), 3),
        "elevation_min": round(float(elevation.min()), 1),
        "elevation_max": round(float(elevation.max()), 1),
        "cropped_ratio": round(float(np.mean(cropped)), 3),
        "tips": [],
    }
    tips = result["tips"]
    if used_arc < 300:
        tips.append("Lain kali kelilingi benda sampai kembali ke titik awal supaya semua sisi terlihat.")
    # The rest only matters when the shape or the camera path really suffered.
    if video_quality and video_quality.frequent_blur:
        tips.append("Lain kali gerakkan HP lebih pelan dan kunci fokus pada benda.")
    elif registered < 0.7:
        tips.append("Lain kali gerakkan HP sedikit lebih pelan supaya gambar tetap tajam.")
    if video_quality and video_quality.low_light:
        tips.append("Lain kali tambah cahaya ruangan saat merekam.")
    if iou < 0.88 and result["cropped_ratio"] > 0.3:
        tips.append("Lain kali mundur sedikit supaya seluruh benda masuk layar.")
    if iou < 0.88 and result["distance_cv"] > 0.35:
        tips.append("Lain kali jaga jarak HP ke benda kira-kira tetap sama.")
    del tips[2:]
    return result
