# CFU counter hardware, rev C: technical reference

Consolidated from the hardware design package (`CFU_counter_revC.zip`, released 26 November 2026; rev C.1 material check 11 December 2026). Rev D (workshop version) was designed but will not be built; rev C is the current hardware. Part IDs: **O-xx** ordered parts, **P-xx** 3D printed, **L-xx** laser cut.

This file is the hardware reference for the software in this repository. Section 10 lists the facts the software depends on.

---

## 1. What it is

A light-tight imaging station for 90 mm Petri dishes. A 12 MP monochrome camera looks down on the plate; three light modes make colonies visible on any medium; a drawer and sensor give a fast, repeatable workflow. Images go over USB to a PC, where this software counts colonies. Built from bought parts, 3D printed parts and a laser-cut kit, without soldering.

## 2. Specifications

| Property | Value |
|---|---|
| Plates | 90 mm round Petri dishes, lid on or off (pocket Ø95.5 mm fits dish + lid) |
| Field of view | ~133 × 100 mm at the agar surface |
| Sensor / resolution | Sony IMX226 1/1.7", 4024 × 3036 px, mono, 1.85 µm pixels (Daheng MER2-1220, USB3) |
| Sampling | ~33 µm per pixel (a 0.2 mm colony ≈ 6 px across) |
| Lens | 16 mm, 12 MP, F2 to F16, used at ~F8 |
| Working distance | lens front ~270 mm above the agar |
| Depth of field (F8) | ~5 to 10 mm: covers pour plates through the agar |
| Light modes | Backlight (transmitted), darkfield (low-angle ring, black background), top light (diffuse RGBW, cross-polarised) |
| Top-light colours | Red, green, blue, warm white, or combinations |
| Mode switching | Servo (MG90S) flips the backlight panel 180°; firmware switches LED channels; ~0.7 s per flip |
| Drawer | Hettich KA 1730/300 ball-bearing runners, 256 mm travel (dish 56 mm clear of the front), Hall sensor (KY-003) reports open/closed |
| Scale reference | 3 fiducial dots + 30 mm scale bar + 0° mark in every image |
| Interface | USB 3 (camera), USB 2 serial (controller, Raspberry Pi Pico 2), optional USB barcode scanner |
| Power | 24 V / 60 W adapter; LEDs < 15 W per mode |
| Size / weight | 300 × 300 × 633 mm (306 mm wide with panels, drawer front + handle +44 mm), ~6 kg estimated |
| Cleaning | PETG and acrylic surfaces, wipe with 70 % ethanol |
| Target use | BSL-1 open bench |

## 3. Functional possibilities

- **Counts** on spread, pour, spiral and drop/spot plates, from ~10 to ~1000 colonies per plate.
- **Clear agar**: backlight shows colonies dark on bright, sharp edges for segmentation.
- **Pinpoint colonies and crowded plates**: darkfield shows colonies bright on black, separating touching colonies.
- **Opaque and chromogenic agar**: diffuse top light; choose R, G, B or W to maximise colony contrast on the mono sensor; cross-polarisation removes glare from lids and wet agar.
- **Lid on or off**: the pocket takes both; cross-polarisation handles lid reflections.
- **Spiral plates**: 0° mark for sector alignment.
- **Traceability**: plate ID from barcode/QR scanner or typed; metadata saved with each image.
- **Automation**: drawer-closed event triggers a capture sequence in the selected modes.
- **Calibration**: P-11 holder with printed checkerboard/dot target at agar height for focus, levelling, scale and distortion.
- **Upgradable**: 0.5 mm extra margin in all pockets; light modes and pins documented; spare MOSFET channels can be repurposed.

## 4. Build modules

