"""Status model of the Home screen (build plan 5.8 and 10.3).

Everything the Home screen shows, computed without Qt: device status,
calibration age, free disk space, recent experiments, runs that can be
resumed and the age of the last external backup. Each item carries a
level (``ok``, ``warn`` or ``error``) that the screen turns into a colour.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from sqlalchemy import select

from colcount.app.run_controller import RUN_STATE_FILE
from colcount.data.models import Experiment
from colcount.data.store import DataStore, now_utc, parse_iso
from colcount.devices.manager import Devices

Level = Literal["ok", "warn", "error"]
BACKUP_MARKER = ".last_backup"

CALIBRATION_WARN_DAYS = 7.0
BACKUP_WARN_DAYS = 7.0
DISK_WARN_GB = 50.0  # about 4000 backlight images
DISK_ERROR_GB = 5.0


@dataclass(frozen=True)
class StatusItem:
    name: str
    text: str
    level: Level = "ok"


@dataclass(frozen=True)
class RecentExperiment:
    experiment_db_id: int
    project_id: str
    experiment_id: str
    operator: str
    status: str
    created: datetime
    n_plates: int
    n_done: int  # imaged or skipped
    resumable: bool

    @property
    def title(self) -> str:
        return f"{self.project_id} {self.experiment_id} ({self.operator})"


@dataclass(frozen=True)
class HomeStatus:
    items: list[StatusItem]
    recent: list[RecentExperiment] = field(default_factory=list)
    banner: str | None = None

    @property
    def resumable(self) -> list[RecentExperiment]:
        return [r for r in self.recent if r.resumable]

    def item(self, name: str) -> StatusItem:
        return next(i for i in self.items if i.name == name)


def _age_text(days: float) -> str:
    if days < 1 / 24:
        return "just now"
    if days < 1:
        return f"{days * 24:.0f} h ago"
    return f"{days:.0f} days ago" if days >= 2 else "1 day ago"


def backup_time(data_root: Path) -> datetime | None:
    """Time of the last external backup: the marker's content (ISO time) or its mtime."""
    marker = data_root / BACKUP_MARKER
    if not marker.exists():
        return None
    text = marker.read_text("utf-8", errors="replace").strip().splitlines()
    if text:
        try:
            t = parse_iso(text[0].strip())
            return t if t.tzinfo else t.replace(tzinfo=UTC)
        except ValueError:
            pass
    return datetime.fromtimestamp(marker.stat().st_mtime, tz=UTC)


def device_items(devices: Devices | None) -> list[StatusItem]:
    if devices is None:
        return [StatusItem("camera", "not connected", "error"),
                StatusItem("controller", "not connected", "error")]  # fmt: skip
    cam = "simulated" if devices.camera_simulated else "connected"
    ctrl = "simulated" if devices.controller_simulated else "connected"
    return [
        StatusItem("camera", cam, "warn" if devices.camera_simulated else "ok"),
        StatusItem("controller", ctrl, "warn" if devices.controller_simulated else "ok"),
    ]


def recent_experiments(store: DataStore, limit: int = 10) -> list[RecentExperiment]:
    out: list[RecentExperiment] = []
    with store.session() as s:
        q = select(Experiment).order_by(Experiment.created.desc(), Experiment.id.desc())
        for exp in s.scalars(q.limit(limit)):
            n_done = sum(1 for p in exp.plates if p.status in ("imaged", "skipped"))
            has_state = (store.experiment_dir(exp) / RUN_STATE_FILE).exists()
            out.append(
                RecentExperiment(
                    exp.id, exp.project.project_id, exp.experiment_id, exp.operator, exp.status,
                    exp.created if exp.created.tzinfo else exp.created.replace(tzinfo=UTC),
                    len(exp.plates), n_done,
                    resumable=has_state and exp.status != "done" and n_done < len(exp.plates),
                )
            )  # fmt: skip
    return out


def home_status(
    store: DataStore,
    devices: Devices | None,
    now: datetime | None = None,
    disk_usage: Callable[[Path], tuple[int, int, int]] = shutil.disk_usage,
) -> HomeStatus:
    now = now or now_utc()
    items = device_items(devices)

    cal = store.latest_calibration()
    if cal is None:
        items.append(StatusItem("calibration", "never calibrated", "error"))
    else:
        days = (now - cal.created).total_seconds() / 86400
        level: Level = "warn" if days > CALIBRATION_WARN_DAYS else "ok"
        items.append(StatusItem("calibration", f"calibrated {_age_text(days)}", level))

    free_gb = disk_usage(store.root)[2] / 1e9
    level = "error" if free_gb < DISK_ERROR_GB else "warn" if free_gb < DISK_WARN_GB else "ok"
    items.append(StatusItem("disk", f"{free_gb:.0f} GB free", level))

    t = backup_time(store.root)
    if t is None:
        items.append(StatusItem("backup", "no backup marker", "warn"))
    else:
        days = (now - t).total_seconds() / 86400
        level = "warn" if days > BACKUP_WARN_DAYS else "ok"
        items.append(StatusItem("backup", f"last backup {_age_text(days)}", level))

    return HomeStatus(items, recent_experiments(store), devices.banner if devices else None)
