"""CPU-only capture reconstruction, invoked inside the pipeline container."""

import argparse
import json
import os
import re
import subprocess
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

from export import EMPTY_TEXTURE_COLOR, export_model
from frames import BAD_PHOTOS, BAD_VIDEO, MIN_VIEWS, NEED_VIEWS, CaptureError, select_frames
from geometry import NO_OBJECT, estimate_orbit, isolate, read_mesh, read_poses, write_mesh


@dataclass
class Settings:
    frames: int
    edge: int
    features: int
    depth: int
    neighbors: int
    threads: int
    triangles: int
    atlas: int
    glb_limit: int
    memory_mb: int


def resources():
    available = 4096
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            available = int(line.split()[1]) // 1024
            break
    for filename in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            available = min(available, int(Path(filename).read_text()) // (1 << 20))
        except (ValueError, OSError):
            pass
    cores = len(os.sched_getaffinity(0))
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        cores = min(cores, max(1, int(quota) // int(period)))
    except (ValueError, OSError):
        for directory in ("cpu", "cpu,cpuacct"):
            root = Path("/sys/fs/cgroup") / directory
            try:
                quota = int((root / "cpu.cfs_quota_us").read_text())
                period = int((root / "cpu.cfs_period_us").read_text())
            except (ValueError, OSError):
                continue
            if quota > 0 and period > 0:
                cores = min(cores, max(1, quota // period))
            break
    return available, cores


def configure(preset, compromises):
    memory, cores = resources()
    if preset == "preview":
        options = Settings(36, 1080, 3800, 608, 4, min(4, cores), 24_000, 1536, 4 << 20, memory)
    else:
        options = Settings(68, 1920, 7200, 1024, 5, min(8, cores), 65_000, 4096, 10 << 20, memory)
    if memory < (2100 if preset == "preview" else 4800):
        options.frames = min(options.frames, 30 if memory < 2100 else 48)
        options.edge = min(options.edge, 960 if memory < 2100 else 1440)
        options.features = min(options.features, 3000 if memory < 2100 else 4800)
        options.depth = min(options.depth, 480 if memory < 2100 else 768)
        options.neighbors = min(options.neighbors, 3 if memory < 2100 else 4)
        options.threads = min(options.threads, 2 if memory < 2100 else 4)
        options.atlas = min(options.atlas, 1024 if memory < 2100 else 2048)
        compromises.append(f"Pengaturan rekonstruksi dikurangi karena RAM tersedia {memory} MiB.")
    os.environ["OMP_NUM_THREADS"] = str(options.threads)
    cv2.setNumThreads(options.threads)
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
            while not done.wait(0.075):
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


def command(work, args, no_object_messages=(), pose_failure=False, check_logged_errors=False):
    log = work / "command.log"
    with log.open("wb") as stream:
        result = subprocess.run([str(a) for a in args], cwd=work, stdout=stream,
                                stderr=subprocess.STDOUT, timeout=10_800)
    logged_error = ""
    if check_logged_errors:
        with log.open(encoding="utf-8", errors="replace") as stream:
            logged_error = next((line.strip() for line in stream if re.search(r"\berror:\s+", line, re.I)), "")
    if result.returncode == 0 and not logged_error:
        return
    with log.open("rb") as stream:
        stream.seek(max(0, log.stat().st_size - 8192))
        tail = stream.read().decode("utf-8", errors="replace")
    if result.returncode >= 0:
        if pose_failure and "failed to create sparse model" in tail.lower():
            raise CaptureError("no_poses", NEED_VIEWS)
        if any(message in (logged_error + tail).lower() for message in no_object_messages):
            raise CaptureError("no_object", NO_OBJECT)
    print(tail, file=sys.stderr)
    if logged_error:
        raise RuntimeError(f"{args[0]} reported {logged_error}")
    raise RuntimeError(f"{args[0]} exited with status {result.returncode}")


def solve_poses(work, kind, count, settings):
    command(work, [
        "colmap", "feature_extractor", "--database_path", "features.sqlite",
        "--image_path", "images", "--ImageReader.single_camera", int(kind == "video"),
        "--ImageReader.camera_model", "SIMPLE_RADIAL", "--SiftExtraction.use_gpu", 0,
        "--SiftExtraction.num_threads", settings.threads,
        "--SiftExtraction.max_image_size", settings.edge,
        "--SiftExtraction.max_num_features", settings.features,
    ])
    command(work, [
        "colmap", "exhaustive_matcher", "--database_path", "features.sqlite",
        "--SiftMatching.use_gpu", 0, "--SiftMatching.num_threads", settings.threads,
        "--ExhaustiveMatching.block_size", 15,
    ])
    sparse = work / "sparse"
    sparse.mkdir()
    command(work, [
        "colmap", "mapper", "--database_path", "features.sqlite", "--image_path", "images",
        "--output_path", "sparse", "--Mapper.num_threads", settings.threads,
        "--Mapper.min_model_size", MIN_VIEWS,
    ], pose_failure=True)
    candidates = [(read_poses(p.parent), p.parent) for p in sparse.glob("*/images.bin")]
    if not candidates:
        raise CaptureError("no_poses", NEED_VIEWS)
    poses, model = max(candidates, key=lambda item: (len(item[0].names), item[0].points))
    if len(poses.names) < max(MIN_VIEWS, 0.45 * count) or poses.points < 100 or not 0 <= poses.error <= 3:
        raise CaptureError("no_poses", "Rekam ulang benda bertekstur dari sudut yang saling bertumpang tindih.")
    return poses, model


def undistort_images(work, model, settings):
    """Write the registered images and their rectified COLMAP camera model."""
    dense = work / "dense"
    dense.mkdir()
    command(work, [
        "colmap", "image_undistorter", "--image_path", "images", "--input_path", model,
        "--output_path", "dense", "--output_type", "COLMAP", "--max_image_size", settings.edge,
    ])
    return dense


def mvs_command(work, tool, settings, *args, no_object_messages=()):
    command(work, [tool, "--max-threads", settings.threads, *args], no_object_messages, check_logged_errors=True)


def densify(work, settings):
    mvs_command(work, "InterfaceCOLMAP", settings, "-i", "dense/", "-o", "scene.mvs",
                "--image-folder", "images/")
    mvs_command(
        work, "DensifyPointCloud", settings, "-i", "scene.mvs", "-o", "dense.mvs",
        "--resolution-level", 0, "--min-resolution", 240, "--max-resolution", settings.depth,
        "--number-views", settings.neighbors, "--number-views-fuse", 2,
        "--iters", 3, "--geometric-iters", 1, "--remove-dmaps", 1,
        no_object_messages=("empty point-cloud", "no points to be reconstructed",
                            "no depth-maps", "point cloud is empty"),
    )


def reconstruct(work, settings, orbit, warnings):
    mvs_command(
        work, "ReconstructMesh", settings, "-i", "dense.mvs", "-o", "surface.mvs",
        "--remove-spurious", 12, "--close-holes", 12, "--smooth", 1, "--crop-to-roi", 0,
        no_object_messages=("empty point-cloud", "mesh reconstruction failed", "point cloud is empty"),
    )
    vertices, faces = read_mesh(work / "surface.ply")
    vertices, faces, up, isolated = isolate(vertices, faces, orbit, warnings)
    write_mesh(work / "object.ply", vertices, faces)
    return len(faces), up, isolated


def texture(work, settings, triangle_count, compromises):
    ratio = min(1, (settings.triangles - 100) / triangle_count)
    if ratio < 1:
        compromises.append(f"Mesh {triangle_count} segitiga disederhanakan hingga batas {settings.triangles}.")
    source_atlas = 1 << (settings.atlas - 1).bit_length()
    mvs_command(
        work, "TextureMesh", settings, "-i", "dense.mvs", "-m", "object.ply",
        "-o", "textured.mvs", "--export-type", "obj", "--close-holes", 0,
        "--decimate", f"{ratio:.6f}", "--max-texture-size", source_atlas, "--empty-color", EMPTY_TEXTURE_COLOR,
        "--global-seam-leveling", 0, "--local-seam-leveling", 0,
        no_object_messages=("empty mesh", "no texture patches", "no valid images left"),
    )


def reconstruct_capture(kind, source, preset, work):
    warnings, compromises = [], []
    settings = configure(preset, compromises)
    metrics = Metrics(work)
    with metrics.stage("frames"):
        count = select_frames(kind, source, work, settings, compromises)
    with metrics.stage("poses"):
        compromises.append(f"Ekstraksi fitur dibatasi hingga {settings.features} titik per bingkai.")
        poses, model = solve_poses(work, kind, count, settings)
        orbit = estimate_orbit(poses)
        if len(poses.names) < count:
            warnings.append(f"Posisi kamera berhasil dihitung untuk {len(poses.names)} dari {count} bingkai.")
    with metrics.stage("dense"):
        undistort_images(work, model, settings)
        compromises.append(f"Peta kedalaman dibatasi {settings.depth} piksel dan {settings.neighbors} pandangan tetangga.")
        densify(work, settings)
    with metrics.stage("mesh"):
        initial_faces, up, isolated = reconstruct(work, settings, orbit, warnings)
    with metrics.stage("texture"):
        texture(work, settings, initial_faces, compromises)
    with metrics.stage("export"):
        triangles, atlas, vertices, uncovered = export_model(
            work / "model.glb", work / "textured.obj", up, settings, compromises, warnings,
        )
    return {
        "frames_used": count, "frames_registered": len(poses.names),
        "reproj_error_px": round(poses.error, 3), "triangles": triangles, "vertices": vertices,
        "glb_bytes": (work / "model.glb").stat().st_size, "atlas_px": atlas,
        "untextured_surface_fraction": round(uncovered, 4), "object_isolated": isolated,
        "seconds": metrics.seconds, "peak_rss_mb": round(metrics.peak / (1 << 20), 1),
        "stage_peak_rss_mb": metrics.stage_rss, "stage_work_bytes": metrics.stage_disk,
        "scale": "unknown", "warnings": warnings, "compromises": compromises,
    }


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                    encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--type", choices=("video", "photos"), required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--preset", choices=("preview", "detail"), required=True)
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
        with tempfile.TemporaryDirectory(prefix=".abadi3d-", dir=output) as directory:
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
    with tempfile.TemporaryDirectory(prefix=".abadi3d-error-", dir=output) as directory:
        path = Path(directory) / "error.json"
        write_json(path, {"code": code, "message": message})
        path.replace(output / path.name)
    return status


if __name__ == "__main__":
    sys.exit(main())