| Module | Contents (IDs) | Function |
|---|---|---|
| M1 Frame | O-39 posts F1 to F4, O-40 rails R1 to R16, O-41, O-42 | Rigid 2020 aluminium frame; rail heights set the optical stack |
| M2 Drawer | P-01, P-02, L-09, L-14 (2×), L-15, P-16, O-34, O-31, O-32, O-59 | Plate positioning, sensor trigger |
| M3 Flip backlight | P-04, P-17, P-05, P-06, L-08, L-10, L-11, O-07, O-19, O-35, O-36, O-37 | Backlight face-up; black face-up for darkfield/top light |
| M4 Lighting | P-03 + O-07 (darkfield); P-07, P-08, O-09, L-07, L-12 (top) | Low-angle and diffuse illumination |
| M5 Camera | O-01, O-02, P-09, P-10, P-12, P-13, L-13, O-38 | Imaging, levelling, analyser polariser |
| M6 Electronics | O-16 to O-30, O-44 | Switching, power, protocol |
| M7 Enclosure | L-01 to L-06 (screwed to the profile), O-43, O-45, O-46, O-47, P-11 | Light-tight housing, calibration |

### Optical stack (height above the bench)

| Height (mm) | Element |
|---|---|
| 564 to 607 | Camera O-01: Ø28 nose 564 to 578, 29 mm body 578 to 607 (C-mount flange at 564) |
| 494 to 515 | Lens front (500) with P-12 cap and L-13 polariser |
| 315 to 335 | Top light P-08 (315 to 320) + P-07 (320 to 335) with O-09, L-07, L-12; flush with R15/R16 |
| ~230 | Focus plane (agar surface) |
| 220 | Stage disc L-09, plate seat |
| 192 to 205 | Darkfield ring P-03 with O-07 on 8 facets |
| 110 | Flip axis of P-04 (end stops at 0° and 180°) |

## 5. Electronics and wiring

Controller: Raspberry Pi Pico 2 with pre-soldered headers (O-16) on a screw-terminal breakout (O-17), in a Hammond 1591ESFLBK box on the back panel. Six MOSFET boards switch the 24 V LED channels (DC, no PWM dimming by design: brightness is set by camera exposure, avoiding rolling-shutter banding). Mean Well DDR-15G-5 supplies 5 V for the servo and Hall sensor.

| From | To |
|---|---|
| DC jack + | Fuse → Wago "+24 V" |
| DC jack − | Wago "GND" |
| Wago +24 V | VIN+ of all MOSFET boards, DDR Vin+, RGBW strip + (common anode) |
| Wago GND | VIN− of all MOSFET boards, DDR Vin−, Pico GND |
| MOSFET 1 OUT | Backlight strips (edge-lit light guide) |
| MOSFET 2 OUT | Darkfield strip (8 facets) |
| MOSFET 3 to 6 OUT− | RGBW strip R, G, B, W |
| MOSFET 1 to 6 TRIG | Pico GP0 to GP5 |
| DDR Vout+ / − | Servo red / brown, Hall sensor + / − |
| Servo signal (orange) | Pico GP6 |
| Hall sensor S | Pico GP7 |

Pin map:

| Pico pin | Function |
|---|---|
| GP0 | Backlight |
| GP1 | Darkfield |
| GP2 | Top light red |
| GP3 | Top light green |
| GP4 | Top light blue |
| GP5 | Top light warm white |
| GP6 | Flip servo PWM (MG90S, no position feedback) |
| GP7 | Hall sensor (drawer closed) |

Firmware 1.0: MicroPython on the Pico 2 (install MicroPython UF2 via BOOTSEL, then save `main.py` with Thonny). Source, install guide and command reference are in `firmware/` of this repository (`main.py`, `README.md`, `command_reference.md`). Wiring diagram: `docs/wiring_diagram.pdf`. Protocol: line-based text over USB CDC, mode-based (`MODE OFF|BL|DF|TOP <RGBW>`, `FLIP 0|180`, `FLIPTEST [n]`, `STATUS`, `SERVO`, `SET SERVO0|SERVO180`), events `EVT DRAWER OPEN/CLOSED`. The firmware enforces one light mode at a time and never moves the panel with lights on. Servo end positions are stored in `config.json` on the Pico (defaults 600 / 2400 µs, flip 700 ms).

