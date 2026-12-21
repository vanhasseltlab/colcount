"""Crash logs: where an unhandled error ends up (build plan 10.2).

The UI runs full screen on a lab PC with no console, so a traceback printed
to stderr is lost. :func:`install_excepthook` writes every unhandled
exception to ``<data root>/logs/crash-<timestamp>.log`` alongside the
rotating log, points the operator at that file, and keeps the newest
:data:`KEEP_CRASH_LOGS` files.
"""

from __future__ import annotations

import logging
import platform
import sys
import threading
import traceback
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType

from colcount.app.logging_setup import log_dir
from colcount.version import get_version

log = logging.getLogger(__name__)

#: How many crash logs are kept; older ones are deleted when a new one lands.
KEEP_CRASH_LOGS = 20
CRASH_GLOB = "crash-*.log"


def crash_dir(data_root: Path) -> Path:
    """Crash logs live next to the rotating log, so one folder holds everything."""
    return log_dir(data_root)


def write_crash_log(
    data_root: Path,
    exc: BaseException,
    when: datetime | None = None,
    context: str = "",
) -> Path:
    """Write one crash log and return its path."""
    when = when or datetime.now(UTC)
    directory = crash_dir(data_root)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = when.strftime("%Y%m%dT%H%M%S_%f")
    path = directory / f"crash-{stamp}.log"
    n = 1
    while path.exists():  # two crashes in the same microsecond: still two files
        path = directory / f"crash-{stamp}-{n}.log"
        n += 1
    body = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    header = [
        f"colcount {get_version()}",
        f"time     {when.isoformat(timespec='seconds')}",
        f"python   {platform.python_version()}",
        f"platform {platform.platform()}",
    ]
    if context:
        header.append(f"context  {context}")
    path.write_text("\n".join(header) + "\n\n" + body, encoding="utf-8")
    prune_crash_logs(data_root)
    return path


def prune_crash_logs(data_root: Path, keep: int = KEEP_CRASH_LOGS) -> list[Path]:
    """Delete all but the newest ``keep`` crash logs; return what is left."""
    files = sorted(crash_dir(data_root).glob(CRASH_GLOB), reverse=True)
    for stale in files[keep:]:
        try:
            stale.unlink()
        except OSError:  # a file someone has open: leave it and carry on
            log.warning("could not delete old crash log %s", stale)
    return files[:keep]


def install_excepthook(
    data_root: Path,
    show: object = None,
    hook: object = None,
) -> None:
    """Send unhandled exceptions to a crash log, then to ``show(path, exc)``.

    ``show`` is the UI's message box; without it the path goes to stderr.
    The previous hook still runs, so a console session keeps its traceback.
    """
    previous = sys.excepthook if hook is None else hook

    def handle(
        kind: type[BaseException],
        exc: BaseException,
        tb: TracebackType | None,
    ) -> None:
        if issubclass(kind, KeyboardInterrupt):
            previous(kind, exc, tb)  # type: ignore[operator]
            return
        try:
            path = write_crash_log(data_root, exc)
        except Exception:  # the crash log must never hide the crash
            log.exception("writing the crash log failed")
            path = crash_dir(data_root)
        log.critical("unhandled %s; crash log at %s", kind.__name__, path, exc_info=exc)
        if show is not None:
            try:
                show(path, exc)  # type: ignore[operator]
            except Exception:
                log.exception("showing the crash message failed")
        else:
            print(f"colcount crashed; details in {path}", file=sys.stderr)
        previous(kind, exc, tb)  # type: ignore[operator]

    def handle_thread(args: threading.ExceptHookArgs) -> None:
        """A crash in the run or preview thread must leave a log too."""
        if args.exc_value is None:
            return
        handle(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = handle
    threading.excepthook = handle_thread
