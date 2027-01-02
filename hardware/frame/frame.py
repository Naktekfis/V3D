"""Printed frame of the motorised turntable. mm, Z up, bearing axis is Z, table side of the base at z = 0.

Run: hardware/tools/run.sh python frame/frame.py
"""
import math
from pathlib import Path

from build123d import (Align, Box, Circle, Cone, Cylinder, ExportDXF, Location, Polygon,
                       Pos, RegularPolygon, Rot, Solid, export_step, export_stl, extrude)

OUT = Path(__file__).parent / "out"

# 6808ZZ; the ring diameters vary by maker, LEDGE_ID and SHOULDER_D stay clear of both
BEARING_ID, BEARING_OD, BEARING_H = 40.0, 52.0, 7.0
INNER_RING_OD, OUTER_RING_ID = 43.5, 48.5
# no trial print: bore and spigot are loose on any printer and three crushable ribs take up the slack
SEAT_D, SEAT_RIB_D = 52.4, 51.8
SPIGOT_D, SPIGOT_RIB_D = 39.6, 40.1
RIB_W = 1.6
RIB_ANGLES = (60, 180, 300)
LEDGE_ID = 49.0          # touches the outer ring only
SHOULDER_D = 43.0        # touches the inner ring only
CAVITY_R = 28.0          # room for the motor wire box under the ledge

# 28BYJ-48 (nominal values of the common drawing, see T2.md)
MOTOR_D, MOTOR_H = 28.0, 19.0
SHAFT_OFFSET = 8.0
BOSS_D, BOSS_H = 9.0, 1.5
SHAFT_D, SHAFT_FLATS, SHAFT_FLAT_LEN = 5.0, 3.0, 6.0
SHAFT_TIP = 10.0         # above the motor face, boss included
SHAFT_TIP_MAX = 10.5
EAR_SPACING, EAR_R, EAR_T, EAR_HOLE = 35.0, 3.5, 1.0, 4.2
WIREBOX_W, WIREBOX_OUT = 14.6, 3.5

BORE_D, BORE_FLATS = 5.6, 3.45   # loose on purpose: the shaft only passes torque
BORE_BOSS_D = 12.0
BORE_ROUND_TOP = 5.0     # above the motor face: the shaft is still round below this

# M3 x 10 countersunk (DIN 965), M3 nut, M3 large washer (DIN 9021)
SCREW_L, HEAD_D, HEAD_H = 10.0, 5.6, 1.65
TAP_D = 2.6
CLEAR_D = 3.4
NUT_AF, NUT_H = 5.6, 2.4
WASHER_D, WASHER_T = 9.0, 0.8

FLOOR = 2.4
WALL = 2.4
MOTOR_FLOOR_GAP = 1.0    # some motors are 20 high instead of 19
MOTOR_FACE = FLOOR + MOTOR_FLOOR_GAP + MOTOR_H
TURN_GAP_UNDER = 3.2     # motor face to the lowest turning part
RETAINER_T = 3.0
BEARING_Z = MOTOR_FACE + TURN_GAP_UNDER + RETAINER_T
RING_TOP = BEARING_Z + BEARING_H
SHOULDER_H = 4.2         # keeps the flange 1.5 mm above the clamp screw heads
FLANGE_T = 7.0
FLANGE_D = 63.0
NUT_DEPTH = 4.0
PLATTER_Z = RING_TOP + SHOULDER_H + FLANGE_T

DRUM_R = CAVITY_R + WALL
CLAMP_R = 29.5
CLAMP_ANGLES = (0, 90, 180, 270)
PLATTER_SCREW_R = 26.0
PLATTER_SCREW_ANGLES = (45, 135, 225, 315)
RETAINER_SCREW_R = 13.0
RETAINER_SCREW_ANGLES = (30, 150, 270)
RETAINER_ID = 15.0

