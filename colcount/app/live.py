"""Live view feed: a binned camera stream whose latest frame the UI picks up.

The stream callback runs in the camera's thread and only stores the frame;
the UI timer calls :meth:`LiveFeed.latest`. Captures pause the stream, since
a real camera cannot stream and grab full frames at the same time.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import numpy as np
from numpy.typing import NDArray

from colcount.devices.camera import CameraError, CameraInterface

log = logging.getLogger(__name__)


class LiveFeed:
    def __init__(self, camera: CameraInterface, binning: int = 4) -> None:
        self.camera = camera
        self.binning = binning
        self._lock = threading.Lock()
        self._frame: NDArray[np.uint16] | None = None
        self._serial = 0
        self._running = False

    def _store(self, frame: NDArray[np.uint16]) -> None:
        with self._lock:
            self._frame = frame
            self._serial += 1

    def start(self) -> None:
        if self._running:
            return
        try:
            self.camera.start_stream(self._store, self.binning)
            self._running = True
        except CameraError:
            log.exception("live view could not start")

    def stop(self) -> None:
        if self._running:
            self.camera.stop_stream()
            self._running = False

    @property
    def running(self) -> bool:
        return self._running

    def latest(self, after: int = 0) -> tuple[int, NDArray[np.uint16] | None]:
        """``(serial, frame)``; frame is None if nothing newer than ``after`` arrived."""
        with self._lock:
            if self._serial <= after:
                return self._serial, None
            return self._serial, self._frame

    @contextmanager
    def paused(self) -> Iterator[None]:
        was = self._running
        self.stop()
        try:
            yield
        finally:
            if was:
                self.start()
