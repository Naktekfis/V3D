#!/bin/bash
# Regenerate everything and run the checks: hardware/tools/run.sh bash board/build.sh [--keep]
# --keep uses the schematic and board as they are, so changes made by hand in KiCad survive.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p out
if [ "${1:-}" != --keep ]; then
    /usr/bin/python3 schematic.py
    /usr/bin/python3 board.py
fi
reports=$(mktemp -d)
kicad-cli sch erc --severity-all --exit-code-violations -o "$reports/erc.rpt" turntable.kicad_sch || { cat "$reports/erc.rpt"; exit 1; }
kicad-cli pcb drc --severity-all --schematic-parity --exit-code-violations -o "$reports/drc.rpt" turntable.kicad_pcb || { cat "$reports/drc.rpt"; exit 1; }
/usr/bin/python3 outputs.py
/usr/bin/python3 check.py
gerber="$reports/gerber"
mkdir "$gerber"
kicad-cli pcb export gerbers --no-x2 --subtract-soldermask -l F.Cu,B.Cu,F.Mask,B.Mask,F.Paste,F.Silkscreen,B.Silkscreen,Edge.Cuts -o "$gerber/" turntable.kicad_pcb >/dev/null
kicad-cli pcb export drill --excellon-separate-th --excellon-units mm -o "$gerber/" turntable.kicad_pcb >/dev/null
rm -f out/gerber.zip
python3 -m zipfile -c out/gerber.zip "$gerber"/*
kicad-cli sch export pdf -o out/schematic.pdf turntable.kicad_sch >/dev/null
kicad-cli pcb export step --force --no-dnp -o out/board.step turntable.kicad_pcb >/dev/null
for side in top bottom; do
    kicad-cli pcb render --side $side -w 1600 --height 1300 -o out/$side.png turntable.kicad_pcb >/dev/null
done
ls -l out
