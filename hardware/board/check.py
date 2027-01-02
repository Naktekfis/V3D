"""Check turntable.kicad_pcb against .laporan/meja-putar/PROTOCOL.md. Expected values are typed here, not imported."""
import csv, math, sys
import pcbnew

WIRES = ("blue", "pink", "yellow", "orange")
MODULE_PIN = {2: "16", 3: "15", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8", 10: "10", 18: "13", 19: "14"}
HOLES = {(4, 4), (46, 4), (4, 36), (46, 36)}
HEIGHT = {"U1": 3.2, "J1": 3.26, "J2": 9.8, "J3": 9.8, "U3": 1.75, "U2": 1.8, "SW1": 1.5, "SW2": 1.5,
          "D1": 1.45, "D2": 1.45, "F1": 1.1, "C1": 1.45, "C3": 1.45, "C8": 1.45}  # mm, mated connectors; the rest are 0603
USB_DATASHEET = 0.46
failed = []


def check(ok, text):
    print("ok  " if ok else "FAIL", text)
    if not ok:
        failed.append(text)


board = pcbnew.LoadBoard(sys.argv[1] if len(sys.argv) > 1 else "turntable.kicad_pcb")
parts = {f.GetReference(): f for f in board.GetFootprints()}
mm = pcbnew.ToMM
xy = lambda p: (mm(p.x) - 100, 140 - mm(p.y))
value = lambda ref: parts[ref].GetValue()


def net(ref, pin):
    found = {p.GetNetname() for p in parts[ref].Pads() if p.GetNumber() == pin}
    assert len(found) == 1, (ref, pin, found)
    return found.pop()


def between(a, b, kind):
    """Values of the two-pad parts of one kind (R, C, D, F, SW) that join nets a and b."""
    return sorted(value(r) for r in parts if r.rstrip("0123456789") == kind and {net(r, "1"), net(r, "2")} == {a, b})


io = {g: net("U1", p) for g, p in MODULE_PIN.items()}
GND, V5, V3 = "GND", "+5V", "+3V3"
for i, (gpio, wire) in enumerate(zip((4, 5, 6, 7), WIRES)):
    uln_in, uln_out, jst = str(1 + i), str(16 - i), str(1 + i)
    check(io[gpio] == net("U3", uln_in) and net("U3", uln_out) == net("J2", jst),
          f"GPIO{gpio} -> ULN2003A pin {uln_in} -> pin {uln_out} -> motor pin {jst} ({wire})")
    check(between(io[gpio], GND, "R") == ["10k"], f"GPIO{gpio} 10k pull-down, coils off while booting")
check(len({net("J2", str(i)) for i in range(1, 6)}) == 5 and len({*io.values()}) == len(io), "no two signals share a net")
check(net("J2", "5") == net("U3", "9") == V5, "motor pin 5 (red) and ULN2003A COM on +5V")
check({net("U3", p) for p in "5678"} == {GND}, "ULN2003A GND and unused inputs on GND")
for a, b in (("A5", "CC1"), ("B5", "CC2")):
    check(between(net("J1", a), GND, "R") == ["5.1k"], f"{b}: 5.1k to GND")
check(net("J1", "A5") != net("J1", "B5"), "CC1 and CC2 are separate")
check({net("J1", p) for p in ("A4", "A9", "B4", "B9")} == {net("F1", "1")} and net("F1", "2") == V5, "VBUS -> fuse -> +5V")
check({net("J1", p) for p in ("A1", "A12", "B1", "B12", "SH")} == {GND}, "USB ground and shell on GND")
for pins, gpio, name in ((("A7", "B7"), 18, "D-"), (("A6", "B6"), 19, "D+")):
    line = net("J1", pins[0])
    check(net("J1", pins[1]) == line and between(line, io[gpio], "R") == ["22"]
          and sum(p.GetNetname() == line for p in parts["D1"].Pads()) == 2, f"USB {name} -> ESD part -> 22R -> GPIO{gpio}")
check((net("D1", "2"), net("D1", "5"), net("D2", "2"), net("D2", "5")) == (GND, net("J1", "A4"), GND, V3), "ESD parts: GND and supply pins")
check((net("U2", "3"), net("U2", "2"), net("U2", "1")) == (V5, V3, GND), "LDO: IN +5V, OUT +3V3, GND")
check(net("U1", "1") == V3 and net("U1", "9") == net("U1", "19") == GND, "module supply")
for gpio in (2, 8, 9):
    check(between(io[gpio], V3, "R") == ["10k"], f"GPIO{gpio} 10k pull-up")
EN = net("U1", "2")
check(between(EN, V3, "R") == ["10k"] and between(EN, GND, "C") == ["1uF"], "EN 10k pull-up and 1uF")
check(between(io[9], GND, "SW") == ["BOOT"] and between(EN, GND, "SW") == ["RESET"], "BOOT on GPIO9, RESET on EN")
START = net("J3", "1")
check(net("J3", "2") == GND and between(START, io[3], "R") == ["1k"] and START in (net("D2", "1"), net("D2", "6")),
      "start button: pin 1 -> ESD part -> 1k -> GPIO3, pin 2 GND")
check(between(io[10], net("D3", "2"), "R") == ["1k"] and net("D3", "1") == GND, "GPIO10 -> 1k -> LED anode, cathode GND (active high)")
check(between(V3, GND, "C") == ["100nF", "10uF", "22uF"] and between(V5, GND, "C") == ["100nF", "10uF", "22uF", "22uF"], "supply capacitors")
pads = {"5V": V5, "3V3": V3, "GND": GND, "EN": EN, "IO9": io[9], "TX": net("U1", "12"), "RX": net("U1", "11")}
check({value(r): net(r, "1") for r in parts if r.startswith("TP")} == pads, "test pads 5V 3V3 GND EN IO9 TX RX")

box = board.GetBoardEdgesBoundingBox()
size = mm(box.GetWidth()) - 0.1, mm(box.GetHeight()) - 0.1  # the outline itself is drawn 0.1 wide
check(all(abs(a - b) < 0.01 for a, b in zip(size, (50, 40))) and abs(mm(box.GetX()) - 99.95) < 0.01, f"board {size[0]:.2f} x {size[1]:.2f} mm")
check(mm(board.GetDesignSettings().GetBoardThickness()) == 1.6 and board.GetCopperLayerCount() == 2, "1.6 mm, 2 layers")
holes = [(tuple(round(v, 2) for v in xy(p.GetPosition())), mm(p.GetDrillSize().x)) for r in parts if r.startswith("H") for p in parts[r].Pads()]
check({h for h, _ in holes} == HOLES and {d for _, d in holes} == {3.2}, f"M3 holes {sorted(h for h, _ in holes)}, 3.2 mm")
check(not any(f.IsFlipped() for f in parts.values()), "every part on the top side")


def reach(f, layer):
    return [s.GetEffectiveShape() for s in f.GraphicalItems() if s.GetLayer() == layer and s.GetClass() == "PCB_SHAPE"]


for hx, hy in sorted(HOLES):
    spot = pcbnew.VECTOR2I(pcbnew.FromMM(100 + hx), pcbnew.FromMM(140 - hy))
    near = {}
    for ref, f in parts.items():
        if ref.startswith("H"):
            continue
        outline = f.GetCourtyard(pcbnew.F_CrtYd)
        inside = outline.Contains(spot)
        near[ref] = 0 if inside else mm(math.sqrt(outline.SquaredDistance(spot)))
    ref = min(near, key=near.get)
    check(near[ref] >= 3.0, f"hole ({hx},{hy}): nearest courtyard {ref} at {near[ref]:.2f} mm (limit 3)")
x, y = xy(parts["J1"].GetPosition())
over = -(y - max(mm(s.GetEnd().y) for s in pcbnew.FootprintLoad("turntable.pretty", "USB_C_Receptacle_HRO_TYPE-C-31-M-12").GraphicalItems()
                 if s.GetLayer() == pcbnew.F_Fab and s.GetClass() == "PCB_SHAPE"))
check(abs(x - 25) < 0.01 and abs(over - USB_DATASHEET) < 0.02, f"USB-C at x={x:.2f}, overhang {over:.2f} mm as in its datasheet")
check(xy(parts["J2"].GetPosition())[1] > 32 and xy(parts["J3"].GetPosition())[1] < 8, "motor connector on the top long side, start button on the bottom one")
copper = max(mm(t.GetBoundingBox().GetRight()) - 100 for t in board.GetTracks())
check(copper <= 43.95, f"no track or via under the antenna (rightmost {copper:.2f} mm, antenna from 44)")
tall = max(HEIGHT, key=HEIGHT.get)
check(HEIGHT[tall] <= 12, f"tallest part {tall}, {HEIGHT[tall]} mm with its plug (limit 12)")
silk = {t.GetText() for t in board.GetDrawings() if t.GetClass() == "PCB_TEXT" and t.GetLayer() == pcbnew.F_SilkS}
check({"MOTOR", "1B", "5R", "START", "USB", "5V IN", "BOOT", "RST", *pads} <= silk, "silkscreen names")
bom = list(csv.DictReader(open("out/bom.csv")))
listed = {r for row in bom for r in row["Designator"].split(",")}
placed = {row["Designator"] for row in csv.DictReader(open("out/cpl.csv"))}
check(listed == placed == {r for r in parts if not r.startswith(("H", "TP"))} and all(row["LCSC Part #"].startswith("C") for row in bom),
      f"BOM and CPL list the same {len(placed)} parts, {len(bom)} part numbers")
print(f"{len(failed)} failed")
sys.exit(bool(failed))
