"""Build turntable.kicad_pcb: footprints, routing and pours, with the nets KiCad exports from the schematic."""
import json, math, os, re, shutil, subprocess, sys
import pcbnew
from design import BOARD, FP, PARTS, TEXTS, WIDTH
from router import Router
from schematic import child, parse, uid

MM, LIB = pcbnew.FromMM, "/usr/share/kicad/footprints/"
COPPER_X = 43.9     # antenna side: no copper beyond the module pads
SCREW_R = 3.2       # no copper under the screw heads

SILK_TRIM = {  # outlines that would run over the board edge
    "USB_C_Receptacle_HRO_TYPE-C-31-M-12": (("(start -4.7 3.9)", "(start -4.7 3)"), ("(end 4.7 3.9)", "(end 4.7 3)"),
                                            ("(end -4.7 3.9)", "(end -4.7 3)")),
    "ESP32-C3-WROOM-02": (("9.11 -13.21)", "9.11 -12.9)"),),
}


def at(x, y):
    return pcbnew.VECTOR2I(MM(100 + x), MM(140 - y))


def library():
    """Project copies of the footprints, so the board does not change when KiCad's library does."""
    os.makedirs("turntable.pretty", exist_ok=True)
    for lib, name in FP.values():
        text = open(f"{LIB}{lib}.pretty/{name}.kicad_mod").read()
        text = re.sub(r'\$\{KICAD\d+_3DMODEL_DIR\}/[^/]+/', "${KIPRJMOD}/3d/", text)
        if name == "ESP32-C3-WROOM-02":
            # The library keep-out spans 28 mm and would forbid the M3 holes; board.py draws its own.
            text = re.sub(r"\n\t\(zone\n.*?\n\t\)(?=\n)", "", text, flags=re.S)
            text = text.replace("(drill 0.2)", "(drill 0.3)")
            for a, b in (("14.25 -18.35", "9.75 -13.35"), ("14.25 -6.85", "9.75 -6.85")):
                text = text.replace(a, b)
        for a, b in SILK_TRIM.get(name, ()):
            assert a in text, a
            text = text.replace(a, b)
        open(f"turntable.pretty/{name}.kicad_mod", "w").write(text)
    open("fp-lib-table", "w").write(
        '(fp_lib_table (version 7)\n  (lib (name "turntable")(type "KiCad")(uri "${KIPRJMOD}/turntable.pretty")(options "")(descr ""))\n)\n')


def netlist():
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "-o", "/tmp/n.net", "turntable.kicad_sch"],
                   check=True, stdout=subprocess.DEVNULL)
    text = lambda x, k: child(x, k)[1].strip('"')
    return {(text(node, "ref"), text(node, "pin")): text(net, "name")
            for net in child(parse(open("/tmp/n.net").read()), "nets")[1:]
            for node in net if node[0] == "node"}


def zone(board, points, layers, net=None, priority=0):
    z = pcbnew.ZONE(board)
    layer_set = pcbnew.LSET()
    for layer in layers:
        layer_set.AddLayer(layer)
    z.SetLayerSet(layer_set)
    z.AddPolygon(pcbnew.VECTOR_VECTOR2I([at(x, y) for x, y in points]))
    if net is None:
        z.SetIsRuleArea(True)
        z.SetDoNotAllowTracks(True), z.SetDoNotAllowVias(True), z.SetDoNotAllowZoneFills(True)
        z.SetDoNotAllowPads(False), z.SetDoNotAllowFootprints(False)
    else:
        z.SetNet(net)
        z.SetLocalClearance(MM(0.2)), z.SetMinThickness(MM(0.2))
        z.SetThermalReliefGap(MM(0.25)), z.SetThermalReliefSpokeWidth(MM(0.35))
        z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
        z.SetAssignedPriority(priority)
    board.Add(z)


