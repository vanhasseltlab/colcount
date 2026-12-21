"""Review queue (build plan 6.2): which plates a person looks at again.

A queue is built from :class:`ReviewItem` rows (one per imaged plate: its
latest primary image and latest plate count) and a :class:`ReviewFilter`.
The random sample is reproducible: each plate gets a fixed rank from a hash
of its project, experiment and sequence number, and the lowest ranks of each
experiment are taken. The same fraction always gives the same plates, and a
larger fraction gives a superset.
"""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from sqlalchemy import select

from colcount.data.models import Count, Experiment, PlateSpec
from colcount.data.store import DataStore, iso

ReviewMode = Literal["flagged", "sample", "all"]


@dataclass(frozen=True)
class ReviewItem:
    count_id: int
    image_id: int
    experiment_db_id: int
    project_id: str
    experiment_id: str
    seq: int
    label: str  # drug / concentration / time / dilution / replicate, for the screen
    image_file: str  # relative to the data root
    captured_at: datetime
    auto_count: int
    flags: tuple[str, ...]
    corrected_count: int | None  # latest correction (override wins), None if not reviewed
    reviewed_by: str

    @property
    def reviewed(self) -> bool:
        return self.corrected_count is not None

    @property
    def final_count(self) -> int:
        return self.auto_count if self.corrected_count is None else self.corrected_count


@dataclass(frozen=True)
class ReviewFilter:
    mode: ReviewMode = "flagged"
    sample_fraction: float = 0.1  # for mode "sample"
    experiment_db_id: int | None = None
    date_from: datetime | None = None  # captured at or after
    date_to: datetime | None = None  # captured before
    unreviewed_only: bool = True

    def __post_init__(self) -> None:
        if not 0.0 <= self.sample_fraction <= 1.0:
            raise ValueError("sample_fraction must be between 0 and 1")


def _aware(t: datetime) -> datetime:
    """SQLite gives naive datetimes back; they are stored in UTC."""
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def plate_label(spec: PlateSpec) -> str:
    return (
        f"{spec.drug} {spec.concentration:g} · T{spec.time_point_h:g} h · "
        f"10^-{spec.dilution_exp} · R{spec.replicate_id}"
    )


def review_items(store: DataStore, experiment_db_id: int | None = None) -> list[ReviewItem]:
    """One item per imaged plate with a plate count, in experiment and sequence order."""
    items: list[ReviewItem] = []
    with store.session() as s:
        q = select(Experiment).order_by(Experiment.id)
        if experiment_db_id is not None:
            q = q.where(Experiment.id == experiment_db_id)
        for exp in s.scalars(q):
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
                if not counts:
                    continue
                c = counts[-1]
                corr = c.corrections[-1] if c.corrections else None
                corrected = None
                if corr is not None:
                    corrected = (
                        corr.override_count
                        if corr.override_count is not None
                        else corr.corrected_count
                    )
                items.append(
                    ReviewItem(
                        count_id=c.id,
                        image_id=img.id,
                        experiment_db_id=exp.id,
                        project_id=exp.project.project_id,
                        experiment_id=exp.experiment_id,
                        seq=spec.seq,
                        label=plate_label(spec),
                        image_file=img.path,
                        captured_at=_aware(img.captured_at),
                        auto_count=c.auto_count,
                        flags=tuple(c.flags),
                        corrected_count=corrected,
                        reviewed_by=corr.user if corr else "",
                    )
                )
    return items


def sample_rank(project_id: str, experiment_id: str, seq: int) -> float:
    """Fixed pseudo-random rank in [0, 1) of a plate, the same on every machine."""
    digest = hashlib.sha256(f"{project_id}/{experiment_id}/{seq}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def sample(items: Iterable[ReviewItem], fraction: float) -> list[ReviewItem]:
    """The reproducible random sample: ``ceil(fraction * n)`` plates per experiment."""
    by_exp: dict[int, list[ReviewItem]] = defaultdict(list)
    for it in items:
        by_exp[it.experiment_db_id].append(it)
    chosen: set[int] = set()
    for group in by_exp.values():
        k = math.ceil(fraction * len(group) - 1e-9)
        ranked = sorted(group, key=lambda i: sample_rank(i.project_id, i.experiment_id, i.seq))
        chosen.update(i.count_id for i in ranked[:k])
    return [i for i in items_in_order(by_exp) if i.count_id in chosen]


def items_in_order(by_exp: dict[int, list[ReviewItem]]) -> list[ReviewItem]:
    return [i for k in sorted(by_exp) for i in sorted(by_exp[k], key=lambda i: i.seq)]


def select_items(items: Sequence[ReviewItem], f: ReviewFilter) -> list[ReviewItem]:
    """Apply a filter. Sampling is taken over all plates of the experiment, before
    the date and reviewed filters, so the sample does not change as plates are reviewed.
    """
    pool = [i for i in items if f.experiment_db_id in (None, i.experiment_db_id)]
    if f.mode == "flagged":
        pool = [i for i in pool if i.flags]
    elif f.mode == "sample":
        pool = sample(pool, f.sample_fraction)
    if f.date_from is not None:
        pool = [i for i in pool if i.captured_at >= f.date_from]
    if f.date_to is not None:
        pool = [i for i in pool if i.captured_at < f.date_to]
    if f.unreviewed_only:
        pool = [i for i in pool if not i.reviewed]
    return pool


class ReviewQueue:
    """Walks through the selected plates; ``refresh()`` after a correction is saved."""

    def __init__(self, store: DataStore, f: ReviewFilter | None = None) -> None:
        self.store = store
        self.filter = f or ReviewFilter()
        self.items: list[ReviewItem] = []
        self.position = 0
        self.refresh()

    def refresh(self) -> None:
        current = self.current
        items = review_items(self.store, self.filter.experiment_db_id)
        self.items = select_items(items, self.filter)
        self.position = 0
        if current is not None:
            for n, it in enumerate(self.items):
                if (it.experiment_db_id, it.seq) >= (current.experiment_db_id, current.seq):
                    self.position = n
                    break
            else:
                self.position = len(self.items)

    def set_filter(self, f: ReviewFilter) -> None:
        self.filter = f
        self.items, self.position = [], 0
        self.refresh()

    @property
    def current(self) -> ReviewItem | None:
        return self.items[self.position] if 0 <= self.position < len(self.items) else None

    def next(self) -> ReviewItem | None:
        self.position = min(self.position + 1, len(self.items))
        return self.current

    def previous(self) -> ReviewItem | None:
        self.position = max(self.position - 1, 0)
        return self.current

    def image_path(self, item: ReviewItem) -> Path:
        return self.store.root / item.image_file

    def __len__(self) -> int:
        return len(self.items)
