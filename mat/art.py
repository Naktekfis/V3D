"""Cute mats: stickers drawn as plain polygons, so the printed page and the reference picture agree.

Nothing is near black, so a dark object never blends into the print, and the middle stays plain.
No spot repeats at the same size and angle, which is what lets the camera pose be read from the picture.
All lengths are millimetres on an A4 page, y down. The pipeline compares photos with the PNG beside this
file, never with a fresh drawing: other NumPy versions may place the stickers differently.
"""
from pathlib import Path

import cv2
import numpy as np

INKS = dict(ink="#4a3f73", teal="#2f919a", mint="#8fd3b6", coral="#f2786b", pink="#f7a8b8", sun="#f5b83d",
            sky="#6fb3e0", lilac="#a58bd6", leaf="#5fae6e", cream="#fde8c4", brown="#b9794f", red="#e2554f",
            white="#ffffff")
WIDTH, HEIGHT = 210.0, 297.0
DENSITY = 5  # pixels per millimetre in the reference picture
STAGE = 42.0  # radius of the blank middle
TURN = np.linspace(0, 2 * np.pi, 49)[:-1]


def art_files():
    """Mat name -> reference picture, for the designs that were printed."""
    return {path.stem: path for path in sorted(Path(__file__).parent.glob("a4-ajaib-*.png"))}


def rgb(ink):
    return tuple(int(INKS[ink][i:i + 2], 16) for i in (1, 3, 5))


def turned(points, degrees):
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return np.asarray(points, float) @ np.array([[c, s], [-s, c]])


def oval(x, y, a, b=None, degrees=0):
    return turned(np.c_[a * np.cos(TURN), (b or a) * np.sin(TURN)], degrees) + (x, y)


def smooth(points, steps=8):
    """Closed curve through the points (Catmull-Rom)."""
    b = np.asarray(points, float)
    a, c, d = np.roll(b, 1, 0), np.roll(b, -1, 0), np.roll(b, -2, 0)
    t = np.linspace(0, 1, steps, endpoint=False)[None, :, None]
    a, b, c, d = (p[:, None] for p in (a, b, c, d))
    curve = b + 0.5 * t * (c - a + t * (2 * a - 5 * b + 4 * c - d + t * (3 * b - a - 3 * c + d)))
    return curve.reshape(-1, 2)


def stroke(points, width):
    """Thick line with round ends."""
    points = np.asarray(points, float)
    ahead = np.gradient(points, axis=0)
    ahead /= np.linalg.norm(ahead, axis=1)[:, None]
    side = np.c_[-ahead[:, 1], ahead[:, 0]] * width / 2
    bow = np.linspace(0, np.pi, 9)[:, None]

    def cap(end, way):
        return end + width / 2 * (np.cos(bow) * [-way[1], way[0]] + np.sin(bow) * way)

    return np.vstack([cap(points[-1], ahead[-1]), (points - side)[::-1], cap(points[0], -ahead[0]), points + side])


def arc(x, y, radius, start, end, width, tall=None):
    t = np.radians(np.linspace(start, end, 25))
    return stroke(np.c_[x + radius * np.cos(t), y + (tall or radius) * np.sin(t)], width)


def star(radius, inner=0.5, tips=5):
    a = np.arange(2 * tips) * np.pi / tips - np.pi / 2
    r = np.where(np.arange(2 * tips) % 2, inner * radius, radius)
    return np.c_[r * np.cos(a), r * np.sin(a)]


def heart(radius):
    return radius / 17 * np.c_[16 * np.sin(TURN) ** 3, -(13 * np.cos(TURN) - 5 * np.cos(2 * TURN)
                                                       - 2 * np.cos(3 * TURN) - np.cos(4 * TURN))]


def face(x, y, size, rng):
    mouth = (arc(x, y + 0.5 * size, size, 15, 165, 0.42 * size) if rng.integers(3)
             else oval(x, y + 1.3 * size, 0.6 * size, 0.75 * size))
    return [("ink", oval(x + s * 2.1 * size, y, 0.55 * size, 0.7 * size)) for s in (-1, 1)] + [
        ("pink", oval(x + s * 3.6 * size, y + 1.4 * size, 0.9 * size, 0.55 * size)) for s in (-1, 1)] + [("ink", mouth)]


# Every sticker is a list of (ink, polygon) inside a circle of radius 10.
def ghost(rng):
    return [("lilac", smooth([(-7, 8), (-7, -2), (-4, -8), (0, -9.5), (4, -8), (7, -2), (7, 8), (4.6, 5.8), (2.4, 8.6),
                              (0, 5.8), (-2.4, 8.6), (-4.6, 5.8)]))] + face(0, -2, 1.1, rng)