def build():
    library()
    nets = netlist()
    board = pcbnew.BOARD()
    board.GetDesignSettings().SetBoardThickness(MM(1.6))
    codes = {}
    for name in sorted(set(nets.values())):
        item = pcbnew.NETINFO_ITEM(board, name)
        board.Add(item)
        codes[name] = item
    w, h = BOARD
    for a, b in (((0, 0), (w, 0)), ((w, 0), (w, h)), ((w, h), (0, h)), ((0, h), (0, 0))):
        line = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
        line.SetStart(at(*a)), line.SetEnd(at(*b)), line.SetLayer(pcbnew.Edge_Cuts), line.SetWidth(MM(0.1))
        board.Add(line)

    router = Router(w, h, COPPER_X)
    pads = {}
    for ref, (_, value, fp, lcsc, mpn, _, _, (x, y, rot)) in PARTS.items():
        f = pcbnew.FootprintLoad("turntable.pretty", FP[fp][1])
        f.SetFPID(pcbnew.LIB_ID("turntable", FP[fp][1]))
        f.SetReference(ref), f.SetValue(value)
        f.SetPath(pcbnew.KIID_PATH("/" + uid(ref)))
        for k, v in (("LCSC", lcsc), ("MPN", mpn)):
            if v:
                f.SetField(k, v)
                f.GetField(k).SetVisible(False), f.GetField(k).SetLayer(pcbnew.F_Fab)
        f.SetExcludedFromBOM(not lcsc)
        f.SetExcludedFromPosFiles(not lcsc)
        f.Reference().SetLayer(pcbnew.F_Fab), f.Value().SetVisible(False)
        f.SetPosition(at(x, y)), f.SetOrientationDegrees(rot)
        board.Add(f)
        for p in f.Pads():
            name = nets.get((ref, p.GetNumber()))
            if name:
                p.SetNet(codes[name])
            net = p.GetNetCode() or -1
            px, py = pcbnew.ToMM(p.GetPosition().x) - 100, 140 - pcbnew.ToMM(p.GetPosition().y)
            box = p.GetBoundingBox()
            hx, hy = pcbnew.ToMM(box.GetWidth()) / 2, pcbnew.ToMM(box.GetHeight()) / 2
            through = p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH)
            layers = (0, 1) if through else (0,)
            if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                router.block(px, py, hx, hx, layers, -1, clear=0.26, round_=True)
                continue
            router.block(px, py, hx, hy, layers, net)
            router.block(px, py, hx, hy, (0, 1), -1, radii=(0.3,), clear=0.1)  # no vias in pads
            if name and not name.startswith("unconnected"):
                pads.setdefault(name, {})[round(px, 2), round(py, 2)] = (ref, p.GetNumber(), px, py, layers)
        if fp == "hole":
            router.block(x, y, SCREW_R, SCREW_R, (0, 1), -1, clear=0, round_=True)

    jobs = {}
    for name, found in pads.items():
        code, half = codes[name].GetNetCode(), WIDTH.get(name.lstrip("/"), 0.2) / 2
        if name == "GND":
            for ref, number, px, py, layers in found.values():
                if layers == (0,) and number != "19" and not ref.startswith("TP"):
                    jobs[f"GND {ref}.{number}"] = dict(net=code, half=0.2 if ref != "J1" else 0.15, drop=True, pads=[(px, py, layers)])
        else:
            jobs[name] = dict(net=code, half=half, drop=False, pads=[(px, py, l) for _, _, px, py, l in found.values()])
    span = lambda j: sum(math.dist(j["pads"][0][:2], p[:2]) for p in j["pads"])
    jobs = dict(sorted(jobs.items(), key=lambda kv: (not kv[1]["drop"], span(kv[1]))))
    print("routed in", router.run(jobs), "rounds")

    def via(x, y, code):
        v = pcbnew.PCB_VIA(board)
        v.SetPosition(at(x, y)), v.SetWidth(MM(0.6)), v.SetDrill(MM(0.3)), v.SetNetCode(code)
        board.Add(v)

    for route, layer, a, b in router.segments():
        t = pcbnew.PCB_TRACK(board)
        t.SetStart(at(*a)), t.SetEnd(at(*b)), t.SetWidth(MM(2 * route["half"])), t.SetNetCode(route["net"])
        t.SetLayer(pcbnew.B_Cu if layer else pcbnew.F_Cu)
        board.Add(t)
    for route in router.routes.values():
        for v in route["vias"]:
            via(*router.xy(v), route["net"])
    ground = codes["GND"].GetNetCode()
    for gx in range(1, 44, 3):
        for gy in range(1, 40, 3):
            if router.free_via(gx, gy, ground):
                via(gx, gy, ground)

    both = (pcbnew.F_Cu, pcbnew.B_Cu)
    zone(board, [(0.3, 0.3), (COPPER_X, 0.3), (COPPER_X, h - 0.3), (0.3, h - 0.3)], both, codes["GND"])
    zone(board, [(7.5, 1.2), (10.6, 1.2), (10.6, 8.8), (12.4, 8.8), (12.4, 11.4), (7.5, 11.4)], both[:1], codes["+3V3"], 1)
    zone(board, [(COPPER_X, 0), (w, 0), (w, h), (COPPER_X, h)], both)
    for ref in ("H1", "H2", "H3", "H4"):
        x, y, _ = PARTS[ref][7]
        zone(board, [(x + SCREW_R * math.cos(a * math.pi / 12), y + SCREW_R * math.sin(a * math.pi / 12)) for a in range(24)], both)

    for layer, text, x, y, size, just in TEXTS:
        t = pcbnew.PCB_TEXT(board)
        t.SetText(text), t.SetPosition(at(x, y)), t.SetLayer(pcbnew.F_SilkS if layer == "F" else pcbnew.B_SilkS)
        t.SetTextSize(pcbnew.VECTOR2I(MM(size), MM(size))), t.SetTextThickness(MM(0.15 if size < 1.2 else 0.2))
        t.SetMirrored(layer == "B")
        if just == "l":
            t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
        if just == "v":
            t.SetTextAngleDegrees(90)
        board.Add(t)
    title = board.GetTitleBlock()
    title.SetTitle("V3D turntable"), title.SetRevision("1"), title.SetDate("2027-01-02")
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.Save("turntable.kicad_pcb")


