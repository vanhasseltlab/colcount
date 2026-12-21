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
        'Run "uv" @("run", "colcount", "reindex")',
        'Run "uv" @("run", "colcount", "selftest")',
    ):
        assert step in text, f"update.ps1 no longer runs {step}"
    assert "git checkout --force $before" in text  # rolls back on failure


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
