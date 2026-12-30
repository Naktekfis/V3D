"""Exercise real decoding, CLI capture errors, isolation, and GLB validation."""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

PIPELINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPELINE))
from pipeline import command, configure
from export import export_model, read_glb
from frames import select_frames
from geometry import Orbit, isolate, read_mesh, write_mesh


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y",
                    "-filter_threads", "2", *map(str, args)], check=True)


def check_error(clip, mode, expected, root):
    output = root / clip.stem
    result = subprocess.run([sys.executable, str(PIPELINE / "pipeline.py"),
                             "--type", mode, "--input", str(clip), "--out", str(output),
                             "--preset", "preview"], text=True, capture_output=True)
    error = json.loads((output / "error.json").read_text())
    assert result.returncode == 2 and error["code"] == expected, (result, error)
    assert error["message"].endswith(".") and not (output / "model.glb").exists()
    print(f"{clip.name}: {result.returncode}, {error['code']}, {error['message']}")
    return error["message"]


def test_media(video, root):
    still = root / "still.jpg"
    ffmpeg("-ss", 2, "-i", video, "-vf", "scale=-2:640", "-frames:v", 1, still)
    clips = [
        ("static.mp4", ["-loop", 1, "-i", still, "-t", 3], "too_few_views"),
        ("blurry.mp4", ["-i", video, "-t", 3, "-vf", "scale=-2:512,boxblur=24:4"], "too_blurry"),
        ("short.mp4", ["-i", video, "-t", 1, "-vf", "scale=-2:512"], "too_few_views"),
        ("hdr.mp4", ["-i", video, "-t", 3, "-vf", "scale=-2:512",
                     "-color_primaries", "bt2020", "-color_trc", "smpte2084"], "bad_input"),
    ]
    for name, args, expected in clips:
        path = root / name
        ffmpeg(*args, "-c:v", "libx264", "-threads", 2, "-pix_fmt", "yuv420p", path)
        message = check_error(path, "video", expected, root)
        if name == "hdr.mp4":
            assert "HDR" in message
    corrupt = root / "corrupt.mp4"
    corrupt.write_bytes(video.read_bytes()[:512])
    check_error(corrupt, "video", "bad_input", root)
    check_error(still, "video", "bad_input", root)
    photos = root / "bad-photos"
    photos.mkdir()
    (photos / "text.jpg").write_text("Not an image.")
    check_error(photos, "photos", "bad_input", root.parent / "out")

    settings = configure("preview", [])
    settings.threads = min(4, settings.threads)
    start = time.monotonic()
    selected = root / "gelas-frames"
    selected.mkdir()
    changes = []
    count = select_frames("video", video, selected, settings, changes)
    image = cv2.imread(str(selected / "images" / "0000.jpg"))
    assert count >= 8 and image.shape[0] > image.shape[1], (count, image.shape)
    print(f"{video.name}: {count} frames, {image.shape[1]}x{image.shape[0]}, {time.monotonic() - start:.2f}s")
    return selected / "images"


def test_geometry(root):
    # The contact ring shares vertices with the table. A pure component filter
    # would keep the table, and a fixed cut above the table would lose the ring.
    rings, slices = 20, 64
    phi = np.linspace(0, 2*np.pi, slices, endpoint=False)
    vertices = []
    for ring in range(rings):
        z = ring * 0.025
        radius = 0.17 + 0.04*np.sin(np.pi*ring/rings)
        vertices.extend(zip(radius*np.cos(phi), radius*np.sin(phi), np.full(slices, z)))
    vertices.extend((r*np.cos(a), r*np.sin(a), 0)
                    for r in np.linspace(0.19, 0.85, 38) for a in phi)
    vertices = np.array(vertices, np.float32)
    faces = []

    def join(first, second):
        for j in range(slices):
            a, b = first*slices+j, first*slices+(j+1) % slices
            c, d = second*slices+j, second*slices+(j+1) % slices
            faces.extend([(a, b, d), (a, d, c)])

    for i in range(rings-1):
        join(i, i+1)
    join(0, rings)
    for i in range(rings, rings + 37):
        join(i, i+1)
    faces = np.array(faces, np.int32)
    ply = root / "surface.ply"
    write_mesh(ply, vertices, faces)
    vertices, faces = read_mesh(ply)
    orbit = Orbit(np.array([0., 0., 0.22]), np.array([0., 0., 1.]), 1.25, True)
    warnings = []
    points, selected, up, isolated = isolate(vertices, faces, orbit, warnings)
    assert isolated and not warnings, (isolated, warnings)
    assert points[:, 2].min() == 0 and np.hypot(points[:, 0], points[:, 1]).max() < 0.25
    print(f"Isolated {len(selected)}/{len(faces)} triangles, contact ring intact")

    orbit.reliable = False
    _, fallback, _, isolated = isolate(vertices, faces, orbit, warnings)
    assert not isolated and len(fallback) > len(selected) and warnings
    return points, selected, up


def test_export(root, mesh, frames):
    vertices, faces, up = mesh
    obj = root / "object.obj"
    (root / "atlas.mtl").write_text("newmtl tile1\nmap_Kd atlas1.jpg\nnewmtl tile2\nmap_Kd atlas2.jpg\n")
    (root / "atlas1.jpg").write_bytes((frames / "0000.jpg").read_bytes())
    (root / "atlas2.jpg").write_bytes((frames / "0001.jpg").read_bytes())
    with obj.open("w") as stream:
        print("mtllib atlas.mtl\n", file=stream)
        for vertex in vertices:
            print("v", *vertex, file=stream)
        for uv in (("0", "0"), ("1", "0"), ("0", "1")):
            print("vt", *uv, file=stream)
        for i, face in enumerate(faces):
            if i == 0 or i == len(faces) // 2:
                print("usemtl", "tile1" if i == 0 else "tile2", file=stream)
            print("f", *(f"{v+1}/{j+1}" for j, v in enumerate(face)), file=stream)
    path = root / "model.glb"
    config = SimpleNamespace(atlas=1536, triangles=24_000, glb_limit=4 << 20)
    changes = []
    triangles, atlas, _, missing = export_model(path, obj, up, config, changes, [])
    assert triangles == len(faces) and changes and missing == 0
    print(f"Validated GLB: {triangles} triangles, atlas {atlas}, {path.stat().st_size} bytes")
    path.write_bytes(path.read_bytes()[:-1])
    try:
        read_glb(path)
    except ValueError:
        pass
    else:
        raise AssertionError("Truncated GLB accepted")
    for marker in ((0, 0, 0), (255, 0, 255)):
        for name in ("atlas1.jpg", "atlas2.jpg"):
            image = np.full((256, 256, 3), marker, dtype=np.uint8)
            assert cv2.imwrite(str(root / name), image)
        try:
            export_model(path, obj, up, config, [], [])
        except ValueError as exc:
            assert "black or empty sampled surface" in str(exc), exc
        else:
            raise AssertionError("GLB with defective texture accepted")


def test_logged_error(root):
    # OpenMVS sometimes reports failed image writes with a zero exit code.
    try:
        command(root, [sys.executable, "-c", "print('error: saving image')"], check_logged_errors=True)
    except RuntimeError as exc:
        assert "error: saving image" in str(exc), exc
    else:
        raise AssertionError("Logged tool error accepted")


if __name__ == "__main__":
    video = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="abadi3d-selfcheck-") as scratch:
        root = Path(scratch) / "in"
        root.mkdir()
        frames = test_media(video, root)
        test_export(root, test_geometry(root), frames)
        test_logged_error(root)
