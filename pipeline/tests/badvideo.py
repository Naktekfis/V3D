"""Exercise capture selection and CLI errors with synthetic MP4s and known poses."""

import io
import json
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import frames
import pipeline
from carving import scene
from export import read_glb

WIDTH, HEIGHT, FPS = 320, 240, 24


def draw(seconds, effect):
    rng = np.random.default_rng(43)
    background = np.full((HEIGHT, WIDTH + 480, 3), 150, np.uint8)
    for x, y in rng.integers((0, 0), (background.shape[1], HEIGHT), (1500, 2)):
        cv2.circle(background, (x, y), 5, (72, 80, 85), -1)
    for index in range(seconds * FPS):
        shift = 0 if effect == "still" else 4 * index
        image = background[:, shift:shift + WIDTH].copy()
        x = 130 - shift // 8
        cv2.rectangle(image, (x, 64), (x + 86, 186), (40, 190, 230), -1)
        for y in range(75, 184, 16):
            cv2.line(image, (x + 8, y), (x + 78, y + 5), (90, 55, 40), 3)
        if effect == "dark_object":
            image[64:187, x:x + 87] //= 5
        if effect == "evening":
            image = (image * 0.55).astype(np.uint8)
        if effect == "dark":
            image = (image * 0.25).astype(np.uint8)
        if (effect == "blur" or effect == "partial" and index < seconds * FPS // 2
                or effect == "handheld" and index % 8 == 0):
            image = cv2.GaussianBlur(image, (0, 0), 5)
        yield image


def ffmpeg(*args, raw=None):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *map(str, args)],
                   input=raw, capture_output=True, check=True, timeout=10)


def write_video(path, pictures, size=(WIDTH, HEIGHT)):
    ffmpeg("-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{size[0]}x{size[1]}",
           "-r", FPS, "-i", "pipe:0", "-c:v", "mpeg4", "-q:v", 2, "-threads", 1,
           "-movflags", "+faststart", path, raw=b"".join(image.tobytes() for image in pictures))


def run_cli(source, out):
    args = [str(pipeline.__file__), "--type", "video", "--input", str(source),
            "--out", str(out), "--preset", "preview"]
    with patch.object(sys, "argv", args), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as stderr:
        status = pipeline.main()
    error = out / "error.json"
    detail = json.loads(error.read_text()) if error.exists() else stderr.getvalue().strip().splitlines()[-1:]
    return status, detail


def reject(source, out, codes, *advice):
    status, error = run_cli(source, out)
    assert status == 2 and isinstance(error, dict), f"status {status}, {error}"
    assert error.get("code") in codes, error
    assert all(text.lower() in error["message"].lower() for text in advice), error
    assert {path.name for path in out.iterdir()} == {"error.json"}, "keluaran selain error.json"
    return f"status 2, {error['message']}"


def select(source, work):
    work.mkdir()
    config = pipeline.configure("preview")
    count = frames.select_frames("video", source, work, config, [])
    paths = sorted((work / "images").glob("*.jpg"))
    assert count == len(paths) and count >= frames.MIN_VIEWS, f"{count} bingkai terpilih"
    return [cv2.imread(str(path)) for path in paths]


def compare(source, work, baseline, rotate=False):
    selected = select(source, work)
    if rotate:
        assert all(photo.shape[:2] == (WIDTH, HEIGHT) for photo in selected), "ukuran bingkai bukan potret"
        expected = cv2.rotate(baseline[0], cv2.ROTATE_90_COUNTERCLOCKWISE)
        assert np.mean(cv2.absdiff(selected[0], expected)) < 3, "bingkai awal salah orientasi"
    else:
        assert len(selected) == len(baseline), f"{len(selected)} vs {len(baseline)} bingkai"
        assert all(np.array_equal(found, original) for found, original in zip(selected, baseline)), "audio mengubah bingkai"
    return f"{len(selected)} bingkai, ukuran {selected[0].shape[1::-1]}"


