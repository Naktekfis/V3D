"""Small z-buffer renderer: the image has no OpenGL for an offscreen viewer."""
import struct
import zlib

import numpy as np

import frame

COLORS = {"base": (70, 110, 170), "hub": (230, 140, 40), "retainer": (200, 80, 60),
          "platter": (205, 180, 130), "bearing": (150, 150, 160), "motor": (110, 110, 110),
          "shaft": (220, 200, 80), "board": (50, 140, 80), "button": (150, 60, 150),
          "screws": (40, 40, 40)}


def triangles(shape):
    verts, tris = shape.tessellate(0.1, 0.2)
    v = np.array([[p.X, p.Y, p.Z] for p in verts])
    return v[np.array(tris)]


def png(path, img):
    h, w, _ = img.shape
    raw = b"".join(b"\0" + img[y].tobytes() for y in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def draw(items, azim, elev, size):
    """items: list of (triangles, color). Orthographic view."""
    a, e = np.radians(azim), np.radians(elev)
    fwd = -np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    right = np.cross(fwd, [0, 0, 1])
    right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    basis = np.array([right, up, fwd])
    proj = [(t @ basis.T, c, t) for t, c in items]
    pts = np.concatenate([p.reshape(-1, 3) for p, _, _ in proj])
    lo, hi = pts.min(0), pts.max(0)
    w, h = size
    s = 0.94 * min(w / (hi[0] - lo[0]), h / (hi[1] - lo[1]))
    img = np.full((h, w, 3), 255, np.uint8)
    zbuf = np.full((h, w), np.inf)
    mid = (lo + hi) / 2
    for p, color, world in proj:
        n = np.cross(world[:, 1] - world[:, 0], world[:, 2] - world[:, 0])
        n = n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-12)
        shade = 0.35 + 0.65 * np.abs(n @ (np.array([0.3, -0.5, 0.8]) / 0.99))
        x = (p[..., 0] - mid[0]) * s + w / 2
        y = h / 2 - (p[..., 1] - mid[1]) * s
        for i in range(len(p)):
            x0, x1 = max(int(x[i].min()), 0), min(int(x[i].max()) + 1, w - 1)
            y0, y1 = max(int(y[i].min()), 0), min(int(y[i].max()) + 1, h - 1)
            if x1 < x0 or y1 < y0:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
            (ax, bx, cx), (ay, by, cy) = x[i], y[i]
            den = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(den) < 1e-9:
                continue
            u = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) / den
            v = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) / den
            k = 1 - u - v
            z = u * p[i, 0, 2] + v * p[i, 1, 2] + k * p[i, 2, 2]
            hit = (u >= -1e-6) & (v >= -1e-6) & (k >= -1e-6) & (z < zbuf[gy, gx])
            zbuf[gy[hit], gx[hit]] = z[hit]
            img[gy[hit], gx[hit]] = np.clip(np.array(color) * shade[i], 0, 255)
    return img


def render_all():
    parts = frame.assembly()
    screws = frame.fixed_screws() + frame.turning_screws()
    mesh = {k: triangles(v) for k, v in parts.items()}
    mesh["screws"] = np.concatenate([triangles(s) for s in screws])

    def items(names, lift=None):
        lift = lift or {}
        return [(mesh[n] + np.array([0, 0, lift.get(n, 0)]), COLORS[n]) for n in names]

    inside = [n for n in mesh if n != "platter"]
    left = draw(items(mesh), 55, 30, (900, 700))
    right = draw(items(inside), 55, 55, (900, 700))
    png(frame.OUT / "assembly.png", np.concatenate([left, right], axis=1))

    lift = {"motor": 45, "shaft": 45, "board": 30, "button": 0, "retainer": 95, "bearing": 130,
            "hub": 170, "platter": 240}
    names = [n for n in mesh if n != "screws"]
    png(frame.OUT / "exploded.png", draw(items(names, lift), 55, 22, (1100, 1300)))
    top = draw(items(inside), 90, 89.9, (900, 900))
    under = draw(items(["hub", "retainer", "base"], {"hub": 60, "retainer": 60}), 55, -25, (900, 900))
    png(frame.OUT / "detail.png", np.concatenate([top, under], axis=1))