BOARD_W, BOARD_D, BOARD_T = 50.0, 40.0, 1.6
BOARD_HOLE_INSET = 4.0
BOARD_PARTS_H = 12.0
BOARD_Y0 = CLAMP_R + 4.5         # motor connector edge, clear of the clamp lug so the board drops in from above
BOARD_Y1 = BOARD_Y0 + BOARD_D    # USB edge
STANDOFF_H, STANDOFF_D = 7.0, 7.0
BOARD_Z = FLOOR + STANDOFF_H
USB_W, USB_H, USB_L = 9.0, 3.2, 7.4
USB_CUT_W, USB_CUT_H = 14.0, 8.0
BOX_GAP = 0.3
USB_STICKS_OUT = 0.46     # the receptacle passes the board edge by this much (its datasheet)
USB_SIDE_GAP = USB_STICKS_OUT + 0.3
BOX_WALL = 2.4
BOX_H = 19.0

BUTTON_HOLE = 12.2
BUTTON_Y, BUTTON_Z = 14.0, 13.0
BUTTON_BODY_D, BUTTON_DEPTH = 15.0, 25.0
BUTTON_X = -DRUM_R               # outer face of the flat pad

FOOT_R = 122.0
FOOT_ANGLES = (45, 135, 225, 315)
FOOT_PAD_D, FOOT_PAD_H = 15.0, 3.0
LEG_W, LEG_T, WEB_T, LEG_H = 10.0, 2.4, 2.4, 9.0

PLATTER_W, PLATTER_L, PLATTER_T = 210.0, 297.0, 3.0

LOW = (Align.CENTER, Align.CENTER, Align.MIN)


def cyl(d, z0, z1, x=0.0, y=0.0):
    return Pos(x, y, z0) * Cylinder(d / 2, z1 - z0, align=LOW)


def box(x0, x1, y0, y1, z0, z1):
    return Pos((x0 + x1) / 2, (y0 + y1) / 2, z0) * Box(x1 - x0, y1 - y0, z1 - z0, align=LOW)


def polar(r, deg):
    return r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg))


def countersink(x, y, face_z, up):
    """Clearance for a countersunk head sunk flush in the face at face_z; up = face looks up."""
    d = HEAD_D + 0.4
    h = d / 2
    if up:
        return Pos(x, y, face_z - h) * Cone(0.01, d / 2, h, align=LOW)
    return Pos(x, y, face_z) * Cone(d / 2, 0.01, h, align=LOW)


def screw(x, y, head_top):
    """Countersunk screw pointing down, drawn with its thread core so tapped holes do not overlap."""
    head = Pos(x, y, head_top - HEAD_H) * Cone(HEAD_D / 2 - HEAD_H, HEAD_D / 2, HEAD_H, align=LOW)
    return head + cyl(2.4, head_top - SCREW_L, head_top - HEAD_H, x, y)


def d_shape(d, flats, z0, z1):
    return cyl(d, z0, z1) & box(-d, d, -flats / 2, flats / 2, z0, z1)


def ribs(wall_d, tip_d, z0, z1, inward):
    """Rounded ribs standing (wall_d - tip_d) / 2 proud of a bore (inward) or a spigot."""
    centre = tip_d / 2 + (RIB_W / 2 if inward else -RIB_W / 2)
    part = None
    for a in RIB_ANGLES:
        rib = cyl(RIB_W, z0, z1, *polar(centre, a))
        part = rib if part is None else part + rib
    return part


