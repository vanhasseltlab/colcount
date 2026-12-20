import logging
from pathlib import Path

from colcount.app.logging_setup import setup_logging
from colcount.version import get_version


def test_log_file_in_data_root_with_version_and_module(tmp_path: Path) -> None:
    log_file = setup_logging(tmp_path, console=False)
    try:
        logging.getLogger("colcount.devices.sim").info("hello from a module")
        for h in logging.getLogger().handlers:
            h.flush()
        assert log_file == tmp_path / "logs" / "colcount.log"
        text = log_file.read_text(encoding="utf-8")
        assert f"colcount {get_version()} starting" in text
        assert "[colcount.devices.sim] hello from a module" in text
    finally:
        _remove_handlers()


def test_setup_twice_does_not_duplicate(tmp_path: Path) -> None:
    setup_logging(tmp_path, console=False)
    log_file = setup_logging(tmp_path, console=False)
    try:
        logging.getLogger("colcount.x").warning("once")
        for h in logging.getLogger().handlers:
            h.flush()
        assert log_file.read_text(encoding="utf-8").count("once") == 1
    finally:
        _remove_handlers()


def _remove_handlers() -> None:
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_colcount_handler", False):
            root.removeHandler(h)
            h.close()
