"""Everything the screens share: settings, store, devices, operator, worker, live feed."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from colcount.app.live import LiveFeed
from colcount.app.settings import Settings
from colcount.app.worker import AnalysisWorker
from colcount.calibration.record import CalibrationRecord
from colcount.data.store import DataStore
from colcount.devices.manager import Devices, discover

log = logging.getLogger(__name__)


@dataclass
class AppContext:
    settings: Settings
    store: DataStore
    devices: Devices
    operator: str = ""
    analysis_processes: int = 1  # 0: analyse inline (tests)
    _worker: AnalysisWorker | None = field(default=None, repr=False)
    _live: LiveFeed | None = field(default=None, repr=False)

    @classmethod
    def create(cls, settings: Settings, devices: Devices | None = None) -> AppContext:
        store = DataStore(settings.data_root)
        if devices is None:
            devices = discover(settings.devices)
        users = store.list_users()
        return cls(settings, store, devices, operator=users[0] if users else "")

    @property
    def device_id(self) -> str:
        try:
            return self.devices.camera.info().serial
        except Exception:
            return "unknown"

    @property
    def worker(self) -> AnalysisWorker | None:
        if self.analysis_processes <= 0:
            return None
        if self._worker is None:
            self._worker = AnalysisWorker(self.analysis_processes)
        return self._worker

    @property
    def live(self) -> LiveFeed:
        if self._live is None:
            self._live = LiveFeed(self.devices.camera)
        return self._live

    def calibration(self) -> CalibrationRecord | None:
        return self.store.latest_calibration()

    def close(self) -> None:
        if self._live is not None:
            self._live.stop()
        if self._worker is not None:
            self._worker.close()
        self.devices.close()
        self.store.close()
