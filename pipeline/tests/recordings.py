"""Real recordings through the whole Kilat pipeline, compared with accepted numbers and pictures.

recordings.py [CASE...]            run the cases, two at a time (all without names)
recordings.py CASE --from FOLDER   check a model.glb and metrics.json made elsewhere, such as on the Jetson
recordings.py CASE --accept        keep the new result as the reference, after looking at its picture
The recordings stay out of Git, in data/rekaman-uji. The shoe has no mat and needs COLMAP.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from render import draw, read

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]
CASES = {
    "rubik": "sharp edges and bright colours",
    "tube": "glossy, blurry edges: no size shown",
    "mouse": "dark and smooth",
    "shoe": "deep hollows, no mat",
    "turned": "the mat is turned, the phone stands still",
}
TURNS = (35, 125, 215, 305)
SIZE = 240


def run(case, output):
    model = Path(os.environ.get("V3D_MODEL", ROOT / ".cache/models/isnet-general-use.onnx"))
    command = [sys.executable, ROOT / "pipeline/pipeline.py", "--type", "video", "--preset", "fast",
               "--input", ROOT / f"data/rekaman-uji/{case}.mp4", "--out", output]
    done = subprocess.run(command, env={**os.environ, "V3D_MODEL": str(model)}, capture_output=True, text=True)
    if done.returncode:
        error = output / "error.json"
        raise SystemExit(f"{case}: pipeline failed\n{error.read_text() if error.exists() else ''}\n{done.stderr[-1500:]}")


def picture(path, like=None):
    """Four sides in colour over the same four as bare shape, turned to face the same way as the picture like."""
    model, turn = read(path), 0
    if like is not None:  # the front of a model is not fixed, another machine may pick another one
        small = cv2.resize(like[:SIZE], (SIZE, SIZE // 4), interpolation=cv2.INTER_AREA).astype(int)
        sides = [small[:, k * SIZE // 4:(k + 1) * SIZE // 4] for k in range(2)]
        turn = min(range(0, 360, 5), key=lambda t: sum(
            np.abs(draw(model, yaw + t, size=SIZE // 4)[0] - side).mean() for yaw, side in zip(TURNS, sides)))
    views = [draw(model, yaw + turn, size=SIZE) for yaw in TURNS]
    return np.vstack([np.hstack([view[k] for view in views]) for k in (0, 1)])


def tunnels(path):
    """Openings that go right through a closed model."""
    points, _, faces, _ = read(path)
    faces = np.unique(points, axis=0, return_inverse=True)[1].ravel()[faces]
    edges = np.unique(np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1), axis=0)
    return 1 - (len(np.unique(faces)) - len(edges) + len(faces)) // 2


def differences(metrics, image, reference, before, slack=1):
    """Everything that got worse or moved, in plain words. Another machine decodes and masks a little differently: slack."""
    found = []
    size, old = metrics["size_mm"], reference["size_mm"]
    if (size is None) != (old is None):
        found.append(f"size {old} became {size}")
    elif size:
        if any(abs(a - b) > slack * max(1.5, 0.015 * b) for a, b in zip(size, old)):
            found.append(f"size {old} became {size} mm")
        if abs(metrics["volume_ml"] / reference["volume_ml"] - 1) > 0.03 * slack:
            found.append(f"volume {reference['volume_ml']} became {metrics['volume_ml']} ml")
    if metrics["silhouette_iou"] < reference["silhouette_iou"] - 0.015 * slack:
        found.append(f"outline match {reference['silhouette_iou']} fell to {metrics['silhouette_iou']}")
    if metrics["tunnels"] > reference["tunnels"]:
        found.append(f"{metrics['tunnels']} holes right through, {reference['tunnels']} before")
    if metrics["views_used"] < 0.9 * reference["views_used"]:
        found.append(f"photos used {reference['views_used']} fell to {metrics['views_used']}")
    for k, yaw in enumerate(TURNS):
        cut = np.s_[:SIZE, k * SIZE:(k + 1) * SIZE]
        new, was = (i[SIZE:][cut].min(2) < 240 for i in (image, before))
        overlap = (new & was).sum() / max((new | was).sum(), 1)
        # Blurred: a shift of a pixel is no fault, another colour or a smear is.
        a, b = (cv2.GaussianBlur(i[cut], (0, 0), 4).astype(int) for i in (image, before))
        colour = np.abs(a - b)[new & was].mean() if (new & was).any() else 255
        if overlap < 1 - 0.04 * slack:
            found.append(f"shape from {yaw} degrees overlaps only {overlap:.3f}")
        if colour > 8 * slack:
            found.append(f"colours from {yaw} degrees differ by {colour:.1f} of 255")
    return found


def check(case, source, accept):
    output = source or Path(os.environ.get("V3D_TEST_LOGS", ROOT / "data/test-logs")) / "recordings" / case
    if source is None:
        recording = ROOT / f"data/rekaman-uji/{case}.mp4"
        if not recording.exists():
            return [f"{recording} is missing"]
        output.mkdir(parents=True, exist_ok=True)
        try:
            run(case, output)
        except SystemExit as error:
            return [str(error)]
    numbers, drawing = TESTS / f"reference/{case}.json", TESTS / f"reference/{case}.png"
    metrics = json.loads((output / "metrics.json").read_text()) | {"tunnels": tunnels(output / "model.glb")}
    image = picture(output / "model.glb", cv2.imread(str(drawing)) if source and not accept else None)
    cv2.imwrite(str(output / "picture.png"), image)
    if accept:
        keys = ("size_mm", "volume_ml", "silhouette_iou", "views_used", "tunnels")
        numbers.write_text(json.dumps({k: metrics[k] for k in keys}) + "\n")
        cv2.imwrite(str(drawing), image)
        return []
    return differences(metrics, image, json.loads(numbers.read_text()), cv2.imread(str(drawing)),
                       2 if source else 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="*", metavar="CASE", help=", ".join(CASES))
    parser.add_argument("--from", dest="source", type=Path)
    parser.add_argument("--accept", action="store_true")
    options = parser.parse_args()
    cases = options.cases or list(CASES)
    if set(cases) - set(CASES) or options.source and len(cases) != 1:
        parser.error("unknown case, or --from without exactly one case")
    failed = False
    if not options.source and not shutil.which("colmap") and "shoe" in cases:
        cases.remove("shoe")
        print("SKIP shoe - needs COLMAP, check it with --from and a Jetson result")
    with ThreadPoolExecutor(2) as pool:  # each run uses up to four cores
        for case, found in zip(cases, pool.map(lambda c: check(c, options.source, options.accept), cases)):
            failed |= bool(found)
            print("FAIL" if found else "PASS", case, "-", CASES[case], *(f"\n  {line}" for line in found), flush=True)
    return failed


if __name__ == "__main__":
    sys.exit(main())
