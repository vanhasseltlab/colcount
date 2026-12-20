"""Command-line entry point: ``colcount``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from colcount.version import get_version


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="colcount", description="CFU counter software")
    parser.add_argument("--version", action="version", version=f"colcount {get_version()}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
