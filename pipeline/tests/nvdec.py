"""Exercise NVDEC selection and FFmpeg fallback with a fake gst-launch."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import frames
from badvideo import draw, ffmpeg, write_video


def fake_gst():
    args = sys.argv[2:]
    settings = dict(arg.split("=", 1) for arg in args if "=" in arg and "," not in arg)
    rate = int(next(arg.split("framerate=")[1].split("/")[0]
                    for arg in args if "framerate=" in arg))
    width, height = map(int, re.search(r"width=(\d+),height=(\d+)", " ".join(args)).groups())
    fd = int(settings["fd"])
    Path(os.environ["FAKE_GST_PID"]).write_text(str(os.getpid()))
    print("Decoder chatter on stdout", flush=True)
    print("(Argus) Error from fake decoder", file=sys.stderr, flush=True)
    assert "h264parse" in args
    assert "format=BGRx" in " ".join(args)

    mode = os.environ["FAKE_GST_MODE"]
    if mode != "ok":
        with os.fdopen(fd, "wb") as output:
            count = {"exit": 4 * rate, "short": 2, "partial": 4 * rate,
                     "excess": 4 * rate + 3, "hang": 1}[mode]
            for _ in range(count):
                output.write(bytes(width * height * 4))
            if mode == "partial":
                output.write(b"\0")
            output.flush()
            if mode == "hang":
                time.sleep(60)
        return 1 if mode == "exit" else 0

    rotation = {"0": "", "1": ",transpose=cclock", "2": ",hflip,vflip", "3": ",transpose=clock"}
    filters = f"fps={rate}{rotation[settings['flip-method']]},scale={width}:{height},setsar=1"
    os.set_inheritable(fd, True)
    os.execvp("ffmpeg", ["ffmpeg", "-nostdin", "-v", "error", "-noautorotate",
                         "-i", settings["location"], "-filter_threads", "1", "-vf", filters,
                         "-pix_fmt", "bgr0", "-threads", "1", "-f", "rawvideo", f"pipe:{fd}"])


class NvdecTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workspace = tempfile.TemporaryDirectory(prefix="vt3d-nvdec-")
        cls.addClassCleanup(workspace.cleanup)
        cls.root = Path(workspace.name)
        cls.gst = cls.root / "gst-launch"
        cls.gst.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{Path(__file__).resolve()}' --fake-gst \"$@\"\n")
        cls.gst.chmod(0o700)
        cls.device = cls.root / "nvdec"
        cls.device.touch()
        cls.base = cls.root / "normal.mp4"
        original = cls.root / "mpeg4.mp4"
        write_video(original, draw(4, "normal"))
        ffmpeg("-i", original, "-c:v", "libx264", "-threads", 1, "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", cls.base)

    def extract(self, source, mode=None):
        with tempfile.TemporaryDirectory(dir=self.root) as directory:
            scratch = Path(directory)
            pid_file = scratch / "pid"
            quality = frames.VideoQuality()
            compromises = []
            with (patch.object(frames, "GST_LAUNCH", self.gst, create=True),
                  patch.object(frames, "NVDEC_DEVICE", self.device if mode else self.root / "missing",
                               create=True),
                  patch.object(frames, "NVDEC_TIMEOUT", 1 if mode == "hang" else 15, create=True),
                  patch.dict(os.environ, FAKE_GST_MODE=mode or "ok", FAKE_GST_PID=str(pid_file))):
                fds = set(os.listdir("/proc/self/fd"))
                candidates, total = frames.video_candidates(source, scratch, 8, 280, 1,
                                                            compromises, quality)
                self.assertEqual(set(os.listdir("/proc/self/fd")), fds)
            log = (scratch / "decoder.log").read_text()
            if pid_file.exists():
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(pid_file.read_text()), 0)
                self.assertIn("Decoder chatter on stdout", log)
                self.assertIn("(Argus) Error", log)
            self.assertEqual({p for _, p in candidates}, set(scratch.glob("clip*.jpg")))
            return ((total, quality, compromises, [path.name for _, path in candidates],
                     [path.read_bytes() for _, path in candidates]), pid_file.exists())

    def test_rotations(self):
        for angle in (0, 90, 180, -90):
            with self.subTest(angle=angle):
                source = self.root / f"rotation-{angle}.mp4"
                ffmpeg("-i", self.base, "-c", "copy", "-metadata:s:v:0", f"rotate={angle}", source)
                cpu, used_gst = self.extract(source)
                self.assertFalse(used_gst)
                gpu, used_gst = self.extract(source, "ok")
                self.assertTrue(used_gst)
                self.assertEqual(gpu[:4], cpu[:4])
                self.assertEqual(gpu[4], cpu[4])

    def test_fallback(self):
        cpu, _ = self.extract(self.base)
        for mode in ("exit", "short", "partial", "excess", "hang"):
            with self.subTest(mode=mode):
                start = time.monotonic()
                result, used_gst = self.extract(self.base, mode)
                self.assertTrue(used_gst)
                self.assertEqual(result, cpu)
                if mode == "hang":
                    self.assertLess(time.monotonic() - start, 10)

    def test_ineligible_inputs(self):
        odd = self.root / 'unsafe ! "name".mp4'
        shutil.copyfile(self.base, odd)
        mkv = self.root / "different-container.mkv"
        ffmpeg("-i", self.base, "-c", "copy", mkv)
        mobile = self.root / "3gp-with-mp4-extension.mp4"
        ffmpeg("-i", self.base, "-c", "copy", "-f", "3gp", mobile)
        for source in (odd, mkv, mobile, self.root / "mpeg4.mp4"):
            with self.subTest(source=source.name):
                cpu, _ = self.extract(source)
                result, used_gst = self.extract(source, "ok")
                self.assertFalse(used_gst)
                self.assertEqual(result, cpu)


if __name__ == "__main__":
    if "--fake-gst" in sys.argv:
        sys.exit(fake_gst())
    unittest.main()