def quality(source, out, arc, advice, check_frames=None, *, first_half=False):
    settings = pipeline.configure("preview")
    settings.resolution, settings.atlas, settings.views = 72, 256, 16

    def known_poses(work, count):
        selected = sorted((work / "images").glob("*.jpg"))
        if check_frames:
            check_frames(selected)
        views, masks, photos = scene(np.random.default_rng(7), arc, count)
        rendered = work / "rendered"
        rendered.mkdir()
        for name, photo in zip(views.names, photos):
            assert cv2.imwrite(str(rendered / name), photo), name
        masks_by_name.update(zip(views.names, masks))
        return views, rendered, None

    masks_by_name = {}
    def pick(views, *args):
        pool = views.subset(np.arange(len(views.names) // 2)) if first_half else views
        return pick_views(pool, *args)

    pick_views = pipeline.pick_views
    with (patch.object(pipeline, "pick_views", side_effect=pick),
          patch.object(pipeline, "configure", return_value=settings),
          patch.object(pipeline, "mat_poses", side_effect=known_poses),
          patch.object(pipeline, "Segmenter"),
          patch.object(pipeline, "locate", side_effect=lambda views, images, segment, centre: (centre, 1.05, None)),
          patch.object(pipeline, "segment_views", side_effect=lambda views, *_: [masks_by_name[n] for n in views.names])):
        status, error = run_cli(source, out)
    assert status == 0, f"status {status}, {error}"
    assert not (out / "error.json").exists(), "error.json ada untuk klip yang berhasil"
    vertices, faces, *_ = read_glb(out / "model.glb")
    assert len(vertices) and len(faces), "GLB kosong"
    metrics = json.loads((out / "metrics.json").read_text())
    tips = metrics["capture"]["tips"]
    if first_half:
        assert metrics["arc_deg"] > 340, metrics["arc_deg"]
        used = metrics["capture"].get("used_arc_deg", metrics["arc_deg"])
        assert 155 < used < 180, used
        assert any(f"{used:.0f} derajat" in warning for warning in metrics["warnings"]), metrics["warnings"]
    if arc == 90:
        assert 75 < metrics["arc_deg"] < 105, f"cakupan {metrics['arc_deg']}°"
    if advice:
        assert len(tips) == 1 and all(text in tips[0].lower() for text in advice), tips
    else:
        assert not tips, tips
    if arc == 90 or first_half:
        assert any("sisi yang tidak terekam" in warning.lower() for warning in metrics["warnings"])
    return f"GLB, {metrics['frames_used']} bingkai, {tips[0] if tips else 'tanpa saran'}"


def sharp_half(paths):
    scores = [cv2.Laplacian(cv2.imread(str(path), cv2.IMREAD_GRAYSCALE), cv2.CV_32F).var() for path in paths]
    assert min(scores) > 35, f"bingkai buram masih dipilih, variansi minimum {min(scores):.1f}"


def confirm_motion(source):
    # Check that the decoded fixture still has repeatable tracks, independently of frame selection.
    video = cv2.VideoCapture(str(source))
    previous, good_pairs = None, 0
    try:
        for i in range(int(video.get(cv2.CAP_PROP_FRAME_COUNT))):
            ok, image = video.read()
            assert ok, f"bingkai sintetis {i} gagal didekode"
            if i % 3:
                continue
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            if previous is not None:
                points = cv2.goodFeaturesToTrack(previous, 100, 0.01, 7)
                assert points is not None, f"bingkai sintetis {i - 3} tidak punya titik lacak"
                new, found, _ = cv2.calcOpticalFlowPyrLK(previous, gray, points, None)
                shift = (new - points)[:, 0, 0]
                good_pairs += np.count_nonzero((found[:, 0] == 1) & (shift < -2)) >= 25
            previous = gray
    finally:
        video.release()
    assert good_pairs >= 7, f"hanya {good_pairs} pasang bingkai sintetis yang punya gerakan terlacak"


def quarter(source, out):
    views, masks, photos = scene(np.random.default_rng(7), arc=90, count=96)
    for i, photo in enumerate(photos):
        pixel, depth = views.project(i, views.points[:400].astype(np.float32))
        for x, y in np.rint(pixel[depth > 0]).astype(int):
            if 0 <= x < photo.shape[1] and 0 <= y < photo.shape[0] and not masks[i][y, x]:
                cv2.circle(photo, (x, y), 5, (60, 70, 50), -1)
    write_video(source, (cv2.resize(photo, (240, 320), interpolation=cv2.INTER_AREA) for photo in photos), (240, 320))
    return quality(source, out, 90, ("kelilingi",))


def main(work):
    baseline_path = work / "normal.mp4"
    write_video(baseline_path, draw(4, "normal"))
    baseline = None

    def short_control():
        nonlocal baseline
        baseline = select(baseline_path, work / "control")
        return f"{len(baseline)} bingkai terpilih"

    def quality_video(name, advice=(), check=None):
        path = work / f"{name}.mp4"
        write_video(path, draw(4, name))
        if name == "dark":
            confirm_motion(path)
        return quality(path, work / name, 360, advice, check)

    def rejected_video(name, seconds, code, *advice):
        path = work / f"{name}.mp4"
        write_video(path, draw(seconds, name))
        confirm_motion(path)
        return reject(path, work / name, (code,), *advice)

    def invalid(name, data, codes=("bad_input",), advice="Rekam ulang"):
        path = work / f"{name}.mp4"
        path.write_bytes(data)
        return reject(path, work / name, codes, advice)

    def still():
        path = work / "still.mp4"
        write_video(path, draw(4, "still"))
        return reject(path, work / "still", ("too_few_views", "no_poses"), "kelilingi")

    def featureless_opening():
        path = work / "opening.mp4"
        opening = np.zeros((HEIGHT, WIDTH, 3), np.uint8)
        opening[:, WIDTH // 2:] = 255
        score, gray = frames.describe(opening)
        features = frames.track(gray)
        assert score >= frames.MIN_SHARPNESS and (features is None or len(features) < frames.MIN_TRACKS)
        write_video(path, [opening] * FPS + list(draw(4, "normal")))
        selected = select(path, work / "opening")
        assert len(selected) >= 30, len(selected)
        features = frames.track(frames.describe(selected[0])[1])
        assert features is not None and len(features) >= frames.MIN_TRACKS
        return f"{len(selected)} bingkai terpilih"

    def remux(name, *args):
        path = work / f"{name}.mp4"
        ffmpeg("-i", baseline_path, *args, path)
        assert baseline is not None, "kontrol 4 detik gagal"
        return compare(path, work / name, baseline, rotate=name == "portrait")

    tests = [
        ("pendek 1 detik", lambda: rejected_video("one", 1, "too_few_views", "rekam ulang", "sedikitnya dua detik", "mengelilingi benda")),
        ("pendek 4 detik", short_control),
        ("busur bingkai terpakai", lambda: quality(
            baseline_path, work / "used-arc", 360, ("kelilingi",), first_half=True)),
        ("gelap", lambda: quality_video("dark", ("tambah", "cahaya ruangan"))),
        ("sangat buram", lambda: rejected_video("blur", 4, "too_blurry", "rekam ulang", "cahaya cukup", "fokus terkunci", "gerakan pelan")),
        ("sebagian buram", lambda: quality_video("partial", ("lebih pelan", "kunci fokus"), sharp_half)),
        ("benda gelap di ruang terang", lambda: quality_video("dark_object")),
        ("ruang dengan cahaya malam normal", lambda: quality_video("evening")),
        ("rekaman tangan dengan sesekali buram", lambda: quality_video("handheld")),
        ("kamera diam", still),
        ("pembuka tanpa fitur", featureless_opening),
        ("seperempat putaran", lambda: quarter(work / "quarter.mp4", work / "quarter")),
        ("MP4 terpotong", lambda: invalid("truncated", baseline_path.read_bytes()[:baseline_path.stat().st_size // 2])),
        ("berkas kosong", lambda: invalid("empty", b"")),
        ("teks berekstensi MP4", lambda: invalid("text", b"Ini tulisan, bukan video.\n")),
        ("metadata potret", lambda: remux("portrait", "-c", "copy", "-metadata:s:v:0", "rotate=90")),
        ("video bersuara", lambda: remux("audio", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000",
                                         "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-shortest")),
    ]
    failed = 0
    for name, check in tests:
        try:
            result = check()
        except Exception as exc:
            failed += 1
            detail = getattr(exc, "stderr", None) or str(exc) or type(exc).__name__
            if isinstance(detail, bytes):
                detail = detail.decode(errors="replace")
            print(f"FAIL {name} | {' '.join(detail.splitlines())}")
        else:
            print(f"PASS {name} | {result}")
    print(f"{len(tests) - failed} PASS, {failed} FAIL. COLMAP dan model segmentasi digantikan "
          "pose dan siluet sintetis; potret, audio dan kontrol 4 detik diuji sampai seleksi bingkai.")
    return bool(failed)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="abadi3d-badvideo-") as scratch:
        sys.exit(main(Path(scratch)))
