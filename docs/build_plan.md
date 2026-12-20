# colcount: step-by-step build plan

Companion to `architecture.md`. Each major step is split into sub-steps with one distinct function each. Every sub-step ends with a test that must pass before the next one starts. "Unit" tests run without hardware on every push (CI). "Sim" tests run end-to-end against the simulators. "HIL" tests need the box and run on the lab PC with `pytest --hardware`. "Manual" tests are a short checklist done by a person.

Working rule: Claude drafts code and tests per sub-step as a pull request; the architecture owner reviews and merges. No sub-step is merged with a failing or missing test.

Effort column is a rough estimate in working sessions (half days) including tests.

---

## Step 0. Repository and tooling

| # | Function | Done when | Test | Effort |
|---|---|---|---|---|
| 0.1 | Repo skeleton: `pyproject.toml`, `uv` lock, package `colcount`, `ruff`, `mypy`, `pre-commit`, `README` | `uv sync` works on Windows and Linux | CI: lint + one trivial test green on both OSes | 1 |
| 0.2 | Settings: TOML defaults in repo, user overrides in `%APPDATA%/colcount/settings.toml`, typed access | Missing file gives defaults; bad value gives a clear error | Unit: load defaults, override one key, invalid type rejected | 0.5 |
| 0.3 | Logging: rotating file log + console, module loggers, version stamp at start | Log file appears in data root | Unit: log line contains version and module | 0.5 |
| 0.4 | Version: single source (`colcount/__version__.py`), git describe in dev builds | `colcount --version` prints it | Unit | 0.25 |

---

## Step 1. Device layer and simulators

| # | Function | Done when | Test | Effort |
|---|---|---|---|---|
| 1.1 | `CameraInterface` + `SimCamera`: returns synthetic 4024×3036 uint16 frames; supports exposure/gain (scales intensity), binned streaming | Frame shape, dtype, timing correct | Unit: shape/dtype; exposure doubles mean intensity; stream delivers ≥ 5 fps at 4× binning | 1 |
| 1.2 | Synthetic plate generator (`tests/data/synth.py`): plate rim, fiducials, scale bar, 0° mark, colonies with given count/size/clustering, noise, vignetting, optional blur; returns ground truth | Deterministic from a seed | Unit: ground-truth count equals requested; regenerate with seed gives identical image | 1.5 |
| 1.3 | `DahengCamera` via gxipy: open by serial, configure, single grab, stream, clean close | Frames from the real camera | HIL: grab 10 frames; mean intensity scales with exposure; 4× binned stream ≥ 10 fps; reopen after close works | 1.5 |
| 1.4 | `ControllerInterface` + `SimController`: light state, flip state, scriptable drawer events | Unit-testable protocol parsing | Unit: parse all reply/event lines, including partial lines and noise | 1 |
| 1.5 | `PicoController` via pyserial: port discovery by `ID?`, command/reply with timeout, event thread, reconnect | Works with the Pico | HIL: every command of §7; drawer event latency < 100 ms; unplug/replug recovers | 1.5 |
| 1.6 | Device manager: discovers both devices, falls back to simulators with a visible banner | App starts with 0, 1 or 2 devices present | Sim: start with none; HIL: start with both | 0.5 |
| 1.7 | Service screen (first UI): live view, six light buttons + sliders, FLIP LIGHT/BLACK, FLIPTEST, drawer indicator, raw capture to file | Matches assembly guide Module 6 test | Manual checklist on the box; Sim: all buttons work with simulators | 1.5 |

Milestone 1: the assembled box can be tested from the laptop (assembly guide Modules 6 and 7 use this screen).

---

## Step 2. Data layer

