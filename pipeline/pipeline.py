"""CPU-only video to 3D by silhouette carving, invoked inside the pipeline container."""

import argparse
import json
import os
import sys
import tempfile
import threading
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

for variable in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[variable] = "1"
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import cv2
import numpy as np

from capture import describe, pick_views
from export import export_model
from frames import BAD_PHOTOS, BAD_VIDEO, CaptureError, VideoQuality, select_frames
from geometry import build_mesh, carve, estimate_orbit, signed_volume, silhouette_scores, support_plane, trim_hidden
from masks import Segmenter, locate, segment_views
from mat import UP, mat_poses
from printed import locate_on_print, trust_print
from poses import solve_poses
from texture import bake

FEW_POSES = "Hanya {} dari {} bingkai yang posisinya terbaca, jadi bentuk bisa kurang tepat."
ARC_WARNING = "Bingkai pembentuk model hanya mencakup sekitar {:.0f} derajat. Sisi yang tidak terekam hanya perkiraan."
FEW_MASKS = "{} dari {} bingkai diabaikan karena garis tepi bendanya tidak cocok dengan yang lain."
UNCLEAR_SIZE = "Ukuran tidak ditampilkan karena garis tepi benda belum jelas. Rekam ulang dengan latar yang lebih kontras."
MEASURABLE_IOU = 0.90


@dataclass
class Settings:
    frames: int
    views: int
    mat_views: int
    edge: int
    features: int
    resolution: int
    triangles: int
    atlas: int
    glb_limit: int
    threads: int


