# colcount

Software for the DIY CFU counter (rev C): drives the camera and controller, counts colonies, stores raw images, exports CSV.

- `docs/architecture.md`: requirements, layers, data model, protocols, decisions.
- `docs/build_plan.md`: step-by-step build plan with a test per sub-step.
- `docs/hardware_revC.md`: technical reference of the rev C hardware (specs, wiring, pin map, decisions, facts the software depends on).
- `docs/wiring_diagram.pdf`: controller box wiring.
- `firmware/`: Pico 2 MicroPython firmware 1.1, install guide and command reference (copied from the hardware package).

## Development

Requires [uv](https://docs.astral.sh/uv/). Python 3.12 is installed by uv if missing.

```
uv sync                  # create .venv with the locked dependencies
uv run colcount --version
uv run pytest            # unit + simulator tests (no hardware)
uv run pytest --slow     # include the nightly simulator runs
uv run pytest --hardware # include hardware-in-the-loop tests (lab PC with the box)
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run pre-commit install  # optional: run the checks on every commit
```

Settings: defaults are in `colcount/app/default_settings.toml`. Put overrides in
`%APPDATA%\colcount\settings.toml` (Windows) or `~/.config/colcount/settings.toml`
(Linux), or point `COLCOUNT_SETTINGS` at a file. Only changed keys are needed.

Logs go to `<data root>/logs/colcount.log` (rotating).

Status: under construction, see the build plan.