| # | Function | Done when | Test | Effort |
|---|---|---|---|---|
| 2.1 | Models and SQLite schema (SQLAlchemy), migrations (Alembic) | Create empty DB, upgrade works | Unit: create, insert one of each, round trip | 1.5 |
| 2.2 | Users: list, add, deactivate | | Unit | 0.25 |
| 2.3 | File naming and layout: token sanitising, concentration code mapping, collision suffix, folder creation | Nasty inputs produce valid Windows paths | Unit: spaces, slashes, unicode, 260-char limit, duplicate names | 0.5 |
| 2.4 | Image writer/reader: 16-bit TIFF (deflate), JSON sidecar schema (versioned), checksum | Round trip identical | Unit: pixel-exact round trip; sidecar validates against JSON schema; checksum detects a flipped bit | 1 |
| 2.5 | Plate table generation: conditions × dilutions × replicates → ordered `plate_specs`, carry-forward rules | Example time-kill experiment produces the expected table | Unit: 2 drugs × 3 conc × 4 time points × 3 dilutions × 2 reps = 144 rows, correct order and codes | 1 |
| 2.6 | CSV import of a plate table (template provided) | Bench-prepared sheet loads | Unit: template round trip; bad rows reported with line numbers | 0.5 |
| 2.7 | CSV export: header block + one row per plate/region, CFU/ml formula | Golden file matches | Unit: golden file; CFU/ml for D4, 100 µl, 57 colonies = 5.7e6 | 0.75 |
| 2.8 | Events log + `reindex` command rebuilding the DB from TIFF/JSON files | Delete DB, reindex, identical export | Sim: export before and after reindex are equal | 1 |

---

## Step 3. Calibration

| # | Function | Done when | Test | Effort |
|---|---|---|---|---|
| 3.1 | Fiducial detection (3 dots) | Sub-pixel centres | Unit: synthetic with known positions ± 0.3 px, robust to a colony near a dot | 1 |
| 3.2 | Scale bar measurement → µm/px | | Unit: synthetic 30 mm bar at 33.0 µm/px → 33.0 ± 0.1 | 0.5 |
| 3.3 | Focus score | Monotonic with blur | Unit: score decreases with Gaussian sigma 0, 1, 2, 4 | 0.5 |
| 3.4 | Tilt from fiducials vs reference geometry → three levelling indicators | | Unit: synthetic affine tilt recovered within 0.1° | 1 |
| 3.5 | Flat field per mode: capture dark + bright reference, build gain map, apply | Vignetting removed | Unit: synthetic vignetting flattened to < 2 % residual | 1 |
| 3.6 | Drift check per image (scale, fiducials, focus) → warnings | | Unit: shifted/blurred synthetic triggers the right warning, clean image none | 0.5 |
| 3.7 | Calibration record storage and history | | Unit | 0.25 |
| 3.8 | Calibration screen: focus aid, guided levelling, scale check, flat-field capture | Assembly guide Module 7 test passes | HIL/manual: scale bar 30 ± 0.3 mm, fiducials found, all three indicators green after levelling | 1.5 |

Milestone 2: box aligned and calibrated with the software.

---

## Step 4. Analysis v1 (backlight, spread plates)

| # | Function | Done when | Test | Effort |
|---|---|---|---|---|
| 4.1 | Plate mask: rim circle fit from pocket geometry, rim exclusion band | | Unit: synthetic rim radius ± 2 px; mask excludes rim band | 1 |
| 4.2 | Preprocessing: flat field, background estimate, normalisation, polarity (colonies bright internally) | | Unit: background residual < 2 %; PFU polarity inverted correctly | 1 |
| 4.3 | Segmentation: threshold, hole fill, min size | | Unit: synthetic 100 well-separated colonies → 100 ± 0 | 1 |
| 4.4 | Splitting touching colonies: distance transform, h-maxima, watershed; `merged_fraction` | | Unit: synthetic pairs/triplets split; 200 colonies with 20 % touching → within ±3 % | 1.5 |
| 4.5 | Measurement table per colony | | Unit: diameters match synthetic ± 1 px | 0.5 |
| 4.6 | QC flags: tntc, merged, focus, exposure, no_plate, drift | | Unit: each flag triggered by its synthetic case, none on clean plate | 1 |
| 4.7 | `analyze()` pipeline, `AnalysisResult`, algorithm version + parameter hash, overlay renderer | | Unit: result serialises; same input → same hash; overlay PNG written | 1 |
| 4.8 | Benchmark harness: run on a folder of real annotated images, report count error, runtime | Baseline numbers recorded in `docs/benchmarks.md` | Sim: synthetic suite (10 to 1000 colonies, 3 size classes) within ±5 % for 30 to 300; runtime < 3 s per plate on the lab PC | 1 |
| 4.9 | Parameter tuning on the first real plates from the box (20 plates, manual counts) | ±5 % reached on real clear-agar plates | HIL: benchmark on real set; results committed | 2 |