def base(with_ribs=True):
    part = cyl(2 * DRUM_R, 0, RING_TOP)

    for a in FOOT_ANGLES:
        leg = box(DRUM_R - 3, FOOT_R, -LEG_W / 2, LEG_W / 2, 0, LEG_T)
        web = box(DRUM_R - 3, FOOT_R, -WEB_T / 2, WEB_T / 2, 0, LEG_H)
        part += Rot(0, 0, a) * (leg + web)
        part += cyl(FOOT_PAD_D, 0, FOOT_PAD_H, *polar(FOOT_R, a))

    # lugs for the screws whose washers hold the outer ring down
    for a in CLAMP_ANGLES:
        reach = CLAMP_R + 4.0
        bottom = RING_TOP - 13
        lug = box(SEAT_D / 2, reach, -4.5, 4.5, bottom, RING_TOP)
        slope = reach - DRUM_R + 0.5
        cut = extrude(Polygon((DRUM_R - 0.5, 0), (reach, 0), (reach, slope), align=None), 10, both=True)
        lug -= Pos(0, 0, bottom) * Rot(90, 0, 0) * cut
        part += Rot(0, 0, a) * lug

    bx = BOARD_W / 2 + BOX_GAP
    y_end = BOARD_Y1 + USB_SIDE_GAP
    part += box(-bx - BOX_WALL, bx + BOX_WALL, 18, y_end + BOX_WALL, 0, BOX_H)

    # button pad: flat outer face on the round drum
    part += box(BUTTON_X, -14, BUTTON_Y - 10, BUTTON_Y + 10, 0, BUTTON_Z + 10)

    # cavities
    ledge_z = BEARING_Z - 2.4
    chamfer = CAVITY_R - LEDGE_ID / 2
    part -= cyl(2 * CAVITY_R, FLOOR, ledge_z - chamfer)
    part -= Pos(0, 0, ledge_z - chamfer) * Cone(CAVITY_R, LEDGE_ID / 2, chamfer, align=LOW)
    part -= cyl(LEDGE_ID, ledge_z - 0.1, BEARING_Z)
    part -= cyl(SEAT_D, BEARING_Z, RING_TOP + 1)
    part -= box(-bx, bx, BOARD_Y0 - 1.0, y_end, FLOOR, BOX_H + 1)
    part -= box(-11, 11, 18, BOARD_Y0, FLOOR, BOX_H + 1)    # cable way from the drum to the board
    part -= box(BUTTON_X + WALL, -10, BUTTON_Y - 7.6, BUTTON_Y + 7.6, FLOOR, BUTTON_Z + 11)

    for y in (BOARD_Y0 + BOARD_HOLE_INSET, BOARD_Y1 - BOARD_HOLE_INSET):
        for x in (-BOARD_W / 2 + BOARD_HOLE_INSET, BOARD_W / 2 - BOARD_HOLE_INSET):
            part += cyl(STANDOFF_D, FLOOR, BOARD_Z, x, y)
            part -= cyl(TAP_D, BOARD_Z + BOARD_T - SCREW_L - 0.5, BOARD_Z + 1, x, y)

    for x in (-EAR_SPACING / 2, EAR_SPACING / 2):
        part += cyl(2 * EAR_R - 0.2, FLOOR, MOTOR_FACE - EAR_T, x, -SHAFT_OFFSET)
        part -= cyl(TAP_D, MOTOR_FACE - SCREW_L - 0.5, MOTOR_FACE, x, -SHAFT_OFFSET)
    part -= cyl(MOTOR_D + 1.0, FLOOR, MOTOR_FACE, 0, -SHAFT_OFFSET)    # room for a motor wider than nominal

    for a in CLAMP_ANGLES:
        x, y = polar(CLAMP_R, a)
        part -= cyl(TAP_D, RING_TOP - SCREW_L, RING_TOP + 1, x, y)

    usb_z = BOARD_Z + BOARD_T + USB_H / 2
    part -= box(-USB_CUT_W / 2, USB_CUT_W / 2, y_end - 1, y_end + BOX_WALL + 1,
                usb_z - USB_CUT_H / 2, usb_z + USB_CUT_H / 2)
    part -= Pos(BUTTON_X - 1, BUTTON_Y, BUTTON_Z) * Rot(0, 90, 0) * Cylinder(BUTTON_HOLE / 2, WALL + 2, align=LOW)

    # plastic savings: floor openings and two wall windows
    part -= cyl(16, -1, FLOOR + 1, 0, -SHAFT_OFFSET)
    part -= box(-15, 15, BOARD_Y0 + 10, BOARD_Y1 - 10, -1, FLOOR + 1)
    for a in (0, 270):
        part -= Rot(0, 0, a) * box(15, DRUM_R + 1, -9, 9, 7, 19)
    if with_ribs:
        part += ribs(SEAT_D, SEAT_RIB_D, BEARING_Z - 0.5, RING_TOP - 1.5, inward=True)
    return part


