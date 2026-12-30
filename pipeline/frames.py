"""Validate captures and choose sharp frames with measurable image motion."""

import json
import math
import os
import re
import subprocess
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Timer

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError


class CaptureError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


MIN_VIEWS = 8
MIN_SHARPNESS = 18
MIN_TRACKS = 14
# Movement in pixels, at 512 pixels a side, once a new view shares too little to track.
LOST = 60
MAX_BYTES = 2 << 30
MAX_PHOTOS = 120
MIN_DURATION, MAX_DURATION = 2, 180
HDR_MESSAGE = "Matikan HDR di kamera lalu rekam ulang dalam mode SDR."
BAD_VIDEO = "Rekam ulang sebagai video MP4 dengan kamera ponsel."
BAD_PHOTOS = "Ambil ulang foto dan simpan sebagai JPEG, PNG, atau WebP."
NEED_VIEWS = "Kelilingi benda sambil merekam dari dua ketinggian."
NEED_SHARPNESS = "Rekam ulang dengan cahaya cukup, fokus terkunci, dan gerakan pelan."
VIDEO_FORMATS = "mov,matroska,webm"
VIDEO_CODECS = {"h264", "hevc", "vp8", "vp9", "av1", "mpeg4"}
GST_LAUNCH = Path("/usr/bin/gst-launch-1.0")
NVDEC_DEVICE = Path("/dev/nvhost-nvdec")
NVDEC_TIMEOUT = 120


@dataclass
class VideoQuality:
    low_light: bool = False
    frequent_blur: bool = False


def dimensions(width, height, limit):
    factor = min(1, limit / max(width, height))
    return max(2, round(width * factor)), max(2, round(height * factor))


def probe_video(source):
    if not source.is_file() or source.stat().st_size > MAX_BYTES:
        raise CaptureError("bad_input", BAD_VIDEO)
    command = [
        "ffprobe", "-v", "error", "-protocol_whitelist", "file",
        "-format_whitelist", VIDEO_FORMATS, "-max_alloc", str(128 << 20),
        "-select_streams", "V:0", "-show_streams",
        "-show_entries", "format=duration,format_name:format_tags=major_brand",
        "-of", "json", "-i", str(source),
    ]
    try:
        result = subprocess.run(command, capture_output=True, check=True, timeout=30)
        meta = json.loads(result.stdout)
        stream, = meta["streams"]
        duration = stream.get("duration")
        if duration in {None, "N/A"}:
            duration = meta["format"]["duration"]
        duration = float(duration)
        width, height = stream["width"], stream["height"]
        pixel_format = stream.get("pix_fmt", "")
        rotation = next((s["rotation"] for s in stream.get("side_data_list", [])
                         if "rotation" in s), 0)
        # Allow the common 8-bit SDR YUV and RGB formats. In particular, do
        # not silently treat Main 10, HDR10, HLG or Dolby Vision as SDR.
        sdr_formats = {"yuv420p", "yuv422p", "yuv444p", "yuvj420p", "yuvj422p",
                       "yuvj444p", "nv12", "gbrp", "rgb24", "bgr24"}
        if (stream["codec_name"] not in VIDEO_CODECS or not pixel_format or not math.isfinite(duration)
                or min(width, height) < 240 or max(width, height) > 4096
                or width * height > 9_000_000 or rotation % 90):
            raise ValueError
        if (stream.get("color_transfer") in {"smpte2084", "arib-std-b67"}
                or stream.get("color_primaries") == "bt2020"
                or stream.get("codec_tag_string") in {"dvh1", "dvhe", "dva1", "dvav"}
                or any("DOVI" in s.get("side_data_type", "")
                       for s in stream.get("side_data_list", []))
                or pixel_format not in sdr_formats):
            raise CaptureError("bad_input", HDR_MESSAGE)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError,
            KeyError, TypeError) as exc:
        raise CaptureError("bad_input", BAD_VIDEO) from exc
    if duration < MIN_DURATION:
        raise CaptureError("too_few_views", "Rekam ulang sedikitnya dua detik sambil mengelilingi benda.")
    if duration > MAX_DURATION:
        raise CaptureError("bad_input", "Rekam ulang dengan durasi paling lama tiga menit.")
    if abs(rotation) % 180:
        width, height = height, width
    return width, height, duration, stream, meta["format"], rotation