def cloud(rng):
    return [("sky", oval(*puff)) for puff in ((-4.5, 1.5, 4.6), (0, -1.5, 5.6), (5, 1.3, 4.3), (0, 3, 7, 2.9))
            ] + face(0, 0.3, 1, rng)


def moon(rng):
    return [("sun", oval(0, 0, 8.6)), ("cream", oval(-3, -4, 1.5)), ("cream", oval(4.6, 3.5, 1.9)),
            ("cream", oval(3.6, -5, 1))] + face(-0.6, 0.4, 1.1, rng)


def planet(rng):
    return [("coral", oval(0, 0, 6.6)), ("pink", oval(-2, -3.8, 3, 1)),
            ("teal", arc(0, 0, 9.2, -25, 205, 1.5, 3.2))] + face(0, -1, 0.9, rng)


def rocket(rng):
    fin = np.array([(-3.4, 4), (-6.6, 8), (-2, 7)])
    return [("red", smooth(fin)), ("red", smooth(fin * (-1, 1))), ("sun", smooth([(-1.8, 7), (0, 9.8), (1.8, 7)])),
            ("teal", smooth([(0, -9.8), (3.6, -4), (3.6, 4), (1.8, 7), (-1.8, 7), (-3.6, 4), (-3.6, -4)])),
            ("cream", oval(0, -2.6, 2.1)), ("sky", oval(0, -2.6, 1.3))]


def twinkle(rng):
    return [("sun", smooth(star(9.6, 0.58), 5))] + face(0, 0.2, 1, rng)


def cactus(rng):
    return [("leaf", stroke([(-3.2, 1), (-6.4, 0.6), (-6.6, -3)], 3)),
            ("leaf", stroke([(3.2, -0.6), (6.4, -1), (6.6, -4.6)], 3)),
            ("leaf", smooth([(-3.8, 5), (-3.8, -5), (0, -9), (3.8, -5), (3.8, 5)])),
            ("coral", np.array([(-4.6, 4), (4.6, 4), (3.6, 9), (-3.6, 9)])),
            ("pink", oval(0, -8.2, 1.6))] + face(0, -2.6, 0.85, rng)


def mushroom(rng):
    return [("cream", smooth([(-3, 0), (3, 0), (3.8, 8), (0, 9.4), (-3.8, 8)])),
            ("red", smooth([(-9, 1.6), (-7, -5.4), (0, -9), (7, -5.4), (9, 1.6), (0, 2.8)])),
            ("white", oval(-4.4, -2.8, 1.7)), ("white", oval(1.6, -5.2, 2)), ("white", oval(5.5, -1.2, 1.2))
            ] + face(0, 5, 0.75, rng)


def flower(rng):
    petals, ink = rng.integers(5, 8), ("pink", "lilac", "coral", "sky")[rng.integers(4)]
    return [(ink, oval(5.6 * np.cos(a), 5.6 * np.sin(a), 3.7)) for a in np.arange(petals) * 2 * np.pi / petals
            ] + [("sun", oval(0, 0, 4.1))] + face(0, -0.3, 0.8, rng)


def snail(rng):
    return [("mint", stroke([(-6.6, -1), (-6.4, 3), (-4, 6), (0, 6.6), (7, 6.6)], 3)), ("mint", oval(-6.6, -1.6, 2.4)),
            ("mint", stroke([(-7, -3), (-8, -5.4)], 0.8)), ("mint", stroke([(-6, -3), (-5.6, -5.6)], 0.8)),
            ("coral", oval(2, 0, 6.4)), ("sun", oval(2, 0, 4.2)), ("coral", oval(2, 0, 2.1)),
            ("ink", oval(-7.2, -1.8, 0.5, 0.65))]


def bee(rng):
    return [("sky", oval(-1.8, -5.4, 2.8, 4, -20)), ("sky", oval(2.6, -5.4, 2.8, 4, 20)), ("sun", oval(0, 1, 8.2, 5.8)),
            ("brown", oval(3.4, 1, 0.9, 4.8)), ("brown", oval(6, 1, 0.7, 3.3))] + face(-2.6, 0.4, 0.85, rng)


def sprout(rng):
    return [("leaf", smooth([(0, -9.6), (5, -3), (4.4, 4), (0, 8), (-4.4, 4), (-5, -3)])),
            ("mint", stroke([(0, 9.4), (0, -6)], 0.9)), ("mint", stroke([(0, 1), (3, -2)], 0.7)),
            ("mint", stroke([(0, 3.6), (-3, 0.6)], 0.7))]