def hub(with_ribs=True):
    flange_z = RING_TOP + SHOULDER_H
    part = cyl(SPIGOT_D, BEARING_Z, RING_TOP)
    part += cyl(SHOULDER_D, RING_TOP, flange_z)
    part += cyl(FLANGE_D, flange_z, PLATTER_Z)
    part += cyl(BORE_BOSS_D, MOTOR_FACE + TURN_GAP_UNDER, BEARING_Z)
    part -= d_shape(BORE_D, BORE_FLATS, MOTOR_FACE, MOTOR_FACE + SHAFT_TIP_MAX + 1.5)
    part -= cyl(BORE_D, MOTOR_FACE, MOTOR_FACE + BORE_ROUND_TOP)
    # lightening groove, bridged when printed top face down
    groove = cyl(40, RING_TOP + 1.5, PLATTER_Z + 1) - cyl(18, RING_TOP, PLATTER_Z + 2)
    for turn in (0, 90):    # spokes keep the bridges short
        groove -= Rot(0, 0, turn) * box(-21, 21, -1.2, 1.2, RING_TOP, PLATTER_Z + 2)
    part -= groove
    if with_ribs:
        part += ribs(SPIGOT_D, SPIGOT_RIB_D, BEARING_Z + 1.5, RING_TOP + 0.1, inward=False)

    for a in PLATTER_SCREW_ANGLES:
        x, y = polar(PLATTER_SCREW_R, a)
        part -= cyl(CLEAR_D, flange_z, PLATTER_Z + 1, x, y)
        nut = extrude(RegularPolygon(NUT_AF / 2, 6, major_radius=False), NUT_DEPTH)
        part -= Pos(x, y, flange_z) * Rot(0, 0, a) * nut
    for a in CLAMP_ANGLES:     # lets the washers and screwdriver through
        part -= cyl(WASHER_D + 1, flange_z - 1, PLATTER_Z + 1, *polar(CLAMP_R, a))
    for a in RETAINER_SCREW_ANGLES:
        x, y = polar(RETAINER_SCREW_R, a)
        part -= cyl(TAP_D, BEARING_Z - 1, BEARING_Z - RETAINER_T + SCREW_L + 0.5, x, y)
    return part


def retainer():
    z0 = BEARING_Z - RETAINER_T
    part = cyl(SHOULDER_D, z0, BEARING_Z) - cyl(RETAINER_ID, z0 - 1, BEARING_Z + 1)
    for a in RETAINER_SCREW_ANGLES:
        x, y = polar(RETAINER_SCREW_R, a)
        part -= cyl(CLEAR_D, z0 - 1, BEARING_Z + 1, x, y)
        part -= countersink(x, y, z0, up=False)
    return part


def platter_holes():
    return [polar(PLATTER_SCREW_R, a) for a in PLATTER_SCREW_ANGLES]


def platter():
    part = box(-PLATTER_W / 2, PLATTER_W / 2, -PLATTER_L / 2, PLATTER_L / 2, PLATTER_Z, PLATTER_Z + PLATTER_T)
    for x, y in platter_holes():
        part -= cyl(CLEAR_D, PLATTER_Z - 1, PLATTER_Z + PLATTER_T + 1, x, y)
        part -= countersink(x, y, PLATTER_Z + PLATTER_T, up=True)
    return part


