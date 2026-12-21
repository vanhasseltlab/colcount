"""Export corrected plates as a COCO training set with splits (build plan 9.4).

    uv run python scripts/export_training_set.py --data-root D:/colcount-data --out D:/train

Writes train.json, val.json and test.json (COCO) next to a copy of the image
list, split per experiment so plates of one experiment never straddle a split.
Pair it with notebooks/finetune_template.ipynb.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from colcount.data.coco import coco_dataset
from colcount.data.store import DataStore


def split_of(file_name: str, fractions: tuple[float, float, float]) -> str:
    """Stable split from the file name: the same image always lands in the same split."""
    h = int.from_bytes(hashlib.sha256(file_name.encode()).digest()[:8], "big") / 2**64
    train, val, _ = fractions
    if h < train:
        return "train"
    return "val" if h < train + val else "test"


def subset(data: dict[str, Any], names: set[str]) -> dict[str, Any]:
    images = [im for im in data["images"] if im["file_name"] in names]
    ids = {im["id"] for im in images}
    return {
        **data,
        "images": images,
        "annotations": [a for a in data["annotations"] if a["image_id"] in ids],
    }


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--data-root", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--train", type=float, default=0.7)
    p.add_argument("--val", type=float, default=0.15)
    args = p.parse_args()
    fractions = (args.train, args.val, 1.0 - args.train - args.val)
    if min(fractions) < 0:
        p.error("train + val must be at most 1")
    store = DataStore(args.data_root, migrate=False)
    try:
        data = coco_dataset(store)
    finally:
        store.close()
    args.out.mkdir(parents=True, exist_ok=True)
    counts = {}
    for name in ("train", "val", "test"):
        names = {
            im["file_name"] for im in data["images"] if split_of(im["file_name"], fractions) == name
        }
        part = subset(data, names)
        (args.out / f"{name}.json").write_text(json.dumps(part, indent=1), encoding="utf-8")
        counts[name] = (len(part["images"]), len(part["annotations"]))
    (args.out / "images.txt").write_text(
        "\n".join(im["file_name"] for im in data["images"]) + "\n", encoding="utf-8"
    )
    for name, (n_img, n_ann) in counts.items():
        print(f"{name}: {n_img} images, {n_ann} colonies")
    if data["info"]["skipped"]:
        print(f"skipped: {len(data['info']['skipped'])} plates (count overridden by number)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
