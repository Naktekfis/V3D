"""Write turntable.kicad_sch from design.py."""
import math, re, uuid
from design import NOTES, PARTS, POWER, FP

LIB = "/usr/share/kicad/symbols/"
NS = uuid.UUID("5f0c8d0e-3f0b-4e0e-9b57-6d2f0f1c7a11")


def uid(name):
    return str(uuid.uuid5(NS, name))


def parse(text):
    stack = [[]]
    for m in re.finditer(r'("(?:[^"\\]|\\.)*")|([()])|([^\s()"]+)', text):
        if m[2] == "(":
            stack.append([])
        elif m[2] == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(m[0])
    return stack[0][0]


def dump(x):
    return "(" + " ".join(dump(i) if isinstance(i, list) else i for i in x) + ")"


def child(x, key):
    return next((i for i in x if isinstance(i, list) and i[0] == key), None)


libraries = {}


def symbol(lib_id):
    """The library symbol with inherited ones flattened, as a schematic embeds it."""
    lib, name = lib_id.split(":")
    if lib not in libraries:
        libraries[lib] = {s[1].strip('"'): s for s in parse(open(f"{LIB}{lib}.kicad_sym").read())
                          if isinstance(s, list) and s[0] == "symbol"}
    s = libraries[lib][name]
    parent = child(s, "extends")
    if parent:
        base = symbol(f"{lib}:{parent[1].strip(chr(34))}")
        own = {p[1]: p for p in s if p[0] == "property"}
        old = base[1].strip('"').split(":")[1]
        s = ["symbol", s[1]] + [own.pop(i[1], i) if i[0] == "property" else i for i in base[2:]]
        s[2:2] = own.values()
        s = [["symbol", i[1].replace(old + "_", name + "_")] + i[2:] if i[0] == "symbol" else i for i in s]
    return [s[0], f'"{lib_id}"'] + s[2:]


def pins(sym):
    for unit in sym:
        if unit[0] == "symbol":
            for p in unit:
                if p[0] == "pin":
                    at = [float(v) for v in child(p, "at")[1:]]
                    yield child(p, "number")[1].strip('"'), at, "hide" in dump(p)


def prop(name, value, x, y, hide=False, just="", turn=0):
    return (f'(property "{name}" "{value}" (at {x:g} {y:g} {turn}) {"(hide yes) " if hide else ""}'
            f'(effects (font (size 1.27 1.27)){just}))')