def cores():
    count = len(os.sched_getaffinity(0))
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        count = min(count, max(1, int(quota) // int(period)))
    except (ValueError, OSError):
        for directory in ("cpu", "cpu,cpuacct"):
            root = Path("/sys/fs/cgroup") / directory
            try:
                quota = int((root / "cpu.cfs_quota_us").read_text())
                period = int((root / "cpu.cfs_period_us").read_text())
            except (ValueError, OSError):
                continue
            if quota > 0 and period > 0:
                count = min(count, max(1, quota // period))
            break
    return count


def configure(preset):
    threads = min(4, cores())
    if preset == "fast":
        # Keeps all 90 frames and the full pair search: less of either lost a side of the object in quick turns.
        options = Settings(90, 20, 45, 720, 1200, 112, 1500, 1024, 4 << 20, threads)
    elif preset == "preview":
        options = Settings(90, 36, 90, 1080, 4000, 160, 3000, 1024, 4 << 20, threads)
    else:
        options = Settings(130, 64, 130, 1440, 6000, 256, 12_000, 2048, 10 << 20, threads)
    os.environ["OMP_NUM_THREADS"] = str(threads)
    cv2.setNumThreads(threads)
    return options


class Metrics:
    """Sample concurrent resident bytes in this process and all descendants."""

    def __init__(self, work):
        self.work = work
        self.seconds = {}
        self.stage_rss = {}
        self.stage_disk = {}
        self.peak = 0
        self.page = os.sysconf("SC_PAGE_SIZE")

    def resident(self):
        total = 0
        pids = [str(os.getpid())]
        seen = set()
        while pids:
            pid = pids.pop()
            if pid in seen:
                continue
            seen.add(pid)
            proc = Path("/proc") / pid
            try:
                total += self.page * int((proc / "statm").read_text().split()[1])
                for task in (proc / "task").iterdir():
                    try:
                        pids.extend((task / "children").read_text().split())
                    except OSError:
                        pass
            except (IndexError, OSError, ValueError):
                pass
        return total

    @contextmanager
    def stage(self, name):
        print(f"STAGE {name}", flush=True)
        start = time.monotonic()
        done = threading.Event()
        peak = self.resident()

        def sample():
            nonlocal peak
            while not done.wait(0.5):
                peak = max(peak, self.resident())

        monitor = threading.Thread(target=sample, daemon=True)
        monitor.start()
        try:
            yield
        finally:
            done.set()
            monitor.join()
            peak = max(peak, self.resident())
            self.peak = max(self.peak, peak)
            self.seconds[name] = round(time.monotonic() - start, 3)
            self.stage_rss[name] = round(peak / (1 << 20), 1)
            self.stage_disk[name] = sum(p.stat().st_size for p in self.work.rglob("*") if p.is_file())


def size_mm(vertices):
    """Length and width of the footprint as a caliper finds them, then the height."""
    turn = np.radians(np.arange(0, 180, 0.1))
    outline = cv2.convexHull(vertices[:, :2].astype(np.float32))[:, 0]
    across = np.ptp(outline @ [np.cos(turn), np.sin(turn)], axis=0)
    along = np.roll(across, -len(turn) // 2)
    # A round part is equally narrow from many sides; the longest of those shows the flat end above it.
    best = np.argmax(np.where(across <= 1.02 * across.min(), along, 0))
    return [round(float(v), 1) for v in (along[best], across[best], np.ptp(vertices[:, 2]))]


def volume_ml(vertices, faces):
    return round(signed_volume(vertices, faces) / 1000, 1)


def carve_shape(views, masks, centre, up, radius, settings, mat, warnings):
    plane = (UP, 0.0) if mat else support_plane(views.points, centre, up, radius)
    vertices, faces, frame, used, step = carve(
        views, masks, centre, up, radius, plane, settings.resolution,
        0.05 if mat else 0.07, warnings, exact=bool(mat), threads=settings.threads)
    if len(used) < len(masks):
        warnings.append(FEW_MASKS.format(len(masks) - len(used), len(masks)))
    vertices, faces = build_mesh(vertices, faces, step, settings.triangles)
    if mat:
        vertices = trim_hidden(views.subset(used), [masks[i] for i in used], frame, vertices, faces, step)
    return vertices, faces, frame, used


def reconstruct_capture(kind, source, preset, work):
    warnings, compromises = [], []
    settings = configure(preset)
    metrics = Metrics(work)
    video_quality = VideoQuality() if kind == "video" else None
    with metrics.stage("frames"):
        count = select_frames(kind, source, work, settings, compromises, video_quality=video_quality)
    with metrics.stage("poses"):
        # A printed mat gives poses, scale and the ground at once; without one, match features.
        everything, images, mat = mat_poses(work, count) or (*solve_poses(work, kind, count, settings), None)
        registered = len(everything.names)
        centre, up = estimate_orbit(everything)
        if registered < 0.8 * count:
            warnings.append(FEW_POSES.format(registered, count))
    with metrics.stage("masks"):
        known = work / "known"
        print_crop = None
        segment = Segmenter(settings.threads)
        try:
            aim = centre
            centre, radius, rough = locate(everything, images, segment, centre)
            if mat and known.is_dir():
                short_side = np.ptp(everything.points, axis=0)[:2].min()
                # A mat-sized crop with substantial support below the mat is likely following the print.
                if radius >= 0.6 * short_side and np.quantile(rough[:, 2], 0.1) < -0.2 * radius:
                    candidate = locate_on_print(everything, known, aim)
                    if candidate is not None and candidate[1] <= 0.7 * radius:
                        print_crop = candidate
                        centre, radius, rough = print_crop
            # Flat sides only come out at true size when some photo looks along them, so measure with every photo.
            limit = settings.mat_views if mat else settings.views
            views = everything.subset(pick_views(everything, images, centre, radius, limit))
            masks = segment_views(views, images, segment, rough)
        finally:
            segment.close()
        if known.is_dir():
            masks = trust_print(masks, views, known, centre, tight=print_crop is not None)
        if len(views.names) < registered:
            compromises.append(f"Bentuk dan tekstur memakai {len(views.names)} bingkai terbaik dari berbagai sudut.")
    with metrics.stage("mesh"):
        vertices, faces, frame, used = carve_shape(views, masks, centre, up, radius, settings, mat, warnings)
        # Prints half hidden by the object stay in some masks and would pass for lost thin parts.
        scores = silhouette_scores(views.subset(used), [masks[i] for i in used], frame, vertices, faces,
                                   [] if mat else warnings)
        iou = float(np.median(scores))
        measured = bool(mat) and iou >= MEASURABLE_IOU
        if mat and not measured:
            warnings.append(UNCLEAR_SIZE)
    with metrics.stage("texture"):
        atlas, uv, textured = bake(views, images, masks, used, frame, vertices, faces, settings.atlas,
                                   settings.threads)
        compromises.append(f"Model disederhanakan menjadi {len(faces)} segitiga dengan tekstur {settings.atlas} piksel.")
    with metrics.stage("export"):
        triangles, points = export_model(work / "model.glb", vertices, faces, uv, atlas, settings, compromises)
        sizes = [cv2.imread(str(images / name)).shape[1::-1] for name in everything.names]
        capture = describe(everything, sizes, frame, vertices, iou, kind, registered / count,
                           video_quality=video_quality, used=views.subset(used))
        if capture["used_arc_deg"] < 300:
            warnings.append(ARC_WARNING.format(capture["used_arc_deg"]))
    return {
        "frames_used": count, "frames_registered": registered, "views_used": len(used),
        "reproj_error_px": round(everything.error, 3), "triangles": triangles, "vertices": points,
        "glb_bytes": (work / "model.glb").stat().st_size, "atlas_px": [settings.atlas] * 2,
        "arc_deg": capture["arc_deg"], "silhouette_iou": round(iou, 4),
        "silhouette_iou_min": round(float(min(scores)), 4), "textured_fraction": round(textured, 4),
        "capture": capture,
        "seconds": metrics.seconds, "peak_rss_mb": round(metrics.peak / (1 << 20), 1),
        "stage_peak_rss_mb": metrics.stage_rss, "stage_work_bytes": metrics.stage_disk,
        "poses": {"method": "mat" if mat else "features", "mat": mat},
        "scale": "millimetres" if mat else "unknown", "size_mm": size_mm(vertices) if measured else None,
        "volume_ml": volume_ml(vertices, faces) if measured else None,
        "warnings": warnings, "compromises": compromises,
    }


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                    encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--type", choices=("video", "photos"), required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--preset", choices=("fast", "preview", "detail"), required=True)
    options = parser.parse_args()
    output = options.out.resolve()
    output.mkdir(parents=True, exist_ok=True)
    source = options.input.resolve()
    try:
        if options.type == "video" and (not source.is_file() or source.parent == output
                                        and source.name in {"model.glb", "metrics.json", "error.json"}):
            raise CaptureError("bad_input", BAD_VIDEO)
        if options.type == "photos" and (not source.is_dir() or source in (output, *output.parents)):
            raise CaptureError("bad_input", BAD_PHOTOS)
        with tempfile.TemporaryDirectory(prefix=".v3d-", dir=output) as directory:
            work = Path(directory)
            metrics = reconstruct_capture(options.type, source, options.preset, work)
            write_json(work / "metrics.json", metrics)
            (output / "error.json").unlink(missing_ok=True)
            (work / "model.glb").replace(output / "model.glb")
            (work / "metrics.json").replace(output / "metrics.json")
        return 0
    except CaptureError as exc:
        code, message, status = exc.code, str(exc), 2
    except Exception:
        traceback.print_exc()
        code, message, status = "pipeline_failed", "Pemrosesan gagal, coba lagi nanti.", 1
    with tempfile.TemporaryDirectory(prefix=".v3d-error-", dir=output) as directory:
        path = Path(directory) / "error.json"
        write_json(path, {"code": code, "message": message})
        path.replace(output / path.name)
    return status


if __name__ == "__main__":
    sys.exit(main())
