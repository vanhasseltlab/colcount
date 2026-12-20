"""Logging: rotating file in the data root plus console (build plan 0.3).

Modules log through ``logging.getLogger(__name__)``; the format carries the
module name so every line says where it came from. The first line after
setup stamps the software version.
"""

from __future__ import annotations

import logging
import logging.handlers
import platform
from pathlib import Path

from colcount.app.settings import LoggingSettings
from colcount.version import get_version

LOG_FORMAT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"
_HANDLER_TAG = "_colcount_handler"


def log_dir(data_root: Path) -> Path:
    return data_root / "logs"


def setup_logging(
    data_root: Path,
    settings: LoggingSettings | None = None,
    console: bool = True,
) -> Path:
    """Configure the root logger; return the log file path.

    Calling it again replaces the handlers it installed before, so tests and
    a restarted UI do not duplicate lines.
    """
    settings = settings or LoggingSettings()
    directory = log_dir(data_root)
    directory.mkdir(parents=True, exist_ok=True)
    log_file = directory / "colcount.log"

    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_TAG, False):
            root.removeHandler(handler)
            handler.close()

    formatter = logging.Formatter(LOG_FORMAT)
    file_handler = logging.handlers.RotatingFileHandler(
        log_file,
        maxBytes=settings.max_bytes,
        backupCount=settings.backup_count,
        encoding="utf-8",
    )
    handlers: list[logging.Handler] = [file_handler]
    if console:
        handlers.append(logging.StreamHandler())
    for handler in handlers:
        handler.setFormatter(formatter)
        setattr(handler, _HANDLER_TAG, True)
        root.addHandler(handler)
    root.setLevel(settings.level)

    logging.getLogger("colcount").info(
        "colcount %s starting (Python %s, %s)",
        get_version(),
        platform.python_version(),
        platform.platform(),
    )
    return log_file