def build():
    used, body, root = {}, [], uid("root")
    out = lambda s: body.append(s)

    def place(lib_id, ref, value, x, y, rot, fields="", bom=True, show_ref=True, show_value=True, texts=None):
        used.setdefault(lib_id, symbol(lib_id))
        u = uid(ref)
        tx, ty, just = texts or (x, y - 5, "")
        numbers = {n for n, _, _ in pins(used[lib_id])}
        yes = "yes" if bom else "no"
        turn = 90 if rot in (90, 270) else 0  # text turns with the symbol; this keeps it level
        out(f'(symbol (lib_id "{lib_id}") (at {x:g} {y:g} {rot}) (unit 1) (exclude_from_sim no) (in_bom {yes}) '
            f'(on_board yes) (dnp no) (uuid "{u}") {prop("Reference", ref, tx, ty, not show_ref, just, turn)} '
            f'{prop("Value", value, tx, ty + 2.2, not show_value, just, turn)} {fields} '
            + " ".join(f'(pin "{n}" (uuid "{uid(u + n)}"))' for n in sorted(numbers))
            + f' (instances (project "turntable" (path "/{root}" (reference "{ref}") (unit 1)))))')

    count = 0
    snap = lambda v: round(v / 1.27) * 1.27
    for ref, (lib_id, value, fp, lcsc, mpn, nets, (x, y, rot), _) in PARTS.items():
        x, y = snap(x), snap(y)
        sym = symbol(lib_id)
        ends = [p for p in pins(sym)]
        xs, ys = [p[1][0] for p in ends] or [0], [p[1][1] for p in ends] or [0]
        vertical2 = len(ends) == 2 and max(xs) == min(xs) and not rot
        if vertical2:
            texts = (x + 2, y - 1, " (justify left)")
        elif ref == "U1":
            texts = (x + 3, y - max(ys) - 1, " (justify left)")
        elif ref == "J1":
            texts = (x - 10, y - 21, " (justify left)")
        elif ref in ("U2", "U3"):
            texts = (x - 6, y - max(ys) - 6, " (justify left)")
        elif ref in ("D1", "D2"):
            texts = (x + 2, y - max(ys) - 3.5, " (justify left)")
        elif len(ends) == 1:
            texts = (x, y - 7, "")
        elif len(ends) == 2 and rot:
            texts = (x, y - 5, "")
        else:
            texts = (x, y - max([abs(v) for v in ys] + [0]) - 5.5, "")
        fields = prop("Footprint", f"turntable:{FP[fp][1]}", x, y, True)
        if lcsc:
            fields += prop("LCSC", lcsc, x, y, True) + prop("MPN", mpn, x, y, True)
        place(lib_id, ref, value, x, y, rot, fields, bom=bool(lcsc), texts=texts)
        seen = set()
        for number, (px, py, angle), _hidden in ends:
            a = math.radians(rot)
            qx, qy = px * math.cos(a) - py * math.sin(a), px * math.sin(a) + py * math.cos(a)
            sx, sy = round(x + qx, 3), round(y - qy, 3)
            if (sx, sy) in seen:
                continue
            seen.add((sx, sy))
            net = nets[number]
            if net is None:
                out(f'(no_connect (at {sx:g} {sy:g}) (uuid "{uid(ref + number + "nc")}"))')
                continue
            d = math.radians(angle + rot + 180)
            dx, dy = round(math.cos(d)), -round(math.sin(d))
            reach = 2.54
            ex, ey = round(sx + dx * reach, 3), round(sy + dy * reach, 3)
            out(f'(wire (pts (xy {sx:g} {sy:g}) (xy {ex:g} {ey:g})) (stroke (width 0) (type default)) '
                f'(uuid "{uid(ref + number + "w")}"))')
            if net in POWER:
                count += 1
                up = net != "GND"
                turn = {(0, 1): 180 if up else 0, (0, -1): 0 if up else 180,
                        (1, 0): 270 if up else 90, (-1, 0): 90 if up else 270}[(dx, dy)]
                lx, ly = ex + dx * 6, ey + dy * (4.2 if dy else 0)
                used.setdefault(f"power:{net}", symbol(f"power:{net}"))
                place(f"power:{net}", f"#PWR{count:02d}", net, ex, ey, turn, show_ref=False,
                      show_value=net != "GND", texts=(lx, ly - 2.2, ""))
            else:
                turn = {(1, 0): 0, (-1, 0): 180, (0, -1): 90, (0, 1): 270}[(dx, dy)]
                side = "right" if turn in (180, 270) else "left"
                out(f'(label "{net}" (at {ex:g} {ey:g} {turn}) (effects (font (size 1.27 1.27)) '
                    f'(justify {side} bottom)) (uuid "{uid(ref + number + "l")}"))')
    # Power arrives through passive pins, so ERC needs to be told that these nets are driven.
    for i, net in enumerate(("VBUS", "+5V", "GND")):
        x, y = snap(118 + 14 * i), snap(98)
        place("power:PWR_FLAG", f"#FLG{i + 1:02d}", "PWR_FLAG", x, y, 0, show_ref=False, texts=(x, y - 6, ""))
        out(f'(wire (pts (xy {x:g} {y:g}) (xy {x:g} {y + 2.54:g})) (stroke (width 0) (type default)) (uuid "{uid("fw" + net)}"))')
        if net in POWER:
            count += 1
            place(f"power:{net}", f"#PWR{count:02d}", net, x, y + 2.54, 0 if net == "GND" else 180, show_ref=False, show_value=net != "GND",
                  texts=(x, y + 6.5, ""))
        else:
            out(f'(label "{net}" (at {x:g} {y + 2.54:g} 270) (effects (font (size 1.27 1.27)) (justify right bottom)) (uuid "{uid("fl" + net)}"))')
    for i, (x, y, text) in enumerate(NOTES):
        size = 2 if text.isupper() or i == 0 or text.startswith(("ESP32", "5 V")) else 1.4
        out(f'(text "{text}" (exclude_from_sim no) (at {x} {y} 0) (effects (font (size {size} {size})) (justify left)) (uuid "{uid("note%d" % i)}"))')
    libs = " ".join(dump(s) for s in used.values())
    return (f'(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0") (uuid "{root}") (paper "A3") '
            f'(title_block (title "V3D turntable") (date "2027-01-02") (rev "1") (comment 1 "ESP32-C3, ULN2003A, 28BYJ-48")) '
            f'(lib_symbols {libs})\n' + "\n".join(body) + '\n(sheet_instances (path "/" (page "1"))) (embedded_fonts no))\n')


if __name__ == "__main__":
    open("turntable.kicad_sch", "w").write(build())
