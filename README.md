# colcount

Software for the DIY CFU counter (rev C): drives the camera and controller, counts colonies, stores raw images, exports CSV.

- `docs/architecture.md`: requirements, layers, data model, protocols, decisions.
- `docs/build_plan.md`: step-by-step build plan with a test per sub-step.
- `docs/hardware_revC.md`: technical reference of the rev C hardware (specs, wiring, pin map, decisions, facts the software depends on).
- `docs/wiring_diagram.pdf`: controller box wiring.
- `docs/future_ideas.md`: ideas for later versions and what release 1 does now to keep them cheap.
- `firmware/`: Pico 2 MicroPython firmware 1.1, install guide and command reference (copied from the hardware package).

## Development

Requires [uv](https://docs.astral.sh/uv/). Python 3.12 is installed by uv if missing.

Each command is on its own line with no inline comments, so it pastes into
Windows cmd, PowerShell and bash alike.

Set up the environment (creates `.venv` with the locked dependencies):

```
uv sync
uv run colcount --version
```

Start the desktop app. Without the box connected it runs on the simulators and
says so in an orange banner; on the Run screen, Space puts a synthetic plate in
the simulated drawer.

```
uv run colcount gui
```

Full screen, as on the lab PC:

```
uv run colcount gui --fullscreen
```

Check an installation: settings, data root, database, devices and a synthetic
plate, one line per check. This is what the update script runs last.

```
uv run colcount selftest
```

Other commands: `colcount upgrade-db` migrates the database in place,
`colcount backup-db` copies it aside, and `colcount reindex` rebuilds it from
the image and experiment files (only when you mean to). On the lab PC,
`scripts/update.ps1` updates and `scripts/install_shortcut.ps1` puts the
shortcuts on the desktop; `docs/manual.md` is the operator manual, and
`scripts/make_screenshots.py` refreshes its screenshots.

Unit and simulator tests (no hardware):

```
uv run pytest
```

Include the slow nightly simulator runs, or the hardware-in-the-loop tests
(lab PC with the box connected):

```
uv run pytest --slow
uv run pytest --hardware
```

Lint, format check and type check:

```
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

Optional: run those checks on every commit:

```
uv run pre-commit install
```

Settings: defaults are in `colcount/app/default_settings.toml`. Put overrides in
`%APPDATA%\colcount\settings.toml` (Windows) or `~/.config/colcount/settings.toml`
(Linux), or point `COLCOUNT_SETTINGS` at a file. Only changed keys are needed.

Logs go to `<data root>/logs/colcount.log` (rotating).

Status: under construction, see the build plan.
