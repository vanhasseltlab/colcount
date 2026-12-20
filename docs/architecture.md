# colcount: software architecture

Status: draft 1, 20 Dec 2026. Hardware: CFU counter rev C (see project docs `cfu_counter_design_summary.md`).

## 1. Scope

Desktop application for one Windows lab PC that drives the rev C CFU counter, counts colonies, stores every raw image forever, and exports per-plate CSV files. Used by PhD students and technicians of one group. Up to 500 plates per day.

### 1.1 Requirements (from the specification interview, 20 Dec 2026)

| Area | Requirement |
|---|---|
| Users | No login. Operator picked per experiment from an editable list. |
| Experiments | Mostly time-kill: one species/strain, one or more drugs, several concentrations, several time points, a dilution series and replicates per condition. Occasionally PFU. |
| Metadata per plate | project ID, experiment ID, operator, species, strain, drug, concentration + unit, time point (h), dilution (exponent n for 10^-n), plating volume (µl, default 100), medium, replicate ID, plate layout, count type (CFU/PFU), comment. |
| Entry | Manual, via a plate table prepared before imaging. Unchanged fields carry forward. CSV import optional. |
| Plates | 90 mm round only. Layouts: spread (release 1), spot/grid, spiral (later). |
| Imaging | Default mode by medium (clear agar: backlight; opaque: darkfield + top light; PFU: backlight). Operator can override. Preview/test screen to tune mode, light, exposure, gain on a test plate. Settings saved as an imaging profile, stored with every image and in the CSV header. |
| Trigger | Drawer closed triggers capture after a settle delay. |
| Counting | Count always reported. Flags: above countable range (TNTC), many merged colonies, focus, exposure, plate not found. Target ±5 % vs careful manual count for 30 to 300 colonies. |
| Failures | Unusable image: app stops, operator retakes or explicitly skips (logged with reason). |
| Review | Three modes, all available: flagged only, random sample + flagged, every plate on the fly. Click add/remove colonies. Auto and corrected counts stored separately. |
| Calibration | Scale bar, fiducials and focus checked on every image; warning on drift. Manual calibration screen (focus aid, guided levelling, flat field). |
| Storage | Local. Raw 16-bit TIFF + JSON sidecar. Folder `operator/projectID/experimentID/`, file `PROJ_EXP_DRUG_Cn_Th_Dn_Rn.tiff`. Kept forever. Backup outside the app. |
| Export | One CSV per experiment, one row per plate (per spot for grid plates), CFU/ml or PFU/ml per plate. No aggregation (done in R). |
| Run control | Resume interrupted runs. Reassign metadata of an imaged plate (file renamed, old name logged). |
| Validation | Mode to import two manual counts for ~50 plates and export a tidy CSV for R. |
| ML readiness | Every corrected plate saved as COCO-style annotation. GPU used if present, not required. |
| Deployment | One online PC. Updates by `git pull` + update script. |
| Hardware test | Service screen: each light channel, FLIPTEST, drawer state, live view. |

### 1.2 Throughput budget

500 plates in 8 h is one plate per 58 s, all-in. Budget: capture ≤ 3 s after drawer close (settle 0.5 s, flip 0.7 s only in multi-mode, exposure ≤ 0.5 s per mode, save ≤ 1 s), analysis ≤ 3 s in the background, UI never blocked. Storage: ~12 MB per compressed 16-bit frame; backlight only ≈ 6 GB/day, ≈ 1.5 TB/year.

## 2. System context

```
 operator ──keyboard / big buttons / optional USB button──► colcount (Windows PC)
                                                              │  USB3        │ USB serial (COM)
                                                              ▼              ▼
                                                     Daheng MER2-1220     Pico 2 controller
                                                     (12 MP mono)         lights, flip servo, Hall sensor
 data root (local disk) ◄── TIFF + JSON + SQLite + CSV ──┘
```

## 3. Layers and packages

