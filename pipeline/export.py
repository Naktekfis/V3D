"""Package OpenMVS textures into one JPEG atlas and verify the resulting GLB."""

import json
import math
import struct

import cv2
import numpy as np

EMPTY_TEXTURE_COLOR = 0xFF00FF


def read_obj(path):
    vertices, uv, faces, textures = [], [], [], {}
    materials = {}
    material = None
    for line in path.read_text().splitlines():
        fields = line.split(maxsplit=1)
        if not fields:
            continue
        statement, *rest = fields
        args = rest[0] if rest else ""
        values = args.split()
        if statement == "mtllib":
            mtl = path.with_name(args)
            for material_line in mtl.read_text().splitlines():
                fields = material_line.split(maxsplit=1)
                if len(fields) != 2:
                    continue
                key, value = fields
                if key == "newmtl":
                    current = value
                elif key == "map_Kd":
                    materials[current] = mtl.with_name(value)
        elif statement == "v":
            vertices.append([float(v) for v in values[:3]])
        elif statement == "vt":
            uv.append([float(v) for v in values[:2]])
        elif statement == "usemtl":
            if args not in textures:
                textures[args] = len(textures)
            material = textures[args]
        elif statement == "f":
            if len(values) != 3 or material is None:
                raise ValueError("OpenMVS did not export textured triangles")
            corners = [value.split("/") for value in values]
            faces.append([[int(v) - 1, int(t) - 1, material] for v, t, *_ in corners])

    if not faces or not materials or not uv or not vertices:
        raise ValueError("OpenMVS did not export a textured mesh")
    vertices = np.asarray(vertices, np.float32)
    uv = np.asarray(uv, np.float32)
    faces = np.asarray(faces, np.int32)
    if (not np.isfinite(vertices).all() or not np.isfinite(uv).all()
            or faces.min() < 0 or faces[:, :, 0].max() >= len(vertices)
            or faces[:, :, 1].max() >= len(uv)):
        raise ValueError("Invalid OpenMVS coordinates")
    # OpenMVS repeats UV records across adjoining faces in the same patch.
    uv, indices = np.unique(uv, axis=0, return_inverse=True)
    faces[:, :, 1] = indices[faces[:, :, 1]]
    return vertices, uv, faces, [materials[name] for name in textures]


