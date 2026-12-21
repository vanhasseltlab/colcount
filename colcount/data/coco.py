"""COCO export of corrected plates (build plan 6.5).

Only plates that a person reviewed (latest plate count has a correction) are
exported: those are the ground truth for training a detector later (9.4).
Each colony becomes an annotation with a centre point (as a one-point
keypoint) and a box from its diameter. Points the operator added have no
measured size and get :data:`ADDED_BOX_PX`.

A plate whose count was overridden by a number (rather than by clicking
colonies) has no point-level truth; it is left out and listed in
``info.skipped``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import tifffile
from sqlalchemy import select

from colcount.data.models import Count, Experiment
from colcount.data.store import DataStore, iso, now_utc
from colcount.version import get_version

ADDED_BOX_PX = 20.0  # box side for a colony added by hand (no measured diameter)
MATCH_TOLERANCE_PX = 1.0  # removed points are stored rounded to 0.01 px


@dataclass(frozen=True)
class _Plate:
    image_path: Path
    file_name: str  # relative to the data root, forward slashes
    experiment: str
    seq: int
    count_id: int
    count_type: str
    reviewed_by: str


def final_points(
    colonies: Sequence[Sequence[float]],
    added: Sequence[Sequence[float]],
    removed: Sequence[Sequence[float]],
) -> list[tuple[float, float, float]]:
    """Automatic colonies minus the removed ones, plus the added ones (diameter 0)."""
    left = [(float(c[0]), float(c[1]), float(c[2])) for c in colonies]
    for r in removed:
        best = min(
            range(len(left)),
            key=lambda i: math.hypot(left[i][0] - r[0], left[i][1] - r[1]),
            default=None,
        )
        if best is not None and math.hypot(left[best][0] - r[0], left[best][1] - r[1]) <= (
            MATCH_TOLERANCE_PX
        ):
            left.pop(best)
    return left + [(float(a[0]), float(a[1]), 0.0) for a in added]


def coco_dataset(
    store: DataStore,
    experiment_db_ids: Sequence[int] | None = None,
    created: datetime | None = None,
) -> dict[str, Any]:
    plates: list[_Plate] = []
    skipped: list[str] = []
    corrections: dict[int, tuple[list[list[float]], list[list[float]]]] = {}
    with store.session() as s:
        q = select(Experiment).order_by(Experiment.id)
        if experiment_db_ids is not None:
            q = q.where(Experiment.id.in_(list(experiment_db_ids)))
        for exp in s.scalars(q):
            name = f"{exp.project.project_id}/{exp.experiment_id}"
            for spec in exp.plates:
                primaries = sorted(
                    (i for i in spec.images if i.primary), key=lambda i: (iso(i.captured_at), i.id)
                )
                if spec.status != "imaged" or not primaries:
                    continue
                img = primaries[-1]
                counts: list[Count] = [
                    c for c in img.counts if c.region in ("plate", "spots", spec.region)
                ]
                if not counts or not counts[-1].corrections:
                    continue
                c = counts[-1]
                corr = c.corrections[-1]
                if corr.override_count is not None:
                    skipped.append(f"{name} plate {spec.seq}: count overridden by number")
                    continue
                plates.append(
                    _Plate(store.root / img.path, img.path, name, spec.seq, c.id,
                           exp.count_type, corr.user)
                )  # fmt: skip
                corrections[c.id] = (list(corr.added_points), list(corr.removed_points))

    categories = [{"id": 1, "name": "colony", "supercategory": "CFU"},
                  {"id": 2, "name": "plaque", "supercategory": "PFU"}]  # fmt: skip
    images: list[dict[str, Any]] = []
    annotations: list[dict[str, Any]] = []
    for image_id, p in enumerate(plates, start=1):
        with tifffile.TiffFile(p.image_path) as tif:
            shape = tif.pages[0].shape
        height, width = int(shape[0]), int(shape[1])
        added, removed = corrections[p.count_id]
        points = final_points(store.colony_points(p.count_id), added, removed)
        images.append({"id": image_id, "file_name": p.file_name, "width": width,
                       "height": height, "experiment": p.experiment, "seq": p.seq,
                       "count": len(points), "reviewed_by": p.reviewed_by})  # fmt: skip
        cat = 2 if p.count_type.upper() == "PFU" else 1
        for x, y, d in points:
            side = d if d > 0 else ADDED_BOX_PX
            x0, y0 = max(0.0, x - side / 2), max(0.0, y - side / 2)
            w, h = min(side, width - x0), min(side, height - y0)
            annotations.append({
                "id": len(annotations) + 1,
                "image_id": image_id,
                "category_id": cat,
                "bbox": [round(x0, 2), round(y0, 2), round(w, 2), round(h, 2)],
                "area": round(math.pi * (side / 2) ** 2, 2),
                "iscrowd": 0,
                "keypoints": [round(x, 2), round(y, 2), 2],
                "num_keypoints": 1,
            })  # fmt: skip
    return {
        "info": {
            "description": "colcount corrected plates",
            "version": get_version(),
            "date_created": iso(created or now_utc()),
            "skipped": skipped,
        },
        "licenses": [],
        "images": images,
        "annotations": annotations,
        "categories": categories,
    }


def export_coco(
    store: DataStore,
    path: Path,
    experiment_db_ids: Sequence[int] | None = None,
    created: datetime | None = None,
) -> dict[str, Any]:
    data = coco_dataset(store, experiment_db_ids, created)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    store.log_event("export_coco", details={"file": path.name, "images": len(data["images"])})
    return data