```
colcount/
  app/            orchestration, settings, logging, worker process, launcher
  devices/        camera + controller interfaces, Daheng and Pico drivers, simulators
  acquisition/    imaging profiles, capture sequences, drawer trigger, image writer
  calibration/    fiducials, scale bar, focus metric, levelling, flat field, drift check
  analysis/       plate mask, preprocessing, segmentation, splitting, QC flags, layouts
  data/           models, SQLite store, file naming, CSV export, COCO export
  ui/             PySide6 screens
tests/
  unit/           no hardware, fast
  integration/    simulators, end-to-end runs
  hil/            hardware-in-the-loop scripts, skipped when no device present
  data/           small test images, synthetic generator fixtures
docs/
firmware/         Pico firmware (copied in, with its protocol spec)
scripts/          update.ps1, launcher, benchmark
```

Dependency direction is strictly downward: `ui` → `app` → (`acquisition`, `analysis`, `calibration`, `data`) → `devices`. Nothing below `app` imports Qt. Every module is usable from a script or notebook without the UI.

### 3.1 devices

`CameraInterface`
- `open()`, `close()`
- `configure(exposure_us, gain_db, roi=None)`
- `grab() -> np.ndarray[uint16, H×W]` single frame
- `start_stream(callback)`, `stop_stream()` for live view at reduced resolution
- `info() -> CameraInfo` (model, serial, pixel size, max resolution)

Implementations: `DahengCamera` (gxipy), `SimCamera` (returns synthetic plates from `tests/data/synth`, including known ground-truth colony positions, or replays stored TIFFs).

`ControllerInterface` (mirrors firmware 1.1, see §7; the firmware owns the flip/light interlocks)
- `set_mode(mode: "OFF"|"BL"|"DF"|"TOP", colours: str = "W")` blocks until the firmware replies `OK` (includes the ~0.7 s flip when the panel has to move)
- `flip(pos: 0|180)`, `flip_test(n=5)`
- `status() -> ControllerStatus(mode, flip, drawer)`
- `on_drawer(callback)` event from the Hall sensor (`EVT DRAWER OPEN/CLOSED`, 50 ms debounce in firmware)
- `servo_raw(us)`, `set_servo_endpoint(pos, us)` for the service screen only
- `firmware_version()`

No dimming: the six channels are on/off, so an imaging profile sets brightness through exposure and gain, not light level.

Implementations: `PicoController` (pyserial, line-based text protocol, see §7), `SimController` (scriptable drawer events for tests).

Discovery: camera by Daheng enumeration, controller by scanning COM ports for a reply starting with `CFU-COUNTER` to `ID`. Both report a clear error in the UI if absent; the app still starts in simulation mode for development.

### 3.2 acquisition

- `ImagingProfile`: name, ordered list of modes; per mode: firmware mode (`BL`, `DF`, `TOP` + colours), exposure, gain, number of frames to average. Flip side follows from the mode (firmware decides). Stored in the database, referenced by experiments, embedded in every JSON sidecar.
- `CaptureSequence.run(profile) -> list[Frame]`: for each mode, `MODE …`, wait for `OK`, wait 100 ms for the LEDs, grab, then `MODE OFF` at the end (the sequence recommended in `firmware/command_reference.md`). Modes are ordered to minimise flips (BL first, then DF and TOP). Returns frames with timing.
- `DrawerTrigger`: subscribes to the controller's drawer event, debounces, waits the settle delay, fires `plate_ready`.
- `ImageWriter.save(frames, metadata) -> paths`: 16-bit TIFF with deflate compression, one file per mode (`..._R1.tiff` for the primary mode, `..._R1_dark.tiff`, `..._R1_top.tiff` for extra modes), JSON sidecar with full metadata, profile, calibration IDs, software version, checksums.

### 3.3 calibration

All functions pure (ndarray in, numbers out), so they are unit-testable on synthetic images.