Milestone 3: trustworthy counts on real backlight spread plates.

---

## Step 5. Experiment setup and run workflow

| # | Function | Done when | Test | Effort |
|---|---|---|---|---|
| 5.1 | `RunController` state machine (§5 of architecture), persisted state, resume | All transitions covered | Unit: every transition; kill and resume at each state keeps the plate sequence | 1.5 |
| 5.2 | `DrawerTrigger` with debounce and settle delay | | Unit: bouncing events give one trigger; delay respected | 0.5 |
| 5.3 | `CaptureSequence` for a single-mode profile, image writer in a background thread | Capture to disk < 3 s | Sim: timing; HIL: timing with real camera | 1 |
| 5.4 | Analysis worker process with queue, result polling | UI thread never blocks | Sim: 50 plates queued, UI timer keeps running, results in order | 1 |
| 5.5 | Experiment setup screen: metadata form with carry-forward, condition builder, table editor (fill-down), CSV import, layout, profile, review mode | A time-kill experiment is set up in < 3 min | Manual: scripted scenario; Unit on the view-model | 2 |
| 5.6 | Run screen: next-plate label, live view, result overlay, flags, progress, Accept/Retake/Skip/Back (keys + big buttons), blocked state for unusable images with skip reason | | Sim: full run of 50 synthetic plates with 3 injected failures; Manual on the box | 2 |
| 5.7 | Reassign metadata of an imaged plate (rename files, update DB, log event) | | Unit: files renamed, old name in events, export reflects change | 0.75 |
| 5.8 | Home screen: device status, calibration age, disk free, recent experiments, resume | | Manual; Unit on status model | 0.75 |
| 5.9 | End-to-end sim run: 500 synthetic plates, measure per-plate wall time and memory | < 10 s per plate without a human; no memory growth | Sim (nightly CI job) | 1 |

Milestone 4: a complete run can be done on the box.

---

## Step 6. Review and corrections

| # | Function | Done when | Test | Effort |
|---|---|---|---|---|
| 6.1 | Overlay viewer: zoom/pan, colony markers, click to add/remove, override number, comment | | Manual; Unit on the edit model (add/remove/undo) | 1.5 |
| 6.2 | Review queue: filters (flagged, random sample with set fraction, all, experiment, date), accept, next | | Unit: sampling reproducible per experiment; Manual | 1 |
| 6.3 | Correction storage: auto vs corrected count, who/when, points | | Unit: export shows both counts, `final_count` prefers corrected | 0.5 |
| 6.4 | On-the-fly review in the Run screen (review mode "every plate") | | Sim | 0.5 |
| 6.5 | COCO export of corrected plates | | Unit: output validates with `pycocotools`; counts match | 0.75 |

Milestone 5 = Release 1. Then the 50-plate two-person validation (Step 9.2) on real plates.

---

## Step 7. Imaging profiles, preview screen, multi-mode (Release 2)

| # | Function | Done when | Test | Effort |
|---|---|---|---|---|
| 7.1 | `ImagingProfile` model, defaults per medium type (clear: backlight; opaque: darkfield + top light; PFU: backlight), CRUD | | Unit | 0.5 |
| 7.2 | Multi-mode `CaptureSequence` with flip, per-mode files, per-mode flat field | | Sim: order and timing; HIL: flip lands each time, images per mode | 1 |
| 7.3 | Preview screen: capture all modes of one plate side by side, sliders for light/exposure/gain, live auto count, save as profile | Operator picks a mode in < 2 min | Manual | 1.5 |
| 7.4 | Analysis for darkfield and top-light images (polarity, background model) | | Unit on synthetic darkfield plates; HIL benchmark on 20 real plates per mode | 2 |
| 7.5 | Profile written into sidecar and CSV header; profile change mid-experiment logged | | Unit: golden export | 0.5 |

