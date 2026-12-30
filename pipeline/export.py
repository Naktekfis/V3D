"""Write one textured mesh as GLB and verify it by reading it back."""

import json
import struct

import cv2
import numpy as np

from texture import vertex_normals


def oriented(vertices):
    """Z up to glTF's Y up, centred on x and z with the base on y=0."""
    vertices = np.asarray(vertices[:, [0, 2, 1]] * (1, 1, -1), dtype=np.float32)
    low, high = vertices.min(axis=0), vertices.max(axis=0)
    centre = (low + high) / 2
    centre[1] = low[1]
    return vertices - centre


def pack_glb(path, positions, normals, uv, faces, jpeg):
    doc = {
        "asset": {"version": "2.0", "generator": "abadi3d"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{
            "mode": 4, "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
            "indices": 3, "material": 0,
        }]}],
        "materials": [{"doubleSided": True, "pbrMetallicRoughness": {
            "baseColorTexture": {"index": 0}, "metallicFactor": 0, "roughnessFactor": 1,
        }}],
        "textures": [{"source": 0, "sampler": 0}],
        "samplers": [{"magFilter": 9729, "minFilter": 9729, "wrapS": 33071, "wrapT": 33071}],
        "images": [{"bufferView": 4, "mimeType": "image/jpeg"}],
        "buffers": [], "bufferViews": [], "accessors": [],
    }
    index_type, index_code = ("<u2", 5123) if len(positions) <= 65536 else ("<u4", 5125)
    blocks = [
        (positions, "<f4", 5126, "VEC3", 34962),
        (normals, "<f4", 5126, "VEC3", 34962),
        (uv, "<f4", 5126, "VEC2", 34962),
        (faces.ravel(), index_type, index_code, "SCALAR", 34963),
    ]
    blob = bytearray()
    for index, (values, dtype, kind, shape, target) in enumerate(blocks):
        data = np.asarray(values, dtype=dtype).tobytes()
        doc["bufferViews"].append({
            "buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target,
        })
        doc["accessors"].append({
            "bufferView": index, "componentType": kind, "type": shape, "count": len(values),
        })
        blob.extend(data)
        blob.extend(b"\0" * (-len(blob) % 4))
    doc["accessors"][0].update(min=positions.min(axis=0).tolist(),
                               max=positions.max(axis=0).tolist())
    doc["bufferViews"].append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(jpeg)})
    blob.extend(jpeg)
    doc["buffers"].append({"byteLength": len(blob)})
    blob.extend(b"\0" * (-len(blob) % 4))
    header = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    header += b" " * (-len(header) % 4)
    size = 28 + len(header) + len(blob)
    with path.open("wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, size))
        f.write(struct.pack("<I4s", len(header), b"JSON"))
        f.write(header)
        f.write(struct.pack("<I4s", len(blob), b"BIN\0"))
        f.write(blob)


def read_glb(path, size_limit=10 << 20, triangles_limit=100_000, atlas_limit=4096):
    raw = path.read_bytes()
    if not 28 < len(raw) <= size_limit:
        raise ValueError("GLB size out of bounds")
    magic, version, size, length, json_tag = struct.unpack_from("<4sIII4s", raw)
    if (magic, version, size, json_tag) != (b"glTF", 2, len(raw), b"JSON") or length % 4:
        raise ValueError("Invalid GLB header")
    doc = json.loads(raw[20:20+length])
    bin_size, bin_tag = struct.unpack_from("<I4s", raw, 20 + length)
    blob = memoryview(raw)[28 + length:]
    if bin_tag != b"BIN\0" or len(blob) != bin_size or bin_size % 4:
        raise ValueError("Invalid GLB binary chunk")
    buffer, = doc["buffers"]
    if "uri" in buffer or not bin_size - 3 <= buffer["byteLength"] <= bin_size:
        raise ValueError("Invalid GLB buffer")
    node, = doc["nodes"]
    mesh, = doc["meshes"]
    primitive, = mesh["primitives"]
    image, = doc["images"]
    material, = doc["materials"]
    texture, = doc["textures"]
    if (doc["scene"] != 0 or doc["scenes"] != [{"nodes": [0]}] or node != {"mesh": 0}
            or primitive["material"] != 0 or primitive["mode"] != 4 or texture["source"] != 0
            or material["pbrMetallicRoughness"]["baseColorTexture"]["index"] != 0
            or image["mimeType"] != "image/jpeg" or "uri" in image):
        raise ValueError("GLB must contain one textured mesh and an embedded JPEG")

    def view_data(index):
        view = doc["bufferViews"][index]
        start, count = view.get("byteOffset", 0), view["byteLength"]
        if view["buffer"] != 0 or start < 0 or start % 4 or not 0 < count <= buffer["byteLength"] - start:
            raise ValueError("Invalid buffer view bounds")
        return blob[start:start+count]

    def array(index, kind, width):
        accessor = doc["accessors"][index]
        code = accessor["componentType"]
        accepted = {5123: "<u2", 5125: "<u4"} if kind == "SCALAR" else {5126: "<f4"}
        if code not in accepted or accessor["type"] != kind or "byteOffset" in accessor:
            raise ValueError("Invalid GLB accessor")
        values = np.frombuffer(view_data(accessor["bufferView"]), dtype=accepted[code])
        if len(values) != width * accessor["count"]:
            raise ValueError("GLB accessor count disagrees with buffer")
        return values.reshape(-1, width)

    attributes = primitive["attributes"]
    xyz = array(attributes["POSITION"], "VEC3", 3)
    normals = array(attributes["NORMAL"], "VEC3", 3)
    uv = array(attributes["TEXCOORD_0"], "VEC2", 2)
    faces = array(primitive["indices"], "SCALAR", 1).reshape(-1, 3)
    if (not 1 <= len(faces) <= triangles_limit or not len(xyz) == len(uv) == len(normals)
            or not np.isfinite(xyz).all() or not np.isfinite(normals).all()
            or not np.isfinite(uv).all() or faces.max() >= len(xyz)
            or uv.min() < 0 or uv.max() > 1
            or not np.allclose(np.linalg.norm(normals, axis=1), 1, atol=2e-5)):
        raise ValueError("Invalid GLB geometry")
    low, high = xyz.min(axis=0), xyz.max(axis=0)
    if not np.allclose((low + high)[[0, 2]], 0, atol=max(1e-6, 1e-6 * np.max(high-low))):
        raise ValueError("GLB is not centred at the origin")
    if low[1] != 0 or high[1] <= 0:
        raise ValueError("GLB base is not on y=0")
    jpeg = view_data(image["bufferView"])
    if jpeg[:2] != b"\xff\xd8" or jpeg[-2:] != b"\xff\xd9":
        raise ValueError("Missing embedded JPEG")
    atlas = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if atlas is None or max(atlas.shape[:2]) > atlas_limit:
        raise ValueError("Invalid JPEG atlas")
    return xyz, faces, uv, atlas


def export_model(path, vertices, faces, uv, atlas, config, compromises):
    normals = vertex_normals(vertices, faces)
    corners = np.column_stack([faces.ravel(), uv.reshape(-1, 2)])
    _, first, index = np.unique(corners, axis=0, return_index=True, return_inverse=True)
    source = faces.ravel()[first]
    # Models have no scale, so make the longest side one unit.
    positions = oriented(vertices / np.ptp(vertices, axis=0).max())[source]
    normals = normals[source][:, [0, 2, 1]] * (1, 1, -1)
    uv = np.clip(uv.reshape(-1, 2)[first], 0, 1)
    faces = index.reshape(-1, 3)
    for quality in (90, 80, 65):
        ok, jpeg = cv2.imencode(".jpg", atlas, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise ValueError("Could not encode JPEG atlas")
        pack_glb(path, positions, normals, uv, faces, jpeg.tobytes())
        if path.stat().st_size <= config.glb_limit:
            if quality < 90:
                compromises.append(f"Tekstur dikompresi ke kualitas JPEG {quality}.")
            xyz, checked, _, _ = read_glb(path, config.glb_limit, config.triangles, config.atlas)
            return len(checked), len(xyz)
    raise ValueError("GLB exceeds the file size limit")
