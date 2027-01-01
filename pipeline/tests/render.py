"""Draw a finished GLB without a GPU: read() the file, draw() it from one side."""

import json
import struct

import cv2
import numpy as np


def read(path):
    data = path.read_bytes(); n = struct.unpack("<I", data[12:16])[0]
    doc, blob = json.loads(data[20:20 + n]), data[28 + n:]
    def accessor(k):
        a = doc["accessors"][k]; v = doc["bufferViews"][a["bufferView"]]
        kind = {5126: "<f4", 5125: "<u4", 5123: "<u2"}[a["componentType"]]; width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[a["type"]]
        return np.frombuffer(blob, kind, a["count"] * width, v.get("byteOffset", 0) + a.get("byteOffset", 0)).reshape(-1, width)
    p = doc["meshes"][0]["primitives"][0]; v = doc["bufferViews"][doc["images"][0]["bufferView"]]
    image = cv2.imdecode(np.frombuffer(blob, np.uint8, v["byteLength"], v.get("byteOffset", 0)), 1)
    return accessor(p["attributes"]["POSITION"]), accessor(p["attributes"]["TEXCOORD_0"]), accessor(p["indices"]).reshape(-1, 3), image

def draw(model, yaw, pitch=25, size=480):
    points, uv, faces, image = model; S = size * 2
    p = points - (points.min(0) + points.max(0)) / 2; p = p / np.linalg.norm(np.ptp(p, 0))
    a, b = np.radians((yaw, pitch)); ca, sa, cb, sb = np.cos(a), np.sin(a), np.cos(b), np.sin(b)
    p = p @ np.array([[ca, 0, -sa], [0, 1, 0], [sa, 0, ca]]).T @ np.array([[1, 0, 0], [0, cb, -sb], [0, sb, cb]]).T
    xy = np.c_[p[:, 0], -p[:, 1]] * S * .95 + S / 2; z = p[:, 2]
    depth = np.full((S, S), -9.); mx = np.full((S, S), -1, "f4"); my = mx.copy(); light = np.zeros((S, S), "f4"); h, w = image.shape[:2]
    for f in faces:
        q = xy[f]; lo = np.maximum(np.floor(q.min(0)).astype(int), 0); hi = np.minimum(np.ceil(q.max(0)).astype(int) + 1, S)
        d = (q[1, 0] - q[0, 0]) * (q[2, 1] - q[0, 1]) - (q[2, 0] - q[0, 0]) * (q[1, 1] - q[0, 1])
        if d >= 0 or (hi <= lo).any(): continue  # back faces
        x, y = np.meshgrid(np.arange(lo[0], hi[0]) + .5, np.arange(lo[1], hi[1]) + .5)
        u = ((x - q[0, 0]) * (q[2, 1] - q[0, 1]) - (q[2, 0] - q[0, 0]) * (y - q[0, 1])) / d
        v = ((q[1, 0] - q[0, 0]) * (y - q[0, 1]) - (x - q[0, 0]) * (q[1, 1] - q[0, 1])) / d
        t = 1 - u - v; s = np.s_[lo[1]:hi[1], lo[0]:hi[0]]; zz = t * z[f[0]] + u * z[f[1]] + v * z[f[2]]
        ok = (u >= 0) & (v >= 0) & (t >= 0) & (zz > depth[s]); c = uv[f]; n = np.cross(p[f[1]] - p[f[0]], p[f[2]] - p[f[0]]); n /= np.linalg.norm(n) + 1e-12
        depth[s][ok] = zz[ok]; light[s][ok] = .72 + .28 * max(0, n @ (.3, .6, .74))
        mx[s][ok] = (t * c[0, 0] + u * c[1, 0] + v * c[2, 0])[ok] * w - .5; my[s][ok] = (t * c[0, 1] + u * c[1, 1] + v * c[2, 1])[ok] * h - .5
    out = np.where((depth > -9)[..., None], cv2.remap(image, mx, my, cv2.INTER_LINEAR), 245).astype("f4")
    shape = np.where((depth > -9)[..., None], ((light - .72) / .28 * 190 + 40)[..., None].repeat(3, 2), 245).astype("f4")
    return [cv2.resize(i, (size, size), interpolation=cv2.INTER_AREA).astype(np.uint8) for i in (out, shape)]