Other parts in the box: Mean Well GST60A24 24 V adapter (O-22), DC jack (O-24), 2 A slow-blow fuse (O-25), Wago rails (O-27), three dual-channel MOSFET boards (O-18) switching on OUT−, 5 V supply DDR-15G-5 (O-26), Pico USB cable (O-21). Hall sensor is active low with pull-up on GP7.

Acceptance test (build guide Module 6): from the software's service page each light mode switches on (backlight, darkfield, R, G, B, W); `FLIPTEST` flips the panel 5 times and it lands on the stops each time; opening and closing the drawer shows `DRAWER OPEN/CLOSED`.

## 6. Design considerations

**Resolution and field.** Field = sensor size / magnification. With a 7.4 × 5.6 mm sensor and a ~100 mm short-side field, magnification m ≈ 0.056. Thin-lens object distance u = f(1 + 1/m) ≈ 16 × 18.9 ≈ 300 mm from the principal plane; this sets the camera flange height (564 mm) for a focus plane at ~230 mm. Pixel footprint = 1.85 µm / m ≈ 33 µm. For a 20 MP 1" sensor, use a 25 mm lens and raise the camera ~10 mm (`cam_z0`, `H_top` in the CAD).

**Lens choice.** The lens must resolve the 1.85 µm pixels: choose a lens rated ≥ 10 to 12 MP. A 1.5 to 5 MP lens visibly blurs. Lens length does not change the focus plane, only the clearance under the camera.

**Depth of field.** DOF ≈ 2·N·c·(1+m)/m², with N = 8 and c ≈ 2 pixels (3.7 µm) gives ~6 to 10 mm: enough for pour plates.

**Backlight size.** Rays from the lens through the 90 mm plate diverge downward; at the panel face (~100 mm below the plate) the footprint radius is ~60 mm. The panel must emit uniformly over ≥ 120 × 120 mm: hence the 140 mm light guide and 150 mm diffuser.

**Why the panel flips.** Darkfield needs a black background directly under the plate. An unlit backlight is still a white diffuser, so the cradle flips its black (flocked) back side up. The sweep radius of the cradle sets the flip axis height (110 mm) so it clears the darkfield ring.

**Darkfield geometry.** LEDs face up-inward at ~48° from the horizontal from just below the stage. Direct light passes the plate at shallow angles and misses the lens (which accepts rays within ~12° of vertical); only light scattered by colonies reaches the camera. Flat facets let a flexible strip stay flat without soldering.

**Top light and glare.** A diffuse annulus (L-07, 3 mm opal acrylic, ~25 to 32 % transmission) 85 to 110 mm above the plate at ~45° illuminates without hot spots; a linear polariser on the light (L-12) crossed with one on the lens (L-13) removes specular reflections from lids and wet agar.

**Flicker.** LEDs are switched fully on (DC) and brightness is set by exposure time: no PWM bands in rolling-shutter images.

**Mono vs colour.** Counting only: mono gives full resolution and sensitivity; RGBW top light restores colour contrast where needed.

**Repeatability.** No moving optics; fixed focus with locking screws; plate positioned by a pocket; fiducials and scale bar in every image allow automatic checks.

**Light-tightness.** Black acrylic panels, black PETG, flock paper; drawer front L-15 overlaps the opening by 6 to 7 mm all round.

**Buildability.** No soldering (screw terminals, Wago levers, clip connectors), no heat-set inserts (M3 nut pockets), no cutting or tapping (pre-cut profiles, drop-in T-nuts, adhesive feet, labelled laser kit), only M5 and M3 screws, mechanical end stops on the flip, module-by-module tests.

**Materials.** All printed parts FDM PETG black, exported in print orientation; only P-01 (stage-disc recess) and P-03 need support. P-01 fits a 256 × 256 mm bed. Panels and runner strips are laser-cut acrylic (3 and 4 mm).

**Panels on the profile.** Every panel screws onto the 2020 profile: Ø5.5 holes on the profile centre lines (10 mm from the panel edges), M5 × 10 button heads into drop-in T-nuts, 86 in total. Front opening 260 × 43 mm with R5 corners.

