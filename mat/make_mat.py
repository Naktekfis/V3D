"""Generate the printable tracking mats as vector PDFs for A3 paper. Usage: make_mat.py [folder]

The two A4 designs share one A3 sheet, to be cut in half. The illustrated mat also comes on a single A4 page.
"""
import sys
from pathlib import Path

import cv2
import numpy as np

import art

MM = 72 / 25.4
PAGE = (420.0, 297.0)
HALF = (210.0, 297.0)
TOP = 22.0
FAMILY = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11)
NOTE = "Cetak A3, skala 100% \\(Actual size\\), kertas doff, tanpa laminasi"


def grid(first, cols, rows, tag, gap, skip=(), page=PAGE, top=TOP):
    """Tag id -> (x, y, size) in millimetres from the top-left page corner."""
    left = (page[0] - cols * tag - (cols - 1) * gap) / 2
    return {first + r * cols + c: (left + c * (tag + gap), top + r * (tag + gap), tag)
            for r in range(rows) for c in range(cols) if (c, r) not in skip}


def chessboard(first, cols, rows, square, tag):
    """Black squares and the tags inside the white ones."""
    left, inset = (PAGE[0] - cols * square) / 2, (square - tag) / 2
    cells = [(left + c * square, TOP + r * square, (c + r) % 2) for r in range(rows) for c in range(cols)]
    white = [(x, y) for x, y, odd in cells if odd]
    return ([(x, y) for x, y, odd in cells if not odd],
            {first + i: (x + inset, y + inset, tag) for i, (x, y) in enumerate(white)})


# Ids never repeat between designs, so one visible tag tells which mat is in use.
SQUARES, CHESS_TAGS = chessboard(300, 10, 6, 40.0, 30.0)
MATS = {
    "a-tengah-kosong": grid(0, 8, 5, 40.0, 10.0, {(c, r) for c in (3, 4) for r in (1, 2, 3)}),
    "b-tag-rapat": grid(100, 13, 8, 24.0, 6.0),
    "c-papan-catur": CHESS_TAGS,
    "d-tekstur-acak": grid(500, 4, 3, 32.0, 72.0),
    "a4-a-tengah-kosong": grid(204, 4, 5, 40.0, 10.0, {(c, r) for c in (1, 2) for r in (1, 2, 3)}, HALF, 14.0),
    "a4-b-tag-rapat": grid(330, 6, 8, 26.0, 6.0, page=HALF, top=14.0),
}


def page_of(name):
    return HALF if name.startswith("a4") else PAGE


def speckle(tags):
    """Random grey polygons of many sizes that keep clear of the tags."""
    rng = np.random.default_rng(7)
    shapes = []
    for size in np.sort(rng.uniform(np.log(1.2), np.log(13), 5200))[::-1]:
        radius = np.exp(size)
        x, y = rng.uniform((12 + radius, TOP + radius), (408 - radius, 262 - radius))
        if any(tx - 5 - radius < x < tx + side + 5 + radius and ty - 5 - radius < y < ty + side + 5 + radius
               for tx, ty, side in tags.values()):
            continue
        angles = np.sort(rng.uniform(0, 2 * np.pi, rng.integers(3, 7)))
        points = np.c_[x + radius * np.cos(angles), y + radius * np.sin(angles)]
        shapes.append((rng.choice([0, 0.35, 0.7, 1]), points))
    return shapes