def donut(rng):
    rim = np.arange(12) * np.pi / 6
    wave = 8 * (1 + 0.05 * (-1.0) ** np.arange(12))
    shapes = [("brown", oval(0, 0, 9.2)), ("pink", smooth(np.c_[wave * np.cos(rim), wave * np.sin(rim)])),
              ("cream", oval(0, 0, 3))]
    crumb = np.array([(-1.1, -0.4), (1.1, -0.4), (1.1, 0.4), (-1.1, 0.4)])
    for a in np.arange(9) * 2 * np.pi / 9 + rng.uniform(0, 1):
        ink = ("teal", "sun", "white", "lilac")[rng.integers(4)]
        shapes.append((ink, turned(crumb, rng.uniform(0, 180)) + (5.5 * np.cos(a), 5.5 * np.sin(a))))
    return shapes


def icecream(rng):
    return [("brown", np.array([(-4.4, 0), (4.4, 0), (0, 9.8)])), ("sun", stroke([(-2.6, 1.6), (1.4, 6)], 0.6)),
            ("sun", stroke([(2.6, 1.6), (-1.4, 6)], 0.6)), ("mint", oval(-2.8, -1.4, 3.8)),
            ("pink", oval(2.8, -1.4, 3.8)), ("lilac", oval(0, -4.6, 4.3)), ("red", oval(0, -8.5, 1.3))
            ] + face(0, -4.6, 0.75, rng)


def boba(rng):
    pearls = ((-2.8, 7), (0, 7.2), (2.8, 7), (-1.4, 5.2), (1.6, 5.1))
    return [("teal", stroke([(1.6, -6), (3, -9)], 1.5)), ("cream", np.array([(-6, -6), (6, -6), (4.4, 8.6), (-4.4, 8.6)])),
            ("brown", np.array([(-5.6, -2), (5.6, -2), (4.4, 8.6), (-4.4, 8.6)])),
            ("coral", np.array([(-6.6, -7), (6.6, -7), (6.6, -5), (-6.6, -5)]))
            ] + [("ink", oval(x, y, 0.95)) for x, y in pearls] + face(0, 0.6, 0.85, rng)


def strawberry(rng):
    seeds = ((-4, -2), (4, -2), (-3, 4), (3, 4), (0, 6.4))
    return [("red", smooth([(0, 9.6), (-6, 3), (-7, -3), (-3, -6), (3, -6), (7, -3), (6, 3)])),
            ("leaf", smooth(star(4.4, 0.4) + (0, -5.4), 4))
            ] + [("cream", oval(x, y, 0.45, 0.7)) for x, y in seeds] + face(0, 0.6, 0.85, rng)


def egg(rng):
    return [("cream", smooth([(-9, 0), (-5, -7), (2, -8), (8, -4), (9, 3), (3, 7), (-3, 6.6), (-7, 6)])),
            ("sun", oval(0, 0, 4.9))] + face(0, -0.4, 0.85, rng)


def fish(rng):
    ink = ("coral", "sky", "sun", "lilac")[rng.integers(4)]
    return [("teal", smooth([(5, 0), (9, -4), (8.4, 0), (9, 4)])), ("teal", smooth([(-2, -5), (1, -8.4), (3.4, -4.6)])),
            (ink, oval(-1, 0, 7.8, 5.4)), ("white", oval(-5, -1.2, 1.5)), ("ink", oval(-5.2, -1.2, 0.8)),
            ("cream", arc(-1.5, 0, 3.2, -60, 60, 0.7)), ("cream", arc(1.6, 0, 3, -60, 60, 0.7))]


def octopus(rng):
    return [("lilac", stroke([(x, 2), (x * 1.3, 5.6), (x * 1.15 + 0.8, 8)], 2.3)) for x in (-5, -1.8, 1.8, 5)
            ] + [("lilac", oval(0, -2.4, 7.2, 6.8))] + face(0, -1.6, 1.1, rng)


def shell(rng):
    return [("pink", smooth([(0, 8), (-8.6, -1), (-6.4, -6.4), (-2.4, -8), (2.4, -8), (6.4, -6.4), (8.6, -1)]))
            ] + [("coral", stroke([(0, 6.4), (x, -5.6)], 0.8)) for x in (-5, -1.8, 1.8, 5)]


def boat(rng):
    return [("brown", smooth([(-8.4, 3), (8.4, 3), (5.6, 8), (-5.6, 8)], 3)), ("ink", stroke([(0, 3), (0, -9)], 0.8)),
            ("coral", np.array([(1, -8.6), (7.4, 1.4), (1, 1.4)])), ("sun", np.array([(-1, -6.4), (-6, 1.4), (-1, 1.4)]))]


def jellyfish(rng):
    return [("teal", stroke([(x, 1), (x + 1, 4.6), (x - 0.6, 8.4)], 1.2)) for x in (-4, -1.3, 1.3, 4)] + [
        ("teal", smooth([(-7.4, 1.6), (-6.4, -5), (0, -8.8), (6.4, -5), (7.4, 1.6), (3.6, 0.6), (0, 2), (-3.6, 0.6)]))
    ] + face(0, -3, 1, rng)


