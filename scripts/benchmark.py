"""Run the counting benchmark and print a Markdown table.

    uv run python scripts/benchmark.py                 # synthetic suite
    uv run python scripts/benchmark.py --mode DF       # synthetic darkfield
    uv run python scripts/benchmark.py --folder D:/bench/real-2027-01   # real plates

The real folder needs manual_counts.csv (file,manual_count). Paste the output
into docs/benchmarks.md after each analysis change.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from colcount.analysis import benchmark


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--folder", type=Path, help="folder with images and manual_counts.csv")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--mode", default="BL", choices=["BL", "DF", "TOP"], help="light mode")
    args = parser.parse_args()
    if args.folder:
        results = benchmark.run(benchmark.folder_cases(args.folder))
        title = f"Real plates: {args.folder.name}"
    else:
        results = benchmark.run(benchmark.synthetic_cases(seed=args.seed, mode=args.mode))
        title = f"Synthetic suite, {args.mode}"
    print(benchmark.summary_markdown(results, title))


if __name__ == "__main__":
    main()
