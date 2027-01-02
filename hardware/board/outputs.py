"""Write the JLCPCB files: BOM, placement (CPL), and the pad comparison with JLCPCB's own library parts."""
import csv, json, math, sys
import pcbnew
from design import PARTS

LIBRARY = json.load(open("jlc_orientation.json"))
SAME_BODY = {"r": "C25804", "c": "C14663"}  # two-pad parts whose own library entry was not fetched
LAND = {  # our pad name: pad name in JLCPCB's library, where they differ
    "C2286": {"1": "2", "2": "1"},
    "C15578": {"1": "1", "3": "3"},
    "C318884": {"1": ("1", "2"), "2": ("3", "4")},
    "C165948": {"A1": "A1B12", "A4": "A4B9", "A9": "B4A9", "A12": "B1A12"},
}


def fit(ref, footprint):
    """Rotation and offset that lay JLCPCB's part on our pads, and the largest pad error left."""
    lcsc, kind = PARTS[ref][3], PARTS[ref][2]
    theirs = LIBRARY.get(lcsc) or LIBRARY[SAME_BODY[kind]]
    names, ours = LAND.get(lcsc, {}), {}
    f = pcbnew.FootprintLoad("turntable.pretty", footprint)
    for p in f.Pads():
        ours.setdefault(p.GetNumber(), []).append((pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y)))
    pairs = []
    for number, places in ours.items():
        if lcsc == "C15578" and number not in names or number == "SH" or number == "19":
            continue
        other = names.get(number, number)
        spots = [xy for o in ((other,) if isinstance(other, str) else other) for xy in theirs["pads"].get(o, [])]
        if len(spots) == len(places):
            pairs.append((places, spots))
    best = None
    for angle in (0, 90, 180, 270):
        c, s = round(math.cos(math.radians(angle))), round(math.sin(math.radians(angle)))
        turned = [(k, [(x * c + y * s, -x * s + y * c) for x, y in e]) for k, e in pairs]
        count = sum(len(k) for k, _ in turned)
        tx = (sum(x for k, _ in turned for x, _ in k) - sum(x for _, e in turned for x, _ in e)) / count
        ty = (sum(y for k, _ in turned for _, y in k) - sum(y for _, e in turned for _, y in e)) / count
        error = max(min(math.dist(a, (x + tx, y + ty)) for x, y in e) for k, e in turned for a in k)
        if best is None or error < best[2] - 1e-6:
            best = (angle, (tx, ty), error, count)
    return best


def main():
    board = pcbnew.LoadBoard("turntable.kicad_pcb")
    groups, rows = {}, []
    for f in sorted(board.GetFootprints(), key=lambda f: f.GetReference()):
        ref, lcsc = f.GetReference(), PARTS[f.GetReference()][3]
        if not lcsc:
            continue
        name = str(f.GetFPID().GetLibItemName())
        groups.setdefault(lcsc, [f.GetValue(), [], name])[1].append(ref)
        angle, (tx, ty), error, count = fit(ref, name)
        turn = f.GetOrientationDegrees()
        c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        x = pcbnew.ToMM(f.GetPosition().x) - 100 + tx * c + ty * s
        y = 140 - pcbnew.ToMM(f.GetPosition().y) - (-tx * s + ty * c)
        rows.append((ref, f"{x:.3f}mm", f"{y:.3f}mm", "Top", f"{(turn + angle) % 360:.0f}"))
        print(f"{ref:4} {lcsc:9} board {turn:4.0f}  library {angle:+4d}  offset {tx:+.2f},{ty:+.2f}  worst pad {error:.2f} mm over {count} pads")
        if error > 0.45:
            sys.exit(f"{ref}: pads do not line up with JLCPCB's part")
    with open("out/cpl.csv", "w", newline="") as out:
        csv.writer(out).writerows([("Designator", "Mid X", "Mid Y", "Layer", "Rotation")] + rows)
    with open("out/bom.csv", "w", newline="") as out:
        csv.writer(out).writerows([("Comment", "Designator", "Footprint", "LCSC Part #")] +
                                  [(v, ",".join(r), n, k) for k, (v, r, n) in groups.items()])


if __name__ == "__main__":
    main()