def project():
    """Limits from https://jlcpcb.com/capabilities/pcb-capabilities for 2 layers, 1 oz."""
    rules = dict(min_clearance=0.127, min_track_width=0.15, min_via_diameter=0.5, min_through_hole_diameter=0.3,
                 min_via_annular_width=0.13, min_hole_to_hole=0.25, min_hole_clearance=0.25,
                 min_copper_edge_clearance=0.3, min_text_height=1.0, min_text_thickness=0.15,
                 min_silk_clearance=0.0, solder_mask_to_copper_clearance=0.0)
    json.dump({"meta": {"filename": "turntable.kicad_pro", "version": 3},
               "board": {"design_settings": {"rules": rules}},
               "net_settings": {"meta": {"version": 4}, "classes": [
                   dict(name="Default", clearance=0.15, track_width=0.2, via_diameter=0.6, via_drill=0.3,
                        diff_pair_gap=0.25, diff_pair_width=0.2, microvia_diameter=0.3, microvia_drill=0.1,
                        priority=2147483647, pcb_color="rgba(0, 0, 0, 0.000)", schematic_color="rgba(0, 0, 0, 0.000)",
                        bus_width=12, wire_width=6, line_style=0)]},
               "schematic": {"legacy_lib_dir": "", "legacy_lib_list": []}, "sheets": [], "text_variables": {}},
              open("turntable.kicad_pro", "w"), indent=2)


if __name__ == "__main__":
    build()
    project()
