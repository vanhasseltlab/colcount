# colcount: operator manual

For the person at the bench. It walks through a normal counting session, then
review, calibration, exports and what to do when something looks wrong. The
screenshots come from the simulator, so the pictures on your screen hold real
plates instead of synthetic ones.

The orange bar at the top of a screenshot ("SIMULATION MODE") appears only when
the camera or the controller is missing. On the lab PC there is no orange bar.
If you see one, the box is not connected: see [Something is wrong](#something-is-wrong).

Keyboard shortcuts are written in brackets on the buttons, so you can keep one
hand on the plates: `[N]`, `[Enter]`, `[S]`, `[Esc]`.

---

## 1. Starting and finishing

Double-click **colcount** on the desktop. It starts full screen on the Home
screen. To leave full screen, press `Alt+F4` or close the window; a run in
progress is saved and can be resumed.

![Home screen](images/home.png)

Home shows, from the top:

- **Operator**: pick your name before a run. Counts and corrections are stored
  under it. "Add user" adds a name, "Deactivate user" hides someone who left.
- **Status**: camera, controller, calibration age, free disk and the age of the
  last external backup. Orange is a warning, red needs attention before you run.
- **Recent experiments**: the last ten. An interrupted run shows as resumable;
  select it and press "Resume selected run".
- The buttons along the bottom open the rest of the app.

At the end of the day, copy the data root to the external drive (see
[Backups](#6-backups)) and leave colcount running or close it; nothing is lost
either way.

---

## 2. Setting up an experiment

Press **New experiment [N]**.

![Setup screen](images/setup.png)

Left, the experiment: project and experiment ID, species, strain, medium,
concentration unit and notes. Then four choices that shape the run:

| Choice | What it does |
|---|---|
| **Count type** | CFU (colonies) or PFU (plaques in a lawn). |
| **Imaging profile** | Which lights and exposures. "clear agar" for ordinary plates, "opaque agar" when the agar is dark or cloudy. |
| **Plate layout** | "spread" for a normal plate, a spot grid for spot plates, a spiral for spiral plating. |
| **Review mode** | Which plates come back for checking: flagged (default), a sample, every plate, or none. |

Below, the condition builder writes the plate table for you: one line per drug
(`COL: 0.5 1 2 4`, `control: 0`), the time points, the dilutions as exponents
(`2 3 4` means 10⁻², 10⁻³, 10⁻⁴), replicates and the plated volume. Press
**Build plate table** and the table on the right fills with one row per plate,
in the order you will put them in.

You can edit the table directly: click a cell and type, `Ctrl+D` fills down the
column, and the buttons insert or delete rows. **Import CSV** loads a plate
table someone prepared in Excel; the column names are the ones in the table
header. **Save template** keeps the settings for next time, and the next
experiment starts from your last one.

Press **Create and start run [Ctrl+Enter]**. The plate table is now fixed:
plates are counted in that order.

---

## 3. Running

![Run screen](images/run.png)

The top line says which plate to put in; the bar at the bottom counts progress.
The cycle is:

1. Open the drawer, put the plate in **face up**, close the drawer.
2. The box images it by itself. "Counting…" appears for a second or two.
3. The count and the marked image appear on the right.
4. Press **Accept [Enter]** and take the plate out, or **Retake [R]** if the
   plate moved, or **Skip [S]** if the plate is unusable (you are asked why).

That is the whole loop: plate in, close, read the number, accept, plate out.
A full plate takes about five seconds.

While a result is on the screen you can correct it on the spot: click a colony
the software missed to add it, click a mark to remove it, `Ctrl+Z` undoes. The
count label then says "(edited)".

Other buttons:

- **Capture now [C]** images without waiting for the drawer, for a plate that
  is already in.
- **Change imaging profile…** switches lights mid-run, for example when a batch
  is on darker agar. The change is recorded with the plates it applies to.
- **Reassign a plate…** fixes a plate imaged in the wrong row.

If you have to stop, just close the screen with **Back [Esc]**. The run is
saved; resume it from Home.

---

## 4. Reviewing

Press **Review [V]** on Home, or finish a run with review mode on.

![Review screen](images/review.png)

The filter at the top picks what you see: flagged plates (the default), a
sample, or all of them, for one experiment or all. The plate fills the screen
with a red mark on every counted colony.

- Click an empty spot to **add** a colony, click a mark to **remove** it.
- `Ctrl+Z` undoes, `Ctrl+Y` redoes.
- **Override count** replaces the number outright, for a plate you counted by
  hand. Use the comment box to say why.
- **Save and next [Enter]** stores your correction, **Next (no change) [N]**
  leaves the automatic count as it is.

Your corrections are stored beside the automatic count, never on top of it:
both numbers go to the CSV, and the corrections are what later training uses.

### What the flags mean

| Flag | What happened | What to do |
|---|---|---|
| `no_plate` | No dish found in the image. | Put the plate in properly and retake. |
| `exposure` | The image is saturated or far too dark. | Check the lid, the lights and the profile; retake. |
| `focus` | Sharpness is well below the calibration. | Check that the plate lies flat and the camera has not been knocked; recalibrate if it persists. |
| `drift` | The geometry moved since the calibration, or a spiral plate's 0° mark was not found. | Recalibrate. For spiral plates, check that the mark is visible. |
| `tntc` | Too numerous to count: more colonies, or more area covered, than the method allows. | Use a higher dilution. The number is still stored, marked. |
| `merged` | Many colonies are touching, so splitting them is uncertain. | Review the plate by eye; correct if needed. |
| `no_lawn` | PFU plates: no bacterial lawn was found. | The lawn did not grow, or the plate is wrong. |
| `confluent_lysis` | PFU plates: the lawn is almost completely lysed. | Use a higher dilution. |
| `analysis_error` | The analysis itself failed. | Retake; if it repeats, send the crash log (see below). |

`no_plate`, `exposure`, `focus` and `analysis_error` block the run: the plate
cannot be accepted until you retake or skip it.

---

## 5. Calibration

Press **Calibrate [C]**. Calibrate when the status on Home says the calibration
is old (more than a week), after anything in the box has been moved, and after
changing the camera or the lens.

![Calibration screen](images/calibration.png)

Put the calibration target in, press **Check**, and read the three numbers:
scale (µm per pixel), tilt and focus. Green is fine. **Save calibration** keeps
them as the new reference; every plate imaged afterwards is compared against it,
which is what raises `focus` and `drift`.

**Flat field** records a dark frame and a brightness map per imaging mode, with
an empty stage. It evens out the lighting; take one when you set up a new
profile.

---

## 6. Backups

colcount writes everything into the data root: images, counts, the experiment
files and the database. The path is on the Service screen under "Paths".

Copy that whole folder to the external drive at the end of the day. Then, in the
data root, update the file named `.last_backup` (create it empty if it is not
there). Home reads its date and warns when the last backup is more than a week
old.

The database can always be rebuilt from the files with `colcount reindex`, so
the images and their JSON sidecars are the thing to keep safe.

---

## 7. Exporting results

Press **Export [E]**.

![Export screen](images/export.png)

- **CSV** writes one row per plate (one row per spot or per sector for spot and
  spiral plates), with the experiment metadata in comment lines at the top, the
  automatic count, your correction, the final count, the flags and the titre in
  CFU/ml (or PFU/ml). It opens in Excel and reads cleanly into R.
- **COCO** writes the reviewed plates with their colony positions, for training.

The header lines say exactly how the titre was computed, so the number in the
sheet can be checked by hand.

---

## 8. Validation

Press **Validation [L]**. Use it when you want to show that the software counts
like a person does.

![Validation screen](images/validation.png)

1. **Download the template** and print it, or open it in Excel.
2. Count a set of plates by eye, one or two counters, and fill in the sheet.
3. **Import** it. The screen shows how many plates matched, the mean and worst
   difference between the software and the manual counts, how often the two are
   within 5 %, and the spread between the two counters.
4. **Export** writes it all to CSV for a figure or a supplement.

A plate with spots or spiral sectors is compared as the whole dish, which is
what a person counting it writes down.

---

## 9. Something is wrong

**The orange SIMULATION MODE bar is showing.** The camera or the controller was
not found. Check the USB cables and the power, then restart colcount. The
Service screen says which of the two is missing.

**A plate is counted badly.** Correct it in Review; the count you save is the
one that is exported. If a whole batch is wrong, check the imaging profile and
the calibration before counting more.

**colcount stopped with an error message.** The message names a crash log file.
The Service screen, under "Paths", gives the same folder. Send that file to the
maintainer; it holds no plate images, just the error.

**Everything is slow or the disk is nearly full.** Home shows free disk in red
below 5 GB. Back up and clear old experiments from the data root; the database
can be rebuilt afterwards with `colcount reindex`.

### The Service screen

![Service screen](images/service.png)

For checking the hardware: the lights one at a time, the camera's exposure and
gain, the flip mechanism, the drawer sensor and a raw frame saved to file. It
also shows the paths and runs the **self test**, which checks settings, data
root, database, devices and the analysis in one press. Run it when something
feels wrong, and after an update.

---

## 10. Updating

Double-click **Update colcount** on the desktop. It fetches the new version,
installs it, upgrades the database and runs the self test, printing a line per
step. If a step fails it puts the previous version back and runs the self test
again, so the PC is always left working. Read the last line before closing the
window, and tell the maintainer if it says FAILED.
