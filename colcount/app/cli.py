"""Command-line entry point: ``colcount``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from colcount.version import get_version


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="colcount", description="CFU counter software")
    parser.add_argument("--version", action="version", version=f"colcount {get_version()}")
    sub = parser.add_subparsers(dest="command")
    re = sub.add_parser("reindex", help="rebuild the database from the image and experiment files")
    re.add_argument("--data-root", type=Path, default=None, help="default: from settings")
    gui = sub.add_parser("gui", help="start the desktop app")
    gui.add_argument("--fullscreen", action="store_true", help="start in full screen")
    st = sub.add_parser("selftest", help="check settings, database, devices and analysis")
    st.add_argument("--data-root", type=Path, default=None, help="default: from settings")
    up = sub.add_parser("upgrade-db", help="migrate the database to the latest schema")
    up.add_argument("--data-root", type=Path, default=None, help="default: from settings")
    bk = sub.add_parser("backup-db", help="copy the database aside before an upgrade")
    bk.add_argument("--data-root", type=Path, default=None, help="default: from settings")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "reindex":
        return _reindex(args.data_root)
    if args.command == "gui":
        from colcount.ui.main_window import run_app

        return run_app(fullscreen=args.fullscreen)
    if args.command == "backup-db":
        return _backup_db(args.data_root)
    if args.command == "upgrade-db":
        return _upgrade_db(args.data_root)
    if args.command == "selftest":
        from colcount.app.selftest import run_selftest

        ok, _ = run_selftest(args.data_root)
        return 0 if ok else 1
    parser.print_help()
    return 0


def _backup_db(data_root: Path | None) -> int:
    """Copy the database to ``colcount.sqlite.pre-update`` and print the path.

    The update script calls this before migrating, so a rollback can put the
    database the old code expects back. Prints nothing when there is no
    database yet.
    """
    import shutil

    from colcount.app.settings import load_settings
    from colcount.data.db import DB_FILENAME

    root = data_root or load_settings().data_root
    path = root / DB_FILENAME
    if not path.exists():
        print("")
        return 0
    print(shutil.copy2(path, path.with_name(path.name + ".pre-update")))
    return 0


def _upgrade_db(data_root: Path | None) -> int:
    """Migrate in place (``colcount upgrade-db``): no data is rebuilt or moved."""
    from colcount.app.settings import load_settings
    from colcount.data.db import DB_FILENAME, upgrade

    root = data_root or load_settings().data_root
    path = root / DB_FILENAME
    upgrade(path)
    print(f"database at {path} is at the latest schema")
    return 0


def _reindex(data_root: Path | None) -> int:
    from colcount.app.logging_setup import setup_logging
    from colcount.app.settings import load_settings
    from colcount.data.store import DataStore

    root = data_root or load_settings().data_root
    setup_logging(root)
    store = DataStore.reindex(root)
    with store.session() as s:
        from sqlalchemy import func, select

        from colcount.data.models import Experiment, PlateImage

        n_exp = s.scalar(select(func.count()).select_from(Experiment))
        n_img = s.scalar(select(func.count()).select_from(PlateImage))
    store.close()
    print(f"reindexed {root}: {n_exp} experiments, {n_img} images")
    return 0


if __name__ == "__main__":
    sys.exit(main())
