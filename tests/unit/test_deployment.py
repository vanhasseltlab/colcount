"""Build plan 10: self test, crash logs, update script, launcher and manual."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from colcount.app.crash import KEEP_CRASH_LOGS, crash_dir, install_excepthook, write_crash_log
from colcount.app.selftest import Check, paths_info, run_selftest

ROOT = Path(__file__).resolve().parent.parent.parent
DOCS = ROOT / "docs"
SCRIPTS = ROOT / "scripts"


# ------------------------------------------------------------- 10.1 update
def test_update_script_does_the_four_steps() -> None:
    text = (SCRIPTS / "update.ps1").read_text(encoding="utf-8")
    for step in (
        'Run "git" @("fetch"',
        'Run "uv" @("sync"',
        'Run "uv" @("run", "colcount", "upgrade-db")',
        'Run "uv" @("run", "colcount", "selftest")',
    ):
        assert step in text, f"update.ps1 no longer runs {step}"
    assert "git reset --hard $before" in text  # rolls back on failure


def test_selftest_reports_every_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLCOUNT_SETTINGS", str(tmp_path / "missing.toml"))
    ok, checks = run_selftest(tmp_path / "data", echo=False)
    names = [c.name for c in checks]
    assert names == ["settings", "data root", "database", "devices", "analysis"]
    assert ok, [c.line() for c in checks if not c.ok]
    assert all(c.seconds >= 0 for c in checks)


def test_selftest_reports_a_failure_instead_of_raising(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("not a folder", encoding="utf-8")
    ok, checks = run_selftest(blocked, echo=False)
    assert not ok
    failed = [c for c in checks if not c.ok]
    assert failed and "data root" in [c.name for c in failed]
    assert "FAIL" in Check("x", False, "y").line()


# ------------------------------------------------------- 10.2 crash logs
def test_crash_log_is_written_and_pruned(tmp_path: Path) -> None:
    try:
        raise ValueError("the drawer fell off")
    except ValueError as exc:
        path = write_crash_log(tmp_path, exc, context="run screen")
    text = path.read_text(encoding="utf-8")
    assert path.parent == crash_dir(tmp_path)
    assert "the drawer fell off" in text and "run screen" in text
    assert "colcount" in text.splitlines()[0]

    for i in range(KEEP_CRASH_LOGS + 5):
        (crash_dir(tmp_path) / f"crash-2020010{i % 10}T00000{i % 10}-{i:04x}.log").touch()
    left = len(list(crash_dir(tmp_path).glob("crash-*.log")))
    write_crash_log(tmp_path, ValueError("again"))
    assert left > KEEP_CRASH_LOGS
    assert len(list(crash_dir(tmp_path).glob("crash-*.log"))) == KEEP_CRASH_LOGS


def test_excepthook_writes_a_log_and_tells_the_screen(tmp_path: Path) -> None:
    seen: list[tuple[Path, BaseException]] = []
    previous: list[object] = []
    install_excepthook(
        tmp_path, show=lambda p, e: seen.append((p, e)), hook=lambda *a: previous.append(a)
    )
    import sys

    exc = RuntimeError("camera gone")
    try:
        raise exc
    except RuntimeError:
        sys.excepthook(RuntimeError, exc, exc.__traceback__)
    assert seen and seen[0][1] is exc and seen[0][0].exists()
    assert previous, "the previous hook must still run"
    sys.excepthook = sys.__excepthook__


def test_paths_info_names_the_crash_log_folder() -> None:
    names = {name for name, _ in paths_info()}
    assert names == {"Data root", "Settings", "Log file", "Crash logs"}


def test_launcher_starts_full_screen() -> None:
    text = (SCRIPTS / "colcount.cmd").read_text(encoding="utf-8")
    assert "colcount gui --fullscreen" in text
    shortcut = (SCRIPTS / "install_shortcut.ps1").read_text(encoding="utf-8")
    assert "colcount.cmd" in shortcut and "update.ps1" in shortcut


# ---------------------------------------------------------- 10.4 manual
def test_manual_images_all_exist() -> None:
    text = (DOCS / "manual.md").read_text(encoding="utf-8")
    for rel in re.findall(r"!\[[^]]*]\(([^)]+)\)", text):
        assert (DOCS / rel).exists(), f"the manual points at a missing image: {rel}"


def test_manual_explains_every_flag() -> None:
    from colcount.analysis.qc import FLAG_ORDER

    text = (DOCS / "manual.md").read_text(encoding="utf-8")
    for flag in FLAG_ORDER:
        assert f"`{flag}`" in text, f"the manual does not explain the {flag} flag"


def test_manual_covers_the_screens() -> None:
    from scripts.make_screenshots import SCREENS

    text = (DOCS / "manual.md").read_text(encoding="utf-8")
    for name in SCREENS:
        assert f"images/{name}.png" in text, f"the manual shows no {name} screen"


def test_update_script_migrates_without_rebuilding(tmp_path: Path) -> None:
    """reindex rebuilds the database from files: not something an update does."""
    text = (SCRIPTS / "update.ps1").read_text(encoding="utf-8")
    assert 'Run "uv" @("run", "colcount", "upgrade-db")' in text
    assert '"colcount", "reindex"' not in text
    assert "colcount backup-db" in text  # the database is copied aside first
    assert "git reset --hard $before" in text  # and the branch stays a branch
    assert 'if ($Branch -eq "HEAD")' in text


def test_backup_and_upgrade_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from colcount.app.cli import main
    from colcount.data.db import DB_FILENAME

    assert main(["backup-db", "--data-root", str(tmp_path)]) == 0
    assert capsys.readouterr().out.strip() == ""  # no database yet
    assert main(["upgrade-db", "--data-root", str(tmp_path)]) == 0
    assert (tmp_path / DB_FILENAME).exists()
    capsys.readouterr()
    assert main(["backup-db", "--data-root", str(tmp_path)]) == 0
    copy = Path(capsys.readouterr().out.strip())
    assert copy.exists() and copy.name.endswith(".pre-update")
    assert copy.read_bytes() == (tmp_path / DB_FILENAME).read_bytes()


def test_selftest_reports_broken_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bad = tmp_path / "settings.toml"
    bad.write_text("this is not toml = = =", encoding="utf-8")
    monkeypatch.setenv("COLCOUNT_SETTINGS", str(bad))
    ok, checks = run_selftest(echo=False)
    assert not ok
    assert checks[0].name == "settings" and not checks[0].ok
    assert all("skipped" in c.detail for c in checks[1:])


def test_selftest_uses_the_devices_it_is_given(tmp_path: Path) -> None:
    """The Service screen passes the app's devices instead of opening more."""
    from colcount.devices.manager import Devices
    from colcount.devices.sim_camera import SimCamera
    from colcount.devices.sim_controller import SimController

    ctrl = SimController(flip_time_scale=0.0)
    cam = SimCamera(light_mode=lambda: ctrl.light_mode, simulate_timing=False)
    ctrl.open()
    cam.open()
    devices = Devices(cam, ctrl, True, True)
    ok, checks = run_selftest(tmp_path, echo=False, devices=devices)
    assert ok, [c.line() for c in checks if not c.ok]
    assert cam.is_open  # the self test did not close the app's camera
    devices.close()


def test_two_crashes_in_the_same_second_keep_both_logs(tmp_path: Path) -> None:
    first = write_crash_log(tmp_path, ValueError("one"))
    second = write_crash_log(tmp_path, ValueError("two"))
    assert first != second
    assert "one" in first.read_text(encoding="utf-8")
    assert "two" in second.read_text(encoding="utf-8")


def test_thread_crashes_are_logged_too(tmp_path: Path) -> None:
    import threading

    seen: list[Path] = []
    install_excepthook(tmp_path, show=lambda p, _e: seen.append(p), hook=lambda *a: None)
    try:
        thread = threading.Thread(target=lambda: 1 / 0)
        thread.start()
        thread.join()
        assert seen and seen[0].exists()
        assert "ZeroDivisionError" in seen[0].read_text(encoding="utf-8")
    finally:
        import sys

        sys.excepthook = sys.__excepthook__
        threading.excepthook = threading.__excepthook__
