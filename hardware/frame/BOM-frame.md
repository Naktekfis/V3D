# Frame: parts to buy

| Qty | Part | Exact size |
|---|---|---|
| 1 | Ball bearing 6808ZZ | 40 x 52 x 7 mm, metal shields (ZZ, not rubber 2RS) |
| 1 | Stepper motor 28BYJ-48, 5 V | with 5 pin JST-XH cable; ULN2003 is on the board |
| 20 | Countersunk screw M3 x 10 | DIN 965 (cross) or DIN 7991 (hex), 90 degree head |
| 4 | Hex nut M3 | 5.5 mm across flats, 2.4 mm high (DIN 934) |
| 4 | Large washer M3 | DIN 9021, 9 mm outer, 0.8 mm thick |
| 1 | Panel push button, momentary (not latching), 12 mm thread, normally open | body at most 15 mm wide and 25 mm deep behind the panel, lugs included; buy one with wires if possible |
| 1 | Button cable | JST-XH 2.5 mm, 2 pin plug with bare wires, about 20 cm. Its two wires must be soldered (or joined with crimp sleeves) to the button; either way round works |
| 4 | Stick-on rubber foot | about 12 mm across, 3 mm or more high |
| 1 | Platter sheet, plywood or acrylic | 210 x 297 x 3 mm |
| 1 | base, hub, retainer | 3D print, PETG or PLA, 0.2 mm layers, 3 walls, 20 % infill, no supports |
| 1 | USB charger 5 V, at least 1 A, and a USB-C cable | the cable must carry data: the firmware is loaded through it once |
| 1 | Printed A4 mat and double-sided tape | the mat must turn with the platter |
| - | Saw or cutting service, 3.4 mm drill, countersink | for the platter, holes from `out/platter-template.pdf` |

Screws used: 17 (2 motor, 4 board, 4 bearing with washers, 3 retainer, 4 platter with nuts); the list has 3 spares.

Measure the motor before ordering the print. It fits with a body up to 28.8 mm wide and 19.8 mm high, a shaft 9.5 to 10.5 mm long from the motor face, and at least 5.7 mm of flats.

Assembly order
1. Load the firmware, plug in the motor and check that it turns before anything is screwed down.
2. Press the 4 nuts into the hexagon pockets under the hub flange.
3. Push the bearing onto the hub spigot, fix it with the retainer and 3 screws.
4. Fit the button (reach in through the bearing seat, nut outside), then screw in the motor. Pull the motor plug through the passage into the board box, plug in both cables, then screw in the board. Keep the spare cable in the board box, taped down below the motor face. Stick the feet on.
5. Line up the shaft flats with the hub bore and lower hub and bearing into the seat. To turn the shaft use the button, never force the hub by hand: that loads the motor's gears.
6. All four notches in the flange show their screw holes at once: drop a washer through each and screw it down.
7. Press the button once before fitting the platter: no cable may move.
8. Screw the platter on (screws flush), then tape the printed mat on top.

Use: on a level table, heavy objects near the centre. 1 kg placed 100 mm off centre can make the motor slip on a table that leans 1 degree.