def bearing():
    outer = cyl(BEARING_OD, BEARING_Z, RING_TOP) - cyl(OUTER_RING_ID, 0, 100)
    inner = cyl(INNER_RING_OD, BEARING_Z, RING_TOP) - cyl(BEARING_ID, 0, 100)
    return outer + inner


def motor_body():
    y = -SHAFT_OFFSET
    part = cyl(MOTOR_D, MOTOR_FACE - MOTOR_H, MOTOR_FACE, 0, y)
    ears = box(-EAR_SPACING / 2, EAR_SPACING / 2, y - EAR_R, y + EAR_R, MOTOR_FACE - EAR_T, MOTOR_FACE)
    for x in (-EAR_SPACING / 2, EAR_SPACING / 2):
        ears += cyl(2 * EAR_R, MOTOR_FACE - EAR_T, MOTOR_FACE, x, y)
    for x in (-EAR_SPACING / 2, EAR_SPACING / 2):
        ears -= cyl(EAR_HOLE, 0, 100, x, y)
    part += ears
    part += box(-WIREBOX_W / 2, WIREBOX_W / 2, y - MOTOR_D / 2 - WIREBOX_OUT, y - 10,
                MOTOR_FACE - MOTOR_H, MOTOR_FACE - EAR_T)
    return part + cyl(BOSS_D, MOTOR_FACE, MOTOR_FACE + BOSS_H)


def motor_shaft():
    tip = MOTOR_FACE + SHAFT_TIP
    round_part = cyl(SHAFT_D, MOTOR_FACE + BOSS_H, tip - SHAFT_FLAT_LEN)
    return round_part + d_shape(SHAFT_D, SHAFT_FLATS, tip - SHAFT_FLAT_LEN, tip)


def board():
    w = BOARD_W / 2
    top = BOARD_Z + BOARD_T
    part = box(-w, w, BOARD_Y0, BOARD_Y1, BOARD_Z, top)
    parts = box(-w, w, BOARD_Y0, BOARD_Y1, top, top + BOARD_PARTS_H)
    for x in (-w + BOARD_HOLE_INSET, w - BOARD_HOLE_INSET):
        for y in (BOARD_Y0 + BOARD_HOLE_INSET, BOARD_Y1 - BOARD_HOLE_INSET):
            part -= cyl(3.2, 0, 100, x, y)
            parts -= box(x - 4, x + 4, y - 4, y + 4, 0, 100)
    part += parts
    return part + box(-USB_W / 2, USB_W / 2, BOARD_Y1 - USB_L, BOARD_Y1 + USB_STICKS_OUT, top, top + USB_H)


def button():
    return Pos(BUTTON_X + WALL, BUTTON_Y, BUTTON_Z) * Rot(0, 90, 0) * Cylinder(
        BUTTON_BODY_D / 2, BUTTON_DEPTH, align=LOW)


def fixed_screws():
    """Screws and washers that do not turn."""
    parts = []
    for x in (-EAR_SPACING / 2, EAR_SPACING / 2):
        # a countersunk head sits about 0.7 into the 4.2 ear hole
        parts.append(screw(x, -SHAFT_OFFSET, MOTOR_FACE + HEAD_H - 0.7))
    for y in (BOARD_Y0 + BOARD_HOLE_INSET, BOARD_Y1 - BOARD_HOLE_INSET):
        for x in (-BOARD_W / 2 + BOARD_HOLE_INSET, BOARD_W / 2 - BOARD_HOLE_INSET):
            parts.append(screw(x, y, BOARD_Z + BOARD_T + HEAD_H - 0.2))
    for a in CLAMP_ANGLES:
        x, y = polar(CLAMP_R, a)
        washer = cyl(WASHER_D, RING_TOP, RING_TOP + WASHER_T, x, y) - cyl(3.2, 0, 100, x, y)
        parts.append(washer + screw(x, y, RING_TOP + WASHER_T + HEAD_H - 0.1))
    return parts