---

## Step 8. Spot/grid plates and PFU (Release 3)

| # | Function | Done when | Test | Effort |
|---|---|---|---|---|
| 8.1 | `GridLayout` templates (rows × cols, spot diameter, offsets), per-spot dilution and sample | | Unit | 0.75 |
| 8.2 | Spot auto-detect helper (circle detection on the plate) | | Unit on synthetic spot plates | 1 |
| 8.3 | Region editor: draw/move/resize spot circles and sectors on the image, save per plate or as template | | Manual; Unit on geometry model | 1.5 |
| 8.4 | Per-region counting and export (one row per spot) | | Unit: golden export | 0.5 |
| 8.5 | PFU mode: inverted polarity, lawn detection, plaque flags | | Unit on synthetic plaques; HIL on real PFU plates | 1.5 |

---

## Step 9. Spiral plates, validation, ML readiness (Release 4)

| # | Function | Done when | Test | Effort |
|---|---|---|---|---|
| 9.1 | `SpiralLayout`: 0° mark detection, sectors, deposition table file, CFU/ml per sector rule | | Unit on synthetic spirals | 2 |
| 9.2 | Validation mode: import sheet with two manual counts per plate, match to app counts, tidy CSV for R | | Unit: golden; Manual on 50 real plates | 1 |
| 9.3 | GPU detection and `MLSegmenter` slot behind the segmentation interface (no model yet) | | Unit: falls back to classical when no model/GPU | 0.5 |
| 9.4 | Training-set export script (COCO + splits) and a notebook template for fine-tuning | | Sim: export from synthetic corrections trains a toy model | 1 |

---

## Step 10. Deployment and maintenance (alongside Release 1)

| # | Function | Done when | Test | Effort |
|---|---|---|---|---|
| 10.1 | `scripts/update.ps1`: `git pull`, `uv sync`, DB migration, smoke test | A student can update in one double-click | Manual on the lab PC | 0.5 |
| 10.2 | Launcher shortcut, start in full screen, crash log location | | Manual | 0.25 |
| 10.3 | Backup marker: Home shows age of last external backup if `.last_backup` exists in the data root | | Unit | 0.25 |
| 10.4 | Operator manual (`docs/manual.md`) with screenshots: setup, run, review, calibration, what the flags mean | | Read by one technician, questions folded back in | 1 |

---

## Test infrastructure (built in Step 1 and 2, used everywhere)

- `tests/data/synth.py`: synthetic plate generator with ground truth (colonies, fiducials, scale bar, blur, vignetting, tilt).
- `tests/data/real/`: small set of real images with manual counts, added as they become available (Git LFS or a separate data folder referenced by path).
- Fixtures: `sim_camera`, `sim_controller`, `tmp_data_root`, `example_experiment`.
- Markers: `@pytest.mark.hardware` (skipped unless `--hardware`), `@pytest.mark.slow` (nightly).
- CI: lint + unit on push (Windows, Ubuntu); sim end-to-end nightly; benchmark numbers posted to `docs/benchmarks.md` by hand after each analysis change.

## Order of work and dependencies

```
0 ─► 1.1–1.2 ─► 2 ─► 3.1–3.7 ─► 4 ─► 5 ─► 6 ─► Release 1
      └─► 1.3–1.7 (needs the box) ─► 3.8 ─► 4.9 ─► HIL parts of 5, 6
10 runs in parallel from step 5.
```

Everything except 1.3, 1.5, 1.7, 3.8, 4.9 and the HIL/manual tests can be built and tested before the box exists.

Total rough effort for Release 1: about 50 sessions of half a day, of which roughly 8 need the hardware.
