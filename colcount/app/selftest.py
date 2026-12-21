"""Smoke test run after an update (build plan 10.1).

``colcount selftest`` checks the things an update can break, in order: the
settings file parses, the data root is writable, the database is at the
latest schema, both devices open (simulators count), and the analysis
pipeline counts a synthetic plate. Every check reports its own line, so a
student reading the console sees which step failed rather than a traceback.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from colcount.app.settings import Settings, load_settings
from colcount.devices.manager import Devices
from colcount.version import get_version

#: The synthetic plate the pipeline check counts, and the tolerance on it.
SELFTEST_COLONIES = 80
SELFTEST_TOLERANCE = 8


@dataclass(frozen=True)
class Check:
    """One line of the self test."""

    name: str
    ok: bool
    detail: str
    seconds: float = 0.0

    def line(self) -> str:
        mark = "OK  " if self.ok else "FAIL"
        return f"[{mark}] {self.name}: {self.detail} ({self.seconds:.1f} s)"


def _timed(name: str, fn: object) -> Check:
    t0 = time.perf_counter()
    try:
        detail = fn()  # type: ignore[operator]
        ok = True
    except Exception as exc:  # the point of a smoke test is to report, not raise
        detail, ok = f"{type(exc).__name__}: {exc}", False
    return Check(name, ok, str(detail), time.perf_counter() - t0)


def _check_settings(settings: Settings | None) -> str:
    settings = settings or load_settings()  # raises here, inside a reported check
    return f"data root {settings.data_root}"


def _check_data_root(root: Path) -> str:
    root.mkdir(parents=True, exist_ok=True)
    probe = root / ".selftest"
    probe.write_text("ok", encoding="utf-8")
    probe.unlink()
    return f"{root} is writable"


def _check_database(root: Path) -> str:
    from sqlalchemy import func, select

    from colcount.data.models import Experiment
    from colcount.data.store import DataStore

    store = DataStore(root)
    try:
        with store.session() as s:
            n = s.scalar(select(func.count()).select_from(Experiment))
        return f"opened and migrated, {n} experiments"
    finally:
        store.close()


def _check_devices(settings: Settings, devices: Devices | None) -> str:
    """With ``devices`` the app's own are used: opening a busy camera fails."""
    from colcount.devices.manager import discover

    opened = devices if devices is not None else discover(settings.devices)
    try:
        info = opened.camera.info()
        kind = "simulated" if opened.any_simulated else "real"
        return f"{info.model} ({kind})"
    finally:
        if devices is None:
            opened.close()


def _check_pipeline() -> str:
    from colcount.analysis.pipeline import analyze
    from colcount.devices.synth import generate

    synth = generate(n_colonies=SELFTEST_COLONIES, seed=7)
    result = analyze(synth.image)
    off = abs(result.count - SELFTEST_COLONIES)
    if off > SELFTEST_TOLERANCE:
        raise AssertionError(f"counted {result.count} on a plate with {SELFTEST_COLONIES} colonies")
    return f"counted {result.count} of {SELFTEST_COLONIES} colonies"


def paths_info(settings: Settings | None = None) -> list[tuple[str, Path]]:
    """Where everything lives, for the Service screen and a support e-mail."""
    from colcount.app.crash import crash_dir
    from colcount.app.logging_setup import log_dir
    from colcount.app.settings import user_settings_path

    settings = settings or load_settings()
    root = settings.data_root
    return [
        ("Data root", root),
        ("Settings", user_settings_path()),
        ("Log file", log_dir(root) / "colcount.log"),
        ("Crash logs", crash_dir(root)),
    ]


def selftest(
    data_root: Path | None = None,
    settings: Settings | None = None,
    devices: Devices | None = None,
) -> Iterator[Check]:
    """Run the checks, yielding each as it finishes so the console fills live.

    The running app passes its own ``settings`` and ``devices``, so the test
    does not open a camera it already holds. From the command line both are
    None and everything is loaded afresh.
    """
    settings_check = _timed("settings", lambda: _check_settings(settings))
    yield settings_check
    loaded = settings
    if loaded is None and settings_check.ok:
        loaded = load_settings()
    root = data_root or (loaded.data_root if loaded else None)
    if root is None:  # the settings file is broken: the rest cannot be judged
        for name in ("data root", "database", "devices", "analysis"):
            yield Check(name, False, "skipped: the settings could not be read")
        return
    yield _timed("data root", lambda: _check_data_root(root))
    yield _timed("database", lambda: _check_database(root))
    yield _timed("devices", lambda: _check_devices(loaded or Settings(), devices))
    yield _timed("analysis", _check_pipeline)


def run_selftest(
    data_root: Path | None = None,
    echo: bool = True,
    settings: Settings | None = None,
    devices: Devices | None = None,
) -> tuple[bool, list[Check]]:
    """Run every check; return whether all passed and the checks themselves."""
    if echo:
        print(f"colcount {get_version()} self test")
    checks: list[Check] = []
    for check in selftest(data_root, settings, devices):
        checks.append(check)
        if echo:
            print(check.line(), flush=True)
    ok = all(c.ok for c in checks)
    if echo:
        failed = [c.name for c in checks if not c.ok]
        print("self test passed" if ok else f"self test FAILED: {', '.join(failed)}")
    return ok, checks