def turning_screws():
    z0 = BEARING_Z - RETAINER_T
    # flipped: head at the bottom, pointing up
    return [Pos(*polar(RETAINER_SCREW_R, a), z0) * Rot(180, 0, 0) * screw(0, 0, 0)
            for a in RETAINER_SCREW_ANGLES]


def assembly():
    return {"base": base(), "hub": hub(), "retainer": retainer(), "platter": platter(),
            "bearing": bearing(), "motor": motor_body(), "shaft": motor_shaft(),
            "board": board(), "button": button()}


def printed():
    """Printed parts in print orientation, resting on z = 0."""
    parts = {"base": base(), "hub": Rot(180, 0, 0) * hub(), "retainer": Rot(180, 0, 0) * retainer()}
    return {k: Pos(0, 0, -v.bounding_box().min.Z) * v for k, v in parts.items()}


def template_pdf(path):
    """A4 page at 1:1 with the platter holes. Written by hand: no PDF library in the image."""
    mm = 72 / 25.4
    cx, cy = PLATTER_W / 2, PLATTER_L / 2

    def line(x0, y0, x1, y1):
        return f"{x0 * mm:.3f} {y0 * mm:.3f} m {x1 * mm:.3f} {y1 * mm:.3f} l S"

    def circle(x, y, r):
        k = 0.5523 * r
        pts = [(x + r, y), (x + r, y + k, x + k, y + r, x, y + r), (x - k, y + r, x - r, y + k, x - r, y),
               (x - r, y - k, x - k, y - r, x, y - r), (x + k, y - r, x + r, y - k, x + r, y)]
        out = f"{pts[0][0] * mm:.3f} {pts[0][1] * mm:.3f} m "
        for seg in pts[1:]:
            out += " ".join(f"{v * mm:.3f}" for v in seg) + " c "
        return out + "S"

    def text(x, y, s):
        return f"BT /F1 10 Tf {x * mm:.3f} {y * mm:.3f} Td ({s}) Tj ET"

    ops = ["0.4 w", line(cx - 10, cy, cx + 10, cy), line(cx, cy - 10, cx, cy + 10)]
    for hx, hy in platter_holes():
        x, y = cx + hx, cy + hy
        ops += [circle(x, y, CLEAR_D / 2), circle(x, y, HEAD_D / 2),
                line(x - 5, y, x + 5, y), line(x, y - 5, x, y + 5)]
    ops += [line(55, 40, 155, 40), line(55, 37, 55, 43), line(155, 37, 155, 43),
            text(78, 44, "This line must measure 100 mm"),
            text(30, 30, "Print at 100% (no scaling). Lay on the A4 sheet, edges together."),
            text(30, 24, f"Drill {CLEAR_D:g} mm, then countersink to {HEAD_D:g} mm on the TOP face.")]
    stream = "\n".join(ops).encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PLATTER_W * mm:.3f} {PLATTER_L * mm:.3f}] "
            "/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>".encode(),
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    pdf, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(pdf)


def export():
    OUT.mkdir(exist_ok=True)
    for name, part in printed().items():
        export_stl(part, str(OUT / f"{name}.stl"), tolerance=0.02, angular_tolerance=0.1)
        export_step(part, str(OUT / f"{name}.step"))
    dxf = ExportDXF()
    outline = Polygon((0, 0), (PLATTER_W, 0), (PLATTER_W, PLATTER_L), (0, PLATTER_L), align=None)
    for edge in outline.edges():
        dxf.add_shape(edge)
    for x, y in platter_holes():
        dxf.add_shape((Pos(PLATTER_W / 2 + x, PLATTER_L / 2 + y) * Circle(CLEAR_D / 2)).edges())
    dxf.write(str(OUT / "platter.dxf"))
    template_pdf(OUT / "platter-template.pdf")


if __name__ == "__main__":
    export()
    from render import render_all
    render_all()
