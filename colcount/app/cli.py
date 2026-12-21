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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "reindex":
        return _reindex(args.data_root)
    if args.command == "gui":
        from colcount.ui.main_window import run_app

        return run_app(fullscreen=args.fullscreen)
    if args.command == "selftest":
        from colcount.app.selftest import run_selftest

        ok, _ = run_selftest(args.data_root)
        return 0 if ok else 1
    parser.print_help()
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
