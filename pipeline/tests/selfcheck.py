"""Exercise real decoding and CLI capture errors: selfcheck.py <video>."""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cv2

PIPELINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPELINE))
from frames import select_frames
from pipeline import configure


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

    settings = configure("preview")
    start = time.monotonic()
    selected = root / "frames"
    selected.mkdir()
    changes = []
    count = select_frames("video", video, selected, settings, changes)
    image = cv2.imread(str(selected / "images" / "0000.jpg"))
    assert count >= 8 and image.shape[0] > image.shape[1], (count, image.shape)
    print(f"{video.name}: {count} frames, {image.shape[1]}x{image.shape[0]}, {time.monotonic() - start:.2f}s")


if __name__ == "__main__":
    video = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="abadi3d-selfcheck-") as scratch:
        root = Path(scratch) / "in"
        root.mkdir()
        test_media(video, root)
