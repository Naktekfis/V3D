"""The GPU helper protocol, and the fall back to the CPU when the helper breaks."""

import os
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import masks

HELPER = """#!{python}
import sys, numpy as np
rounds = int(open(sys.argv[1]).read())
while rounds:
    data = sys.stdin.buffer.read(3 * 4 * {size} ** 2)
    if not data: break
    sys.stdout.buffer.write(np.frombuffer(data, np.float32).reshape(3, {size}, {size})[0].tobytes())
    sys.stdout.flush(); rounds -= 1
"""


def main():
    image = np.zeros((300, 200, 3), np.uint8)
    image[100:200, 50:150] = 255
    with tempfile.TemporaryDirectory() as folder:
        helper, engine = Path(folder, "helper"), Path(folder, "engine")
        helper.write_text(HELPER.format(python=sys.executable, size=masks.SIZE))
        helper.chmod(0o700)
        engine.write_text("2")
        os.environ["ABADI3D_GPU"] = f"{helper}:{engine}"
        segment = masks.Segmenter(1)
        slow = []
        segment.on_cpu = lambda batch: slow.append(1) or batch[0, 0]
        for round_ in range(3):
            mask = segment(image)
            assert mask.shape == (300, 200) and (mask[110:190, 60:140] == 255).all() and not mask[:90].any()
            assert len(slow) == (round_ == 2), "only the image after the helper stopped may use the CPU"
        assert segment.gpu is None
        os.environ["ABADI3D_GPU"] = f"{helper}:{folder}/missing"
        assert masks.Segmenter(1).gpu is None
    print("PASS segmenter")


if __name__ == "__main__":
    main()