- `find_fiducials(img) -> 3 points (px)`: the three dots in the plate pocket.
- `measure_scale_bar(img, fiducials) -> µm/px`.
- `focus_score(img, roi) -> float` (variance of Laplacian on the scale bar and plate rim).
- `tilt_from_fiducials(points) -> (tilt_x, tilt_y)` compared to the reference geometry; drives the guided-levelling indicator.
- `flat_field(dark, bright) -> gain map` per imaging mode; applied in analysis.
- `drift_check(img, calibration) -> list[Warning]`: scale within ±1 %, fiducials within ±5 px, focus within 70 % of the calibrated score.

`Calibration` record: device ID, date, µm/px, fiducial positions, focus reference, flat-field file paths per mode.

### 3.4 analysis

Pipeline API, independent of the UI and the camera:

```python
result = analyze(image, profile, layout, calibration, params) -> AnalysisResult
```

Steps for a backlight spread plate (release 1):
1. Plate mask: circle fit on the rim using the known pocket position, exclude the rim band (parameter, default 3 mm) and any region editor overrides.
2. Preprocessing: flat-field correction, background estimation (large-kernel morphological or polynomial), contrast normalisation, optional inversion (PFU/darkfield so colonies are always bright on dark internally).
3. Segmentation: adaptive threshold (or Otsu on the normalised image), hole filling, small-object removal (min area from the minimum colony diameter, default 0.3 mm).
4. Splitting touching colonies: distance transform + h-maxima seeds + watershed. Keeps a `merged_fraction` statistic (objects split or with solidity below threshold).
5. Measurement: per colony centroid, area, equivalent diameter, circularity, mean intensity.
6. QC flags: `tntc` (count above the configurable limit or coverage above a fraction), `merged` (merged_fraction above threshold), `focus`, `exposure` (saturation or too dark), `no_plate`, `drift`.
7. Output `AnalysisResult`: count, colony table, mask, flags, timing, parameter set and algorithm version (so results are reproducible).

Layouts: `SpreadLayout` (one region), `GridLayout` (template of spot circles, each with its own dilution and sample; auto-detect helper; manual editing), `SpiralLayout` (sectors from the 0° mark and a configurable deposition table). Each layout yields one or more `CountRegion`s; the core pipeline counts per region.

Later: `MLSegmenter` implementing the same step-3/4 interface (Cellpose/StarDist-type), chosen per profile, GPU if `torch.cuda.is_available()`.

### 3.5 data

SQLite (one file in the data root, WAL mode) via SQLAlchemy/SQLModel. Tables:

- `users` (name, active)
- `projects` (project_id, description)
- `experiments` (experiment_id, project, operator, species, strain, count_type, medium, concentration_unit, imaging_profile, layout, status, created, notes)
- `plate_specs` (experiment, sequence number, drug, concentration, concentration_code, time_point_h, dilution_exp, volume_ul, replicate_id, grid position or sector when applicable, status: pending/imaged/skipped, skip reason)
- `plate_images` (plate_spec, mode, path, checksum, captured_at, exposure, gain, light levels, calibration_id, drift warnings)
- `counts` (plate_image, region, algorithm version, parameters hash, auto_count, flags, colony table path, runtime)
- `corrections` (count, user, time, added points, removed points, corrected_count, override count, comment)
- `imaging_profiles`, `calibrations`, `layout_templates`
- `events` (append-only log: captures, skips, reassignments, calibrations, exports)

The database is a convenience index; the TIFF + JSON files are the source of truth and the database can be rebuilt from them (`colcount reindex`).

File naming: `{PROJ}_{EXP}_{DRUG}_C{n}_T{h}_D{n}_R{n}.tiff`, e.g. `CH01_EXP02_COL_C1_T10_D4_R1.tiff`. Tokens sanitised to `[A-Za-z0-9-]`, concentration code `C{n}` maps to the real value in the metadata, collision gets `_2`, `_3` suffixes. Folder `{data_root}/{operator}/{PROJ}/{EXP}/`.

