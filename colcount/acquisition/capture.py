"""Capture sequence (build plan 5.3; multi-mode in 7.2).

For each mode: ``MODE ...`` (blocks until OK, including any flip), wait for the
LEDs to settle, configure exposure/gain, grab (and average), and finally
``MODE OFF``, also when something fails, so the lights never stay on.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import numpy as np
from numpy.typing import NDArray

from colcount.acquisition.profile import ImagingProfile, ModeSetting
from colcount.devices.camera import CameraInterface
from colcount.devices.controller import ControllerInterface

log = logging.getLogger(__name__)

LED_SETTLE_S = 0.1


@dataclass(frozen=True)
class Frame:
    setting: ModeSetting
    image: NDArray[np.uint16]
    captured_at: datetime
    duration_s: float


@dataclass(frozen=True)
class CaptureResult:
    frames: list[Frame]
    started_at: datetime
    duration_s: float
    timings: dict[str, float] = field(default_factory=dict)

    @property
    def primary(self) -> Frame:
        return self.frames[0]


class CaptureSequence:
    def __init__(
        self,
        camera: CameraInterface,
        controller: ControllerInterface,
        led_settle_s: float = LED_SETTLE_S,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.camera = camera
        self.controller = controller
        self.led_settle_s = led_settle_s
        self._sleep = sleep

    def run(self, profile: ImagingProfile) -> CaptureResult:
        started = datetime.now(UTC)
        t0 = time.perf_counter()
        frames: list[Frame] = []
        timings: dict[str, float] = {}
        try:
            for setting in profile.ordered():
                t_mode = time.perf_counter()
                self.controller.set_mode(setting.mode, setting.colours)
                self._sleep(self.led_settle_s)
                self.camera.configure(setting.exposure_us, setting.gain_db)
                t_grab = time.perf_counter()
                image = self._grab(setting.frames)
                frames.append(
                    Frame(setting, image, datetime.now(UTC), time.perf_counter() - t_grab)
                )
                timings[f"{setting.light}_mode_s"] = t_grab - t_mode
                timings[f"{setting.light}_grab_s"] = time.perf_counter() - t_grab
        finally:
            try:
                self.controller.set_mode("OFF")
            except Exception:
                log.exception("could not switch the lights off after capture")
        return CaptureResult(frames, started, time.perf_counter() - t0, timings)

    def _grab(self, n: int) -> NDArray[np.uint16]:
        if n == 1:
            return self.camera.grab()
        acc = self.camera.grab().astype(np.float32)
        for _ in range(n - 1):
            acc += self.camera.grab()
        return np.rint(acc / n).astype(np.uint16)