**Drawer travel.** KA 1730/300 gives 256 mm: dish edge 56 mm clear of the front panel, dish can be lifted straight out. Runner holes follow Hettich: cabinet member 37/69/133/165 mm behind the front edge, drawer member M4 at C = 153 mm from the drawer back.

**Backlight retention.** The stack (reflector, 8 mm light guide, diffuser ≈ 250 g) is clamped by the P-17 bezel; bezel window 136 × 136 mm. Cradle sweep radius 80.6 mm, 1.4 mm under P-03.

**Camera fixing.** The camera hangs from its own M3 threads (bottom face, holes 2.8 and 23.7 mm from the back, 20 mm apart) on a printed bracket P-10; M3 × 6, engagement 2.5 mm (Daheng limit 2.5 to 2.7). Tilt set by three spring-loaded M3 × 20 screws into P-09.

**CAD verification** (`05_CAD/source/checks.py`): no part collisions; camera field and backlight path clear; flip clears everything over 180° and lands on its stops (0.2 mm gap at 0°/180°, blocked beyond); drawer moves 256 mm freely; dish clear of the front by 56 mm.

## 7. Decisions log

| Decision | Reason | Alternatives rejected |
|---|---|---|
| Mono industrial USB3 camera (O-01) | Resolution, manual exposure, stable images | Webcam (auto exposure, low quality); colour camera (lower resolution) |
| 16 mm 12 MP lens (O-02) | Matches 1.85 µm pixels | Low-MP CCTV lenses |
| Three light modes | Covers clear, opaque, chromogenic agar and pinpoint colonies | Single backlight |
| DIY edge-lit backlight in a flip cradle | Black background for darkfield, low cost | Industrial 200 × 200 panel (too big to flip, ~€350) |
| Printed faceted darkfield ring + RGBW top ring | Tuned geometry, colour choice | Commercial ring/dome lights (white only, €120 to 430+) |
| 24 V RGBW strip | No level shifter, screw-terminal switching | SK6812 addressable strip |
| Pico 2 on screw-terminal board | No soldering, simple serial protocol | Perfboard; Pimoroni Plasma; machine-vision controller (€300+) |
| Hall sensor | Robust, solderless | Glass reed switch |
| Ball-bearing runners KA 1730/300 | Smooth, repeatable drawer, 256 mm travel so the dish comes fully out | Printed sliding guides; KA 1730/250 (206 mm, dish not free) |
| Panels screwed to the profile (rev C) | Rigid, light-tight, no clips | Panel clips |
| Laser-cut 4 mm runner strips + glued Hall holder (rev C) | Flat, accurate, cheap; sensor position set on the device | Printed strips with integrated cradle |
| FDM PETG (rev C) | In-house printing, minimal support | SLS PA12 (outsourced) |
| Hammond 1591ESFLBK (rev C) | Flange holes outside the box: mount from outside | 1591ESBK (screws through the box floor) |
| Printed camera tilt bracket into the camera's M3 threads | No ready bracket for the 29 mm body; holds alignment; no screws on the housing | Bracket + ball head (drifts); clamp collar with set screws (rev B) |
| Bought box, feet, handle | Cheaper and better than printed | Printed |
| Acrylic stage disc | Comes with the laser kit | Float glass (can be swapped in) |
| Dutch suppliers when the price is similar | Delivery, purchasing | n/a |
| Budget | Core ≈ €1206 incl. VAT (target €1000) | n/a |

## 8. Revision history

**Rev C.1 (11 Dec 2026)**: material check with the laser shop. L-14/L-15 in 4 mm gloss black; L-07 3 mm opal (~32 %); L-08 2 mm opal bought separately (O-60); L-10 white sheet ≤ 0.3 mm cut by hand; L-11 to L-13 only after approval of own material. Replacements only, no dimension changes.