THEMES = {
    "langit": (ghost, cloud, moon, planet, rocket, twinkle),
    "kebun": (cactus, mushroom, flower, snail, bee, sprout),
    "jajanan": (donut, icecream, boba, strawberry, egg, twinkle),
    "laut": (fish, octopus, shell, boat, jellyfish),
}
CONFETTI = (oval(0, 0, 1), smooth(star(1.35, 0.5), 4), heart(1.2), np.array([(-1, 0.8), (1, 0.8), (0, -1.0)]),
            stroke([(-0.9, 0), (0.9, 0)], 0.8), smooth([(-1.1, -0.5), (0.3, -1.1), (1.1, 0.4), (-0.3, 1)], 4))
BRIGHT = ("coral", "teal", "sun", "lilac", "leaf", "sky", "red", "ink")


def word(text, x, base, size):
    """Round letters from bows and bars; only the letters the title needs."""
    r, w, shapes = size / 2, 0.3 * size, []
    for i, letter in enumerate(text):
        ink = BRIGHT[i % 7]
        if letter in "abp":
            stem = {"a": (r, base - size, base), "b": (-r, base - 2 * size, base), "p": (-r, base - size, base + 0.9 * size)}[letter]
            shapes += [(ink, oval(x + r, base - r, r + w / 2)), ("white", oval(x + r, base - r, r - w / 2)),
                       (ink, stroke([(x + r + stem[0], stem[1]), (x + r + stem[0], stem[2])], w))]
            x += size
        elif letter == "l":
            shapes.append((ink, stroke([(x, base - 2 * size), (x, base)], w)))
        elif letter in "ij":
            tail = [(x, base)] if letter == "i" else [(x, base + 0.3 * size), (x - 0.2 * size, base + 0.7 * size), (x - 0.6 * size, base + 0.85 * size)]
            shapes += [(ink, stroke([(x, base - size), *tail], w)), (ink, oval(x, base - 1.6 * size, 0.62 * w))]
        elif letter == "s":
            high, low = np.radians(np.linspace(-15, -270, 20)), np.radians(np.linspace(-90, 165, 20)[1:])
            bows = [np.c_[x + size * (0.32 + 0.32 * np.cos(t)), base + size * (0.25 * np.sin(t) - lift)]
                    for t, lift in ((high, 0.77), (low, 0.27))]
            shapes.append((ink, stroke(np.vstack(bows), 0.85 * w)))
            x += 0.64 * size
        x += 0.62 * size if letter != " " else 0.5 * size
    return shapes


def page(theme, seed=11, bottom=266.0):
    """All shapes of one mat in drawing order, without the ruler."""
    rng = np.random.default_rng(seed)
    kinds, waiting, shapes, taken = THEMES[theme], [], [], []
    middle = np.array([WIDTH / 2, bottom / 2 + 5])

    def fits(spot, radius, gap):
        return np.hypot(*(spot - middle)) > STAGE + radius and all(
            np.hypot(*(spot - other)) > radius + room + gap for other, room in taken)

    for radius in np.linspace(11.5, 6.5, 12):
        for spot in rng.uniform((9 + radius, 10 + radius), (WIDTH - 9 - radius, bottom - radius), (260, 2)):
            if fits(spot, radius, 1.2):
                waiting = waiting or list(rng.permutation(len(kinds)))
                angle = rng.uniform(-180, 180)
                shapes += [(ink, turned(points * 0.97 * radius / 10, angle) + spot)
                           for ink, points in kinds[waiting.pop()](rng)]
                taken.append((spot, radius))
    for _ in range(9000):
        size = rng.uniform(0.8, 2.3)
        spot = rng.uniform((8 + size, 9 + size), (WIDTH - 8 - size, bottom + 2 - size))
        if fits(spot, 1.3 * size, 0.9):
            taken.append((spot, 1.3 * size))
            shapes.append((BRIGHT[rng.integers(8)],
                           turned(CONFETTI[rng.integers(6)] * size, rng.uniform(0, 360)) + spot))
    return shapes + word("alas ajaib", 122, 283, 6.6)


def paint(shapes):
    """The page as a BGR picture."""
    fine = 4 * DENSITY
    picture = np.full((round(HEIGHT * fine), round(WIDTH * fine), 3), 255, np.uint8)
    for ink, points in shapes:
        cv2.fillPoly(picture, [np.round((points * fine - 0.5) * 16).astype(np.int32)], rgb(ink)[::-1], cv2.LINE_AA, 4)
    return cv2.resize(picture, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