CSV export: header block (`# key: value` lines: experiment metadata, imaging profile, calibration, software version, export time) followed by one row per plate or region: all metadata columns, `auto_count`, `corrected_count`, `final_count`, `flags`, `cfu_per_ml` (= final_count × 10^dilution × 1000 / volume_ul), `image_file`, `reviewed_by`.

COCO export: images + colony points/boxes from corrected plates, per experiment or whole data root.

### 3.6 ui (PySide6)

Screens, each a widget with its own view-model, keyboard-first, big buttons:

1. **Home**: device status (camera, controller, calibration age), recent experiments, buttons New experiment / Resume / Review / Calibrate / Service.
2. **Users**: list, add, deactivate.
3. **Experiment setup**: metadata form (carry-forward from last experiment), condition builder (drugs × concentrations × time points × dilutions × replicates → plate table), table editor with fill-down, CSV import, choose layout, imaging profile, review mode.
4. **Imaging setup / preview**: live view, captures all modes of a test plate side by side, sliders for light level, exposure, gain, shows the auto count live, save as profile.
5. **Run**: large "next plate" label (sequence number plus drug/conc/time/dilution/replicate), live view, last image with overlay and count, flags, progress (n of N), buttons Accept / Retake / Skip / Back, drawer indicator. On-the-fly add/remove when review mode is "every plate".
6. **Review**: queue with filters (flagged, random sample, all, experiment), overlay editor (click to add/remove, override number, comment), accept.
7. **Reassign**: pick an imaged plate and a pending spec, swap metadata (file renamed, event logged).
8. **Calibration**: focus aid (live focus score), guided levelling (three indicators), scale check, flat-field capture per mode, history.
9. **Service**: individual light channels, FLIPTEST, drawer state, camera info, raw capture to file.
10. **Export**: per experiment CSV, COCO, validation CSV.
11. **Validation**: import manual counts sheet, match, export.

### 3.7 app

- `Settings` (TOML in `%APPDATA%/colcount/` plus defaults in the repo): data root, COM port, camera serial, settle delay, review sampling fraction, QC thresholds.
- `AnalysisWorker`: separate process (multiprocessing) fed by a queue; results come back through a queue polled by a Qt timer. Keeps the UI responsive and isolates native crashes.
- `RunController`: state machine, see §5.
- Logging: rotating file log in the data root, plus the `events` table for user-relevant history.

## 4. Threads and processes

| Context | Work |
|---|---|
| Qt main thread | UI only |
| Camera thread | streaming for live view (binned 2×2 or 4×4), full-resolution grab on request |
| Serial thread | reads controller lines, emits drawer events |
| Analysis process | runs `analyze()`; one per PC core at most two in parallel |
| Writer thread | TIFF compression and disk write, so the next capture is not delayed |

## 5. Run state machine

```
IDLE ─select experiment─► READY(next spec)
READY ─drawer closed + settle─► CAPTURING ─frames saved─► ANALYSING
ANALYSING ─ok─► SHOW_RESULT ─accept (or auto-accept when not reviewing every plate)─► READY(next)
ANALYSING ─unusable (no plate, focus, exposure)─► BLOCKED ─retake─► CAPTURING
                                                            └─skip + reason─► READY(next)
any state ─drawer opened─► stays; drawer closed again in SHOW_RESULT means "accepted, next"
READY with no pending specs ─► DONE
```

Persisted after every transition, so closing the app mid-run and reopening resumes at the same plate. Accept/retake/skip are the three keys (Enter, R, S) and three big buttons.

## 6. Error handling policy

- Hardware missing at start: say which, offer simulation mode (development) or retry.
- Controller line timeout or camera grab failure during a run: pause with a message, retry button; never lose a saved image.
- Disk full or write error: stop the run before capture, show free space on Home.
- Analysis exception: image is still saved, plate flagged `analysis_error`, run continues after operator confirms.
- Everything written to the log with context (experiment, plate, state).