def make_atlas(paths, edge):
    columns = math.ceil(math.sqrt(len(paths)))
    spacing = edge // columns
    if spacing < 64:
        raise ValueError("Too many texture sheets")
    rows = math.ceil(len(paths) / columns)
    if len(paths) == 1:
        image = cv2.imread(str(paths[0]))
        if image is None:
            raise ValueError("Could not read OpenMVS texture")
        h, w = image.shape[:2]
        scale = min(1, edge / max(w, h))
        image = cv2.resize(image, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
        return image, np.array([(0, 0, 1, 1)], np.float32), scale < 1

    gutter = 4
    atlas = np.zeros((rows * spacing, columns * spacing, 3), dtype=np.uint8)
    transforms = []
    for i, path in enumerate(paths):
        image = cv2.imread(str(path))
        if image is None:
            raise ValueError("Could not read OpenMVS texture")
        h, w = image.shape[:2]
        scale = min(1, (spacing - 2*gutter) / max(w, h))
        w, h = max(1, round(w * scale)), max(1, round(h * scale))
        image = cv2.resize(image, (w, h), interpolation=cv2.INTER_AREA)
        image = cv2.copyMakeBorder(image, gutter, gutter, gutter, gutter, cv2.BORDER_REPLICATE)
        x, y = (i % columns) * spacing, (i // columns) * spacing
        atlas[y:y+h+2*gutter, x:x+w+2*gutter] = image
        transforms.append(((x + gutter) / atlas.shape[1], (y + gutter) / atlas.shape[0],
                           w / atlas.shape[1], h / atlas.shape[0]))
    return atlas, np.asarray(transforms, np.float32), True


def y_up_basis(up):
    # Choose a stable perpendicular axis. x cross y is z, so winding is kept.
    hint = np.eye(3)[np.argmin(np.abs(up))]
    x = np.cross(up, hint)
    x /= np.linalg.norm(x)
    return np.column_stack([x, up, np.cross(x, up)])


def oriented(vertices, axes):
    vertices = np.asarray(vertices @ axes, dtype=np.float32)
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
    check_texture(xyz, faces, uv, atlas)
    return xyz, faces, uv, atlas


def check_texture(xyz, faces, uv, atlas):
    a, b, c = xyz[faces].transpose(1, 0, 2)
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    total = area.sum(dtype=np.float64)
    if not np.isfinite(total) or total <= 0:
        raise ValueError("GLB has no surface area")
    height, width = atlas.shape[:2]
    uv_corners = uv[faces]
    missing = 0.0
    # Sample strictly inside each face so atlas gutters do not dominate the result.
    for weights in ([1/3, 1/3, 1/3], [0.6, 0.2, 0.2], [0.2, 0.6, 0.2], [0.2, 0.2, 0.6]):
        samples = np.asarray(weights) @ uv_corners
        x, y = np.minimum((samples * (width, height)).astype(np.intp), (width - 1, height - 1)).T
        blue, green, red = atlas[y, x].T
        black = (blue < 20) & (green < 20) & (red < 20)
        empty = (blue > 215) & (green < 40) & (red > 215)
        missing += area[black | empty].sum(dtype=np.float64)
    fraction = missing / (4 * total)
    if fraction > 0.05:
        raise ValueError(f"GLB atlas has {fraction:.1%} nearly black or empty sampled surface")


def export_model(path, obj, up, config, compromises, warnings):
    vertices, uv, corners, textures = read_obj(obj)
    bare = corners[:, :, 0]
    p, q, r = vertices[bare].transpose(1, 0, 2)
    face_normals = np.cross(q-p, r-p)
    nonzero = np.linalg.norm(face_normals, axis=1) > 0
    corners, bare, face_normals = corners[nonzero], bare[nonzero], face_normals[nonzero]
    if len(bare) < 100:
        raise ValueError("Too few faces after texturing")
    # Accumulate normals across UV seams using the original position indices.
    normals = np.zeros_like(vertices)
    np.add.at(normals, bare.ravel(), np.repeat(face_normals, 3, axis=0))
    referenced, index = np.unique(corners.reshape(-1, 3), axis=0, return_inverse=True)
    position_index, uv_index, material_index = referenced.T
    axes = y_up_basis(up)
    positions = oriented(vertices[position_index], axes)
    unit_normals = normals[position_index]
    lengths = np.linalg.norm(unit_normals, axis=1, keepdims=True)
    unit_normals[lengths[:, 0] == 0] = up
    unit_normals /= np.linalg.norm(unit_normals, axis=1, keepdims=True)
    unit_normals = unit_normals @ axes
    faces = index.reshape(-1, 3)
    raw_uv = np.clip(uv[uv_index] * (1, -1) + (0, 1), 0, 1)

    atlas, transforms, packed = make_atlas(textures, config.atlas)
    maps = transforms[material_index]
    packed_uv = np.asarray(raw_uv * maps[:, 2:] + maps[:, :2], dtype=np.float32)
    # OpenMVS uses a special patch with identical UVs on unobserved faces.
    patch_triangle = packed_uv[faces]
    empty = np.all(patch_triangle[:, 0] == patch_triangle[:, 1], axis=1)
    empty &= np.all(patch_triangle[:, 0] == patch_triangle[:, 2], axis=1)
    area = np.linalg.norm(face_normals, axis=1)
    missing = float(np.sum(area[empty]) / np.sum(area))
    if missing > 0.005:
        warnings.append(f"Sekitar {missing:.0%} permukaan tidak terliput tekstur foto.")
    if packed:
        compromises.append("Lembar tekstur dipadatkan menjadi satu atlas JPEG.")
    for scale in (1, 0.75, 0.5, 0.375):
        width, height = (max(1, round(s * scale)) for s in atlas.shape[1::-1])
        reduced = atlas if scale == 1 else cv2.resize(atlas, (width, height), interpolation=cv2.INTER_AREA)
        for quality in (89, 77, 65):
            ok, jpeg = cv2.imencode(".jpg", reduced, [cv2.IMWRITE_JPEG_QUALITY, quality])
            if not ok:
                raise ValueError("Could not encode JPEG atlas")
            pack_glb(path, positions, unit_normals, packed_uv, faces, jpeg.tobytes())
            if path.stat().st_size <= config.glb_limit:
                if scale < 1 or quality < 89:
                    compromises.append(f"Atlas diperkecil atau dikompresi ke {width} × {height} piksel, kualitas JPEG {quality}.")
                xyz, checked_faces, _, image = read_glb(path, config.glb_limit, config.triangles, config.atlas)
                return len(checked_faces), list(image.shape[1::-1]), len(xyz), missing
    raise ValueError("GLB exceeds the file size limit")