def describe(image):
    width, height = dimensions(image.shape[1], image.shape[0], 512)
    gray = cv2.cvtColor(cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA),
                        cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (3, 3), 0.55)
    lap = cv2.Laplacian(blurred, cv2.CV_32F)
    # Weight the centre while retaining evidence from a textured background.
    middle = lap[height//5:4*height//5, width//5:4*width//5]
    return float(0.70 * middle.var() + 0.30 * lap.var()), gray


def track(gray):
    return cv2.goodFeaturesToTrack(gray, 320, 0.012, 7, blockSize=5)


def motion(previous, current, features):
    """Median pixels the picture moved, 0 when it is too little to be a new view."""
    if previous.shape != current.shape:
        return LOST
    if features is None or len(features) < MIN_TRACKS:
        return 0
    if np.mean(cv2.absdiff(previous, current)) < 1.5:
        return 0
    params = dict(winSize=(19, 19), maxLevel=3)
    following, status, _ = cv2.calcOpticalFlowPyrLK(previous, current, features, None, **params)
    if following is None:
        return 0
    back, back_status, _ = cv2.calcOpticalFlowPyrLK(current, previous, following, None, **params)
    if back is None:
        return 0
    reliable = (status[:, 0].astype(bool) & back_status[:, 0].astype(bool)
                & (np.linalg.norm((features - back)[:, 0], axis=1) < 1.1))
    if reliable.sum() < MIN_TRACKS:
        # An abrupt viewpoint jump can leave few tracks. Require a substantial
        # structural change, not just exposure or a noisy stationary frame.
        return LOST * (np.corrcoef(previous[::4, ::4].ravel(), current[::4, ::4].ravel())[0, 1] < 0.80)
    shift = np.linalg.norm((following - features)[reliable, 0], axis=1)
    return min(LOST, np.median(shift)) * (np.median(shift) >= 2.2 and np.quantile(shift, 0.7) >= 3.1)


def spread(frames, count):
    """The sharpest frame of each equal share of the movement, never fewer than count."""
    group = np.array([frame[2] for frame in frames])
    group = ((group - group[0]) / (group[-1] - group[0]) * count).astype(int).clip(0, count - 1)
    best = {}
    for i, k in enumerate(group):
        if k not in best or frames[i][0] > frames[best[k]][0]:
            best[k] = i
    # Shares that a jump skipped go to the sharpest frames still left.
    rest = sorted(set(range(len(frames))) - set(best.values()), key=lambda i: -frames[i][0])
    return [frames[i] for i in sorted([*best.values(), *rest[:count - len(best)]])]


def write_jpeg(path, image):
    if not cv2.imwrite(str(path), image, [cv2.IMWRITE_JPEG_QUALITY, 95]):
        raise OSError("Could not write a JPEG frame")


def nvdec_options(source, stream, container, rotation, rate, out_w, out_h):
    parser = {"h264": "h264parse", "hevc": "h265parse"}.get(stream["codec_name"])
    formats = container.get("format_name", "").split(",")
    brand = container.get("tags", {}).get("major_brand", "").lower()
    # Use the first video pad only when the selected video is the first stream.
    # gst-launch reparses its arguments, so only interpolate a plain path.
    if (not parser or "mov" not in formats or brand.startswith(("3g", "mj2", "mjp2"))
            or stream.get("index") != 0
            or stream.get("pix_fmt") not in {"yuv420p", "yuvj420p"}
            or not re.fullmatch(r"[A-Za-z0-9_./-]+", str(source))
            or not GST_LAUNCH.is_file() or not NVDEC_DEVICE.exists()):
        return None
    flip = {0: 0, 90: 1, 180: 2, 270: 3}[rotation % 360]
    return [
        # Without --no-fault a crashed decoder waits for a debugger until the timeout.
        str(GST_LAUNCH), "--no-fault", "-q", "filesrc", f"location={source}", "!", "qtdemux", "name=demux",
        "demux.video_0", "!", "queue", "!", parser, "!", "nvv4l2decoder", "!", "videorate", "!",
        f"video/x-raw(memory:NVMM),framerate={rate}/1", "!", "nvvidconv",
        f"flip-method={flip}", "interpolation-method=5", "!",
        f"video/x-raw,width={out_w},height={out_h},format=BGRx", "!", "fdsink", "sync=false",
    ]


def decode_candidates(options, log, scratch, out_w, out_h, bins, expected, measure_quality, *, nvdec=False):
    best = {}
    channels = 4 if nvdec else 3
    size = out_w * out_h * channels
    total = dark = blurry = 0
    with ExitStack() as resources:
        if nvdec:
            try:
                read_fd, write_fd = os.pipe()
                resources.callback(os.close, read_fd)
                try:
                    pixels = resources.enter_context(open(read_fd, "rb", closefd=False))
                    # The NVIDIA plugin can print to stdout during decoding.
                    process = resources.enter_context(subprocess.Popen(
                        [*options, f"fd={write_fd}"], stdout=log, stderr=log, pass_fds=(write_fd,)
                    ))
                finally:
                    os.close(write_fd)
            except OSError as exc:
                raise CaptureError("bad_input", BAD_VIDEO) from exc
        else:
            process = resources.enter_context(subprocess.Popen(
                options, stdout=subprocess.PIPE, stderr=log
            ))
            pixels = process.stdout

        expired = Event()

        def stop_decoder():
            expired.set()
            process.kill()

        timer = Timer(NVDEC_TIMEOUT if nvdec else 420, stop_decoder)
        timer.start()
        try:
            while raw := pixels.read(size):
                if len(raw) != size or (nvdec and total + 1 > expected + 2):
                    raise CaptureError("bad_input", BAD_VIDEO)
                index = min(bins - 1, int(total * bins / expected))
                total += 1
                image = np.frombuffer(raw, np.uint8).reshape(out_h, out_w, channels)
                if nvdec:
                    image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
                score, gray = describe(image)
                if measure_quality:
                    # Sample across the frame so a dark object alone rarely dominates.
                    luma = gray[::8, ::8]
                    dark += np.count_nonzero(luma <= 55) >= 0.75 * luma.size
                    blurry += score < MIN_SHARPNESS
                if score > best.get(index, (-1, None))[0]:
                    path = scratch / f"clip{index:04}.jpg"
                    write_jpeg(path, image)
                    best[index] = (score, path)
            if process.wait() != 0 or not total or (nvdec and abs(total - expected) > 2):
                raise CaptureError("bad_input", BAD_VIDEO)
        finally:
            timer.cancel()
            timer.join()
            if process.poll() is None:
                process.kill()
        if nvdec and expired.is_set():
            raise CaptureError("bad_input", BAD_VIDEO)
    return best, total, dark, blurry


def video_candidates(source, scratch, budget, edge, threads, compromises, video_quality=None):
    width, height, duration, stream, container, rotation = probe_video(source)
    out_w, out_h = dimensions(width, height, edge)
    if max(width, height) > edge:
        compromises.append(f"Sisi panjang video diperkecil menjadi {edge} piksel.")
    # Sample in presentation time before searching for the sharpest frame in
    # each window, so variable frame rate does not skew the orbit coverage.
    rate = min(24, max(4, math.ceil(4 * budget / duration)))
    expected = duration * rate
    bins = min(3 * budget, max(1, int(expected)))
    options = [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
        "-protocol_whitelist", "file", "-format_whitelist", VIDEO_FORMATS,
        "-max_alloc", str(128 << 20), "-threads", str(threads), "-err_detect", "explode",
        "-i", str(source), "-map", "0:V:0", "-an", "-sn", "-dn",
        "-filter_threads", str(threads), "-vf", f"fps={rate},scale={out_w}:{out_h},setsar=1",
        "-frames:v", str(math.ceil(expected) + 1), "-pix_fmt", "bgr24",
        "-threads", "1", "-f", "rawvideo", "pipe:1",
    ]
    fast = nvdec_options(source, stream, container, rotation, rate, out_w, out_h)
    with (scratch / "decoder.log").open("wb") as log:
        args = (log, scratch, out_w, out_h, bins, expected, video_quality is not None)
        decoded = None
        if fast:
            try:
                decoded = decode_candidates(fast, *args, nvdec=True)
            except CaptureError:
                for path in scratch.glob("clip*.jpg"):
                    path.unlink()
        if decoded is None:
            decoded = decode_candidates(options, *args)
    best, total, dark, blurry = decoded
    if video_quality is not None:
        video_quality.low_light = dark >= 0.75 * total
        video_quality.frequent_blur = blurry >= 0.40 * total
    return [best[i] for i in sorted(best)], total


def photo_candidates(source, scratch, edge, compromises):
    if not source.is_dir():
        raise CaptureError("bad_input", BAD_PHOTOS)
    files = []
    total_bytes = 0
    with os.scandir(source) as listing:
        for entry in listing:
            if not entry.is_file(follow_symlinks=False) or len(files) >= MAX_PHOTOS:
                raise CaptureError("bad_input", BAD_PHOTOS)
            total_bytes += entry.stat(follow_symlinks=False).st_size
            if total_bytes > MAX_BYTES:
                raise CaptureError("bad_input", BAD_PHOTOS)
            files.append(Path(entry.path))
    candidates = []
    resized = 0
    for index, path in enumerate(sorted(files)):
        try:
            with Image.open(path, formats=("JPEG", "PNG", "WEBP")) as photo:
                if (min(photo.size) < 240 or photo.width * photo.height > 42_000_000
                        or getattr(photo, "n_frames", 1) != 1
                        or photo.mode not in {"RGB", "RGBA", "L", "LA", "P", "YCbCr"}):
                    raise CaptureError("bad_input", BAD_PHOTOS)
                original_edge = max(photo.size)
                if photo.format == "JPEG":
                    if any(b"hdr-gain-map" in data for _, data in getattr(photo, "applist", ())):
                        raise CaptureError("bad_input", "Matikan HDR di kamera lalu ambil ulang foto dalam mode SDR.")
                    photo.draft("RGB", (edge, edge))
                photo = ImageOps.exif_transpose(photo)
                width, height = dimensions(*photo.size, edge)
                resized += original_edge > max(width, height)
                rgb = photo.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
                image = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
            raise CaptureError("bad_input", BAD_PHOTOS) from exc
        result = scratch / f"photo{index:04}.jpg"
        score, _ = describe(image)
        write_jpeg(result, image)
        candidates.append((score, result))
    if resized:
        compromises.append(f"{resized} foto diperkecil ke sisi panjang paling banyak {edge} piksel.")
    return candidates, len(files)


def select_frames(kind, source, work, config, compromises, *, video_quality=None):
    images = work / "images"
    images.mkdir()
    scratch = work / "candidates"
    scratch.mkdir()
    if kind == "video":
        candidates, total = video_candidates(source, scratch, config.frames, config.edge,
                                              config.threads, compromises, video_quality)
    else:
        candidates, total = photo_candidates(source, scratch, config.edge, compromises)
    if total < MIN_VIEWS:
        raise CaptureError("too_few_views", NEED_VIEWS)
    sharp = [candidate for candidate in candidates if candidate[0] >= MIN_SHARPNESS]
    if len(sharp) < MIN_VIEWS:
        if len(candidates) < MIN_VIEWS:
            raise CaptureError("too_few_views", NEED_VIEWS)
        raise CaptureError("too_blurry", NEED_SHARPNESS)

    accepted = []
    previous = None
    features = None
    seen = []
    travelled = 0
    for score, path in sharp:
        _, gray = describe(cv2.imread(str(path)))
        signature = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
        signature -= signature.mean()
        signature /= max(1, np.linalg.norm(signature))
        if kind == "photos" and any(np.sum(signature * item) > 0.999 for item in seen):
            continue
        step = LOST if previous is None else motion(previous, gray, features)
        if step:
            following = track(gray)
            if following is None or len(following) < MIN_TRACKS:
                continue
            travelled += step
            accepted.append((score, path, travelled))
            previous = gray
            features = following
            seen.append(signature)
    if len(accepted) < MIN_VIEWS:
        raise CaptureError("too_few_views", NEED_VIEWS)
    if len(accepted) > config.frames:
        # Spread them over the movement: a quick turn needs as many frames as a slow one.
        accepted = spread(accepted, config.frames)
    for i, (_, path, _) in enumerate(accepted):
        path.replace(images / f"{i:04}.jpg")
    for path in scratch.iterdir():
        path.unlink()
    scratch.rmdir()
    if kind == "video":
        compromises.append(f"Video diringkas menjadi {len(accepted)} bingkai tajam dari sudut berbeda.")
    elif len(accepted) < total:
        compromises.append(f"Digunakan {len(accepted)} dari {total} foto setelah seleksi ketajaman dan sudut.")
    return len(accepted)