def draw(name, tags):
    ops, small = [], page_of(name) == HALF

    def rect(x, y, w, h):
        ops.append(f"{x * MM:.3f} {(PAGE[1] - y - h) * MM:.3f} {w * MM:.3f} {h * MM:.3f} re f")

    def text(x, y, value):
        ops.append(f"BT /F1 10 Tf {x * MM:.3f} {(PAGE[1] - y) * MM:.3f} Td ({value}) Tj ET")

    if name.startswith("d"):
        for grey, points in speckle(tags):
            path = " l ".join(f"{x * MM:.2f} {(PAGE[1] - y) * MM:.2f}" for x, y in points)
            ops.append(f"{grey} g {path.replace(' l ', ' m ', 1)} l h f")
    ops.append("0 g")
    if name.startswith("c"):
        for x, y in SQUARES:
            rect(x, y, 40, 40)
    for tag, (x, y, side) in tags.items():
        cell = side / 8
        bits = cv2.aruco.generateImageMarker(FAMILY, tag, 8) < 128
        for r, row in enumerate(bits):
            c = 0
            while c < 8:
                end = c
                while end < 8 and row[end]:
                    end += 1
                if end > c:
                    # A 0.02 mm overlap hides hairlines between rows.
                    rect(x + c * cell, y + r * cell, (end - c) * cell, cell + (0.02 if r < 7 else 0))
                c = end + 1
    left, base = 15.0, 278.0
    rect(left, base, 100, 0.4)
    for i in range(11):
        tall = 4 if i % 5 == 0 else 2.5
        rect(left + i * 10 - (0.4 if i == 10 else 0), base - tall, 0.4, tall)
    text(left + 103, base + 0.6, "100 mm")
    if small:
        text(left + 123, base + 0.6, f"Vt3D A4 {name[3].upper()}  \\267  Skala 100%")
    else:
        text(left + 135, base + 0.6, f"Vt3D {name[0].upper()}  \\267  {NOTE}")
    return "\n".join(ops).encode("latin-1")


def draw_art(theme):
    """The illustrated page as PDF operators, from the bottom left corner of its page."""
    ops = []
    for ink, points in art.page(theme):
        path = " l ".join(f"{x * MM:.2f} {(art.HEIGHT - y) * MM:.2f}" for x, y in points)
        ops.append(" ".join(f"{v / 255:.3f}" for v in art.rgb(ink)) + f" rg {path.replace(' l ', ' m ', 1)} l h f")
    left, base = 12.0, 283.0
    ops.append(" ".join(f"{v / 255:.3f}" for v in art.rgb("ink")) + " rg")
    marks = [(left, base, 100, 0.4)] + [(left + i * 10 - (0.4 if i == 10 else 0), base - (4 if i % 5 == 0 else 2.5), 0.4,
                                         4 if i % 5 == 0 else 2.5) for i in range(11)]
    for x, y, w, h in marks:
        ops.append(f"{x * MM:.3f} {(art.HEIGHT - y - h) * MM:.3f} {w * MM:.3f} {h * MM:.3f} re f")
    ops.append(f"BT /F1 8 Tf {left * MM:.3f} {(art.HEIGHT - base - 4) * MM:.3f} Td "
               "(100 mm  \\267  cetak skala 100%, kertas doff) Tj ET")
    return "\n".join(ops).encode("latin-1")


def side_by_side(left, right):
    """Two A4 pages on one A3 sheet with a cutting line."""
    middle, high = HALF[0] * MM, PAGE[1] * MM
    cut = f"q 0.6 G 0.5 w [6 4] 0 d {middle:.3f} 0 m {middle:.3f} {high:.3f} l S Q\n".encode()
    return cut + left + f"\nq 1 0 0 1 {middle:.3f} 0 cm\n".encode() + right + b"\nQ"


def pdf(stream, page=PAGE):
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R /ViewerPreferences << /PrintScaling /None >> >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page[0] * MM:.4f} {page[1] * MM:.4f}] "
         "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>").encode(),
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return bytes(out + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % start)


if __name__ == "__main__":
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent)
    halves = []
    for mat, tags in MATS.items():
        if page_of(mat) == PAGE:
            (folder / f"vt3d-alas-{mat}.pdf").write_bytes(pdf(draw(mat, tags)))
        else:
            halves.append(draw(mat, tags))
    (folder / "vt3d-alas-a4-potong-dua.pdf").write_bytes(pdf(side_by_side(*halves)))
    for name in art.art_files():
        stream = draw_art(name.removeprefix("a4-ajaib-"))
        (folder / f"vt3d-alas-{name}.pdf").write_bytes(pdf(stream, HALF))
        (folder / f"vt3d-alas-{name}-a3-isi-dua.pdf").write_bytes(pdf(side_by_side(stream, stream)))