## 7. Controller serial protocol (firmware 1.1, MicroPython, `firmware/main.py`)

USB CDC serial, any baud, LF-terminated, case-insensitive, one reply line per command. Full reference: `firmware/command_reference.md`.

| Command | Reply | Meaning |
|---|---|---|
| `ID` | `CFU-COUNTER revC fw 1.1` | discovery |
| `MODE OFF` | `OK MODE OFF` | all lights off |
| `MODE BL` | `OK MODE BL` | flip to 0°, backlight on |
| `MODE DF` | `OK MODE DF` | flip to 180°, darkfield on |
| `MODE TOP <RGBW>` | `OK MODE TOP RG` | flip to 180°, top light with the listed colours |
| `FLIP 0` / `FLIP 180` | `OK FLIP 0` | move panel only (lights off, mode OFF) |
| `FLIPTEST [n]` | `OK FLIPTEST 5 cycles` | n cycles |
| `STATUS` | `STATUS MODE=BL FLIP=0 DRAWER=CLOSED` | poll |
| `SERVO <µs>`, `SET SERVO0|SERVO180 <µs>` | `OK …` | servo calibration (service screen) |
| (event) | `EVT DRAWER OPEN` / `EVT DRAWER CLOSED` | Hall sensor, 50 ms debounce |
| (error) | `ERR …` | unknown command, bad or out-of-range argument, line > 128 chars; nothing changes |

Firmware rules the software relies on: one light mode at a time; the panel never moves with lights on; `OK` for a `MODE` command arrives after the flip has completed (blocking `flip_ms`, default 700 ms, stored in `config.json` on the Pico); power-up state is lights off, panel at 0°. The firmware prints its version line on boot, so the driver discards any unsolicited line that is not `EVT …`.

Known firmware quirks to handle in the driver: `FLIP` and `FLIPTEST` block the Pico main loop, so drawer events are delayed during a flip; `MODE` replies take up to 0.8 s; the drawer state is reported only on change, so the driver sends `STATUS` once after connecting. The `firmware/` folder is a copy of the hardware package; changes to the firmware go through the hardware repository and are copied here with a version bump. A conformance test (`tests/hil/test_protocol.py`) runs every command against the Pico.

## 8. Technology choices

| Choice | Decision | Reason |
|---|---|---|
| Language | Python 3.12 | Daheng SDK (gxipy), scientific stack, lab maintainability |
| UI | PySide6 | Live view performance, native desktop, keyboard handling |
| Imaging | numpy, scikit-image, OpenCV, tifffile | Standard, well tested |
| Database | SQLite via SQLAlchemy | Single file, no server, rebuildable from files |
| Packaging | `uv` lock file + `scripts/update.ps1` + shortcut to launcher | One PC, online, `git pull` updates |
| Tests | pytest, synthetic plate generator, HIL scripts gated by a `--hardware` flag | Testable without the box |
| CI | GitHub Actions on Windows and Ubuntu | Catches Windows-only issues |
| Code quality | ruff, mypy (gradual), pre-commit | |
| Versioning | semantic version, written into every JSON sidecar and CSV header | Reproducibility |

## 9. Releases

1. Backlight spread plates: devices + simulators, service screen, data layer, calibration basics, analysis v1, experiment setup, run workflow, review, CSV export.
2. Imaging profiles and preview screen, darkfield and top light, flip, flat field per mode.
3. Spot/grid plates with region editor, PFU mode.
4. Spiral plates, validation mode, COCO export, GPU detection, ML segmenter slot.

Details, sub-steps and tests: `docs/build_plan.md`.

## 10. Open points

- Firmware 1.1 identifies as "revC" (was "revB fw 1.0"); the same change is still to be made in the hardware package copy.
- Minimum colony size of interest (assumed 0.3 mm).
- Spiral plater model and deposition table.
- Second copy of the data root (outside the app, but the Home screen should show the age of the last backup if a marker file is present).
