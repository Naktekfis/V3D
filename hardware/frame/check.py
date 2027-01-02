"""Checks of the turntable frame. Run: hardware/tools/run.sh python frame/check.py"""
import itertools
import math
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict

import numpy as np

import frame as f
from render import triangles

failed = []


def check(name, value, limit, ok):
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {value}  (limit {limit})")
    if not ok:
        failed.append(name)


def mesh_of(path):
    data = path.read_bytes()
    if data[:5] == b"solid" and b"facet" in data[:200]:
        return np.array([float(v) for m in re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data) for v in m]
                        ).reshape(-1, 3, 3)
    rec = np.frombuffer(data[84:], dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    return rec["v"].astype(float)


def closed_and_pieces(t):
    ids = np.unique(np.round(t.reshape(-1, 3), 4), axis=0, return_inverse=True)[1].reshape(-1, 3)
    edges = Counter()
    parent = list(range(ids.max() + 1))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in ids:
        for e in ((a, b), (b, c), (c, a)):
            edges[tuple(sorted(e))] += 1
        parent[root(a)] = root(b)
        parent[root(b)] = root(c)
    open_edges = sum(1 for n in edges.values() if n != 2)
    return open_edges, len({root(i) for i in ids.ravel()})


def overhangs(t):
    """Faces steeper than 45 degrees from vertical that are not on the bed: area and largest flat patches."""
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    area = np.linalg.norm(n, axis=1) / 2
    nz = n[:, 2] / (2 * area + 1e-12)
    down = (nz < -0.72) & (t[:, :, 2].min(1) > 0.3)
    by_z = defaultdict(float)
    for z, a in zip(t[down].mean(1)[:, 2], area[down]):
        by_z[round(float(z), 1)] += a
    return area[down].sum(), sorted(by_z.items(), key=lambda kv: -kv[1])[:4]


def slice_part(path):
    with tempfile.TemporaryDirectory() as tmp:
        out = f"{tmp}/part.gcode"
        run = subprocess.run(
            ["prusa-slicer", "--export-gcode", "--layer-height", "0.2", "--perimeters", "3",
             "--fill-density", "20%", "--filament-diameter", "1.75", "--filament-density", "1.27",
             "--first-layer-height", "0.2", "-o", out, str(path)], capture_output=True, text=True)
        if run.returncode:
            return None, run.stdout + run.stderr
        with open(out) as g:
            grams = re.search(r"; (?:total )?filament used \[g\] = ([\d.]+)", g.read())
        return float(grams.group(1)), run.stdout + run.stderr


f.export()
grams, solids_volume = {}, {}
for name, part in f.printed().items():
    path = f.OUT / f"{name}.stl"
    t = mesh_of(path)
    open_edges, pieces = closed_and_pieces(t)
    check(f"1 {name} closed one solid", f"{open_edges} open edges, {pieces} mesh piece(s), "
          f"{len(part.solids())} solid(s)", "0, 1, 1", open_edges == 0 and pieces == 1 and len(part.solids()) == 1)
    size = part.bounding_box().size
    solids_volume[name] = part.volume / 1000
    check(f"1 {name} size", f"{size.X:.0f} x {size.Y:.0f} x {size.Z:.0f} mm, {part.volume / 1000:.1f} cm3",
          "200 x 200 x 200", max(size.X, size.Y, size.Z) <= 200)
    grams[name], log = slice_part(path)
    check(f"7 {name} slices", f"{grams[name]} g" if grams[name] else log.strip()[-300:], "no error",
          bool(grams[name]))
    for line in log.splitlines():
        if re.search(r"warn|error|stability|support", line, re.I):
            print("      slicer:", line.strip())
    total, patches = overhangs(t)
    print(f"      overhang faces: {total:.0f} mm2; by height (z, mm2): "
          + ", ".join(f"z={z} {a:.0f}" for z, a in patches))

for label, bore, rib, size, sign in (("seat", f.SEAT_D, f.SEAT_RIB_D, f.BEARING_OD, 1),
                                     ("spigot", f.SPIGOT_D, f.SPIGOT_RIB_D, f.BEARING_ID, -1)):
    wall = (bore - size) * sign
    grip = (size - rib) * sign
    check(f"2 {label} fit at print error -0.2 / 0 / +0.2", f"wall clearance {wall - 0.2:.2f} to {wall + 0.2:.2f}, "
          f"rib interference {grip - 0.2:.2f} to {grip + 0.2:.2f} mm on the diameter",
          "wall never touches, ribs interfere at most 0.4", wall - 0.2 >= 0.15 and grip + 0.2 <= 0.4 + 1e-9)

parts = f.assembly()
# the crush ribs are the only intended interference; check them apart
for label, ribbed in (("seat", parts["base"]), ("spigot", parts["hub"])):
    squeeze = sum(x.volume for x in ribbed.intersect(parts["bearing"]).solids())
    check(f"2 {label} rib interference", f"{squeeze:.2f} mm3 with exact printing", "0.1 to 15", 0.1 <= squeeze <= 15)
parts["base"], parts["hub"] = f.base(with_ribs=False), f.hub(with_ribs=False)
parts["fixed screws"] = f.fixed_screws()[0].fuse(*f.fixed_screws()[1:])
parts["turning screws"] = f.turning_screws()[0].fuse(*f.turning_screws()[1:])


def volume(shape):
    return 0.0 if shape is None else sum(s.volume for s in shape.solids())


worst = [(volume(a.intersect(b)), na, nb)
         for (na, a), (nb, b) in itertools.combinations(parts.items(), 2)
         if {na, nb} != {"motor", "shaft"}]
for v, na, nb in worst:
    if v > 1e-3:
        print(f"      overlap {na} / {nb}: {v:.3f} mm3")
check("3 largest overlap", f"{max(w[0] for w in worst):.4f} mm3 over {len(worst)} pairs", "0",
      max(w[0] for w in worst) <= 1e-3)

path = f.box(-f.BOARD_W / 2, f.BOARD_W / 2, f.BOARD_Y0, f.BOARD_Y1, f.BOARD_Z, 100)
blocked = volume(path.intersect(parts["base"]))
check("3 board drops in from above", f"{blocked:.3f} mm3 in the way", "0", blocked <= 1e-3)

# bought parts differ from the nominal drawing: largest motor body, longest shaft, largest USB-C plug
big_motor = f.cyl(28.8, f.MOTOR_FACE - 19.8, f.MOTOR_FACE, 0, -f.SHAFT_OFFSET)
blocked = volume(big_motor.intersect(parts["base"]))
check("3 motor body 28.8 x 19.8 fits", f"{blocked:.3f} mm3 in the way", "0", blocked <= 1e-3)
tip = f.MOTOR_FACE + f.SHAFT_TIP_MAX
long_shaft = f.cyl(f.SHAFT_D, f.MOTOR_FACE, tip - 5.7) + f.d_shape(f.SHAFT_D, f.SHAFT_FLATS, tip - 5.7, tip)
blocked = volume(long_shaft.intersect(parts["hub"]))
check("3 shaft 10.5 with 5.7 flats fits", f"{blocked:.3f} mm3 in the way", "0", blocked <= 1e-3)
usb_z, mouth = f.BOARD_Z + f.BOARD_T + f.USB_H / 2, f.BOARD_Y1 + f.USB_STICKS_OUT
plug = f.box(-12.35 / 2, 12.35 / 2, mouth, mouth + 20, usb_z - 3.25, usb_z + 3.25)
plug_gap = plug.distance_to(parts["base"])
check("3 largest USB-C plug to its opening", f"{plug_gap:.2f} mm", ">= 0.5", plug_gap >= 0.5)

turning = ["hub", "retainer", "platter", "turning screws"]
fixed = ["base", "motor", "board", "button", "fixed screws"]
gaps = sorted((parts[a].distance_to(parts[b]), a, b) for a in turning for b in fixed)
check("3 smallest turning to fixed gap", f"{gaps[0][0]:.2f} mm ({gaps[0][1]} / {gaps[0][2]})", ">= 1.5",
      gaps[0][0] >= 1.5 - 1e-6)
shaft_gap = parts["hub"].distance_to(parts["shaft"])
check("3 shaft to hub bore", f"{shaft_gap:.2f} mm", "> 0 (loose, shaft takes no load)", shaft_gap > 0.15)

bore_bottom = f.MOTOR_FACE + f.TURN_GAP_UNDER
bore_top = f.MOTOR_FACE + f.SHAFT_TIP_MAX + 1.5
engage = f.MOTOR_FACE + f.SHAFT_TIP - bore_bottom
on_flats = f.SHAFT_TIP - f.BORE_ROUND_TOP
check("4 shaft engagement", f"{engage:.1f} mm in the hub, {on_flats:.1f} mm on the flats "
      f"({on_flats - 1.5:.1f} mm if the shaft is 8.5)", ">= 5", engage >= 5 and on_flats >= 5)
axial = bore_top - (f.MOTOR_FACE + f.SHAFT_TIP_MAX)
check("4 room above the shaft tip", f"{axial:.1f} mm with a {f.SHAFT_TIP_MAX} mm shaft", "> 0", axial > 0)

# 5: tipping about the line between two neighbouring feet, 1 kg anywhere 100 mm from the axis
com = parts["base"].center()
ply = f.PLATTER_W * f.PLATTER_L * f.PLATTER_T * 600e-9
masses = [(grams["base"] / 1000, com.X, com.Y), (grams["hub"] / 1000, 0, 0), (grams["retainer"] / 1000, 0, 0),
          (ply, 0, 0), (0.033, 0, 0), (0.035, 0, -f.SHAFT_OFFSET),
          (0.020, 0, f.BOARD_Y0 + f.BOARD_D / 2)]
edge = f.FOOT_R * math.cos(math.radians(45))
margins = []
for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
    restoring = sum(m * (edge - (x * dx + y * dy)) for m, x, y in masses)
    margins.append(restoring / (1.0 * (100 - edge)) if edge < 100 else math.inf)
check("5 tipping margin", f"{min(margins):.2f} (tip line {edge:.0f} mm from axis, own mass "
      f"{sum(m for m, _, _ in masses) * 1000:.0f} g)", ">= 1.5", min(margins) >= 1.5)

# stiffness: axial play of a normal clearance thin-section ball bearing, seen at the A4 edge
wobble = 0.075 / ((f.BEARING_ID + f.BEARING_OD) / 2) * f.PLATTER_L / 2
check("5 platter edge play from the bearing", f"{wobble:.2f} mm", "<= 0.5", wobble <= 0.5)

# 6: SKF simple estimate M = 0.5 mu P d; P from the weight plus the tilting moment of the 1 kg
g = 9.81
axial_load = (1.0 + ply + grams["hub"] / 1000) * g
moment = 1.0 * g * 100  # N mm
pitch = (f.BEARING_ID + f.BEARING_OD) / 2
load = 2 * (axial_load + 4 * moment / pitch)  # axial load counted twice as equivalent radial load
friction = 0.5 * 0.0015 * load * f.BEARING_ID
inertia = 1.0 * (0.1 ** 2 + 0.1 ** 2 / 2) + ply * (f.PLATTER_W ** 2 + f.PLATTER_L ** 2) / 12e6
accel = inertia * (2 * 2 * math.pi / 60) / 2 * 1000  # mN m
total = friction + accel
check("6 drive torque", f"P = {load:.0f} N, bearing {friction:.1f} + acceleration {accel:.1f} = {total:.1f} mN.m, "
      f"margin {29 / total:.1f} against 29", "margin >= 2", 29 / total >= 2)

print(f"total plastic: {sum(grams.values()):.0f} g sliced, {sum(solids_volume.values()):.0f} cm3 model volume")
print("FAILED: " + ", ".join(failed) if failed else "ALL PASS")
sys.exit(bool(failed))