**Rev C (26 Nov 2026)**: panels screwed to the profile (86 × M5 into drop-in T-nuts); front opening 260 × 43 mm; back panel holes for the Hammond 1591ESFLBK; runner KA 1730/250 → KA 1730/300 (256 mm travel) with Hettich hole pattern; printed runner strips → laser-cut L-14 plus glued Hall holder P-16; tray P-01 redesigned for FDM (253 mm, fits a 256 mm bed); separate drawer front L-15 with KIPP handle; backlight stack clamped by new bezel P-17; P-04 printable without support, stops as two pads on P-06; servo horizontal in U-bracket P-05; top-light ring 20 mm total, LED-to-diffuser 10.7 mm; camera model corrected to Daheng drawing, bracket P-10 into the camera's M3 holes; all printed parts FDM PETG; CAD checks extended; core ≈ €1206 incl. VAT.

**Rev B.1 (11 Nov 2026)**: L-07 diffuser 3 mm opal (was 2 mm), P-08 retainer 6 mm.

**Rev B (11 Nov 2026)**: buildable without soldering. 24 V RGBW strip instead of SK6812 (no level shifter); Pico 2 on screw-terminal board instead of perfboard; MOSFET modules and DDR-15G-5 with screw terminals; KY-003 Hall module instead of reed switch; nut pockets instead of heat-set inserts; pre-cut profiles and drop-in T-nuts; laser-cut kit; mechanical flip end stops; `FLIPTEST` firmware command.

**Rev D (26 Nov 2026, not built)**: machined workshop version with DYNAMIXEL XC330 flip servo and firmware 2.0. Kept for reference only.

## 9. Known limitations and open checks

- Several product codes and prices to confirm (pre-order checklist).
- Very crowded plates (> 1000) will undercount touching colonies.
- Acrylic stage disc can scratch; replace with Ø110 × 2 mm float glass if needed.
- P-03 darkfield ring needs support in FDM.
- Top-light LEDs are 10.7 mm above the diffuser: check for hot spots in the first top-light images; flat-field correction covers small ones.
- The 1 mm / 2 mm clearances under P-03 need parts printed to size.
- MG90S servo has no position feedback: flip completion is time-based (~0.7 s) plus the mechanical end stops; the software adds a settle delay and cannot verify the panel position except by image content.

## 10. Facts the software depends on

| Fact | Value | Used by |
|---|---|---|
| Image size | 4024 × 3036, 12-bit in 16-bit container | image writer, synthetic generator |
| Nominal scale | ~33 µm/px, calibrated from the 30 mm scale bar | calibration, size filters |
| Plate position | fixed pocket, Ø95.5 mm, centred in the field | plate mask prior |
| Fiducials | 3 dots + 30 mm bar + 0° mark in every image | drift check, levelling, spiral sectors |
| Light modes | firmware modes BL, DF, TOP + any of RGBW; channels on/off, no dimming; one mode at a time | imaging profiles: brightness via exposure and gain |
| Flip | 0° (light side up) / 180° (black side up), ~0.7 s, blocking; `OK` arrives after the flip; no feedback | capture sequence |
| Drawer sensor | Hall, active low, closed = plate in position, `EVT DRAWER …` on change, 50 ms debounce | run trigger |
| Serial | Pico 2 over USB CDC, LF-terminated text, `ID` → `CFU-COUNTER revB fw 1.0` | controller driver, discovery |
| Camera SDK | Daheng Galaxy SDK, Python `gxipy` | camera driver |
| Minimum colony | ~0.2 mm visible (6 px); 0.3 mm assumed as count threshold | segmentation parameters |
| Count range | ~10 to ~1000 per plate | TNTC threshold |
| Calibration target | printed checkerboard/dot target in holder P-11 at agar height | calibration screen |
| Acceptance test | build guide Module 6 (service page) and Module 7 (scale 30 ± 0.3 mm, fiducials found, levelling green) | steps 1.7 and 3.8 of the build plan |

Source files in the hardware package: `00_design_summary.md`, `01_order_list.xlsx`, `02_print_and_cut_list.xlsx`, `03_build_guide.pdf` + rev C addendum, `04_production_files/`, `05_CAD/`, `06_impressions/`, `07_electronics/` (wiring diagram, firmware, command reference), `08_validation/` (method-validation SOP), `09_admin/` (changelog, pre-order checklist, licence).
