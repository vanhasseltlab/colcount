"""Simulated camera (build plan 1.1).

Returns synthetic 4024 x 3036 12-bit frames from :mod:`colcount.devices.synth`
or from images you hand it (e.g. stored TIFFs). Exposure and gain scale the
intensity linearly (doubling the exposure doubles the mean, until saturation).
Linked to a controller through ``light_mode``, frames follow the light: with
the lights off the frame is dark, and in BL/DF/TOP the scene for that mode is
used.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import replace

import numpy as np
from numpy.typing import NDArray

from colcount.devices import synth
from colcount.devices.camera import (
    CameraError,
    CameraInfo,
    CameraInterface,
    Frame,
    Roi,
    StreamCallback,
    bin_frame,
)

log = logging.getLogger(__name__)

#: Exposure at which a synthetic scene maps 1:1 to counts (scene 1.0 = full scale).
REFERENCE_EXPOSURE_US = 20_000.0
MIN_EXPOSURE_US = 20.0
MAX_EXPOSURE_US = 1_000_000.0
MAX_GAIN_DB = 24.0

SceneSource = Callable[[str], NDArray[np.float32]]


class SimCamera(CameraInterface):
    """Synthetic camera. Thread-safe for one grabbing thread plus one stream."""

    def __init__(
        self,
        plate: synth.PlateSpec | None = None,
        light_mode: Callable[[], str] | None = None,
        serial: str = "SIM0001",
        noise: bool = True,
        seed: int = 0,
        simulate_timing: bool = True,
        max_stream_fps: float = 15.0,
    ) -> None:
        self._serial = serial
        self._light_mode = light_mode
        self._noise = noise
        self._rng = np.random.default_rng(seed)
        self._simulate_timing = simulate_timing
        self._max_stream_fps = max_stream_fps
        self._open = False
        self._exposure_us = 10_000.0
        self._gain_db = 0.0
        self._roi: Roi | None = None
        self._lock = threading.Lock()
        self._scenes: dict[str, NDArray[np.float32]] = {}
        self._fixed: NDArray[np.float32] | None = None
        self._plate = plate or synth.PlateSpec()
        self.truth: synth.GroundTruth | None = None
        self._stream_thread: threading.Thread | None = None
        self._stream_stop = threading.Event()
        self.frames_grabbed = 0

    # ---------------------------------------------------------------- scene
    def set_plate(self, plate: synth.PlateSpec) -> None:
        """Show a new synthetic plate (for every light mode)."""
        with self._lock:
            self._plate = plate
            self._scenes.clear()
            self._fixed = None
            self.truth = None

    def set_image(self, image: NDArray[np.uint16] | NDArray[np.float32]) -> None:
        """Show a fixed image instead of a synthetic plate (e.g. a stored TIFF).

        A uint16 image is taken as 12-bit counts at the reference exposure.
        """
        if image.ndim != 2:
            raise ValueError("image must be 2-D")
        scene = image.astype(np.float32)
        if image.dtype == np.uint16:
            scene /= synth.FULL_SCALE
        with self._lock:
            self._fixed = scene
            self._scenes.clear()
            self.truth = None

    def _current_mode(self) -> str:
        if self._light_mode is None:
            return "BL"
        words = self._light_mode().split()
        mode = words[0] if words else "OFF"
        return mode if mode in synth.MODE_LEVELS else "OFF"

    def _scene(self, mode: str) -> NDArray[np.float32]:
        if self._fixed is not None:
            return self._fixed if mode != "OFF" else np.zeros_like(self._fixed)
        if mode not in self._scenes:
            spec = replace(self._plate, mode=mode)  # type: ignore[arg-type]
            scene, truth = synth.generate_scene(spec)
            self._scenes[mode] = scene
            if self.truth is None or mode != "OFF":
                self.truth = truth
        return self._scenes[mode]

    # ------------------------------------------------------------ interface
    def open(self) -> None:
        self._open = True
        log.info("SimCamera %s opened", self._serial)

    def close(self) -> None:
        self.stop_stream()
        self._open = False
        log.info("SimCamera %s closed", self._serial)

    @property
    def is_open(self) -> bool:
        return self._open

    def _require_open(self) -> None:
        if not self._open:
            raise CameraError("camera is not open")

    def configure(self, exposure_us: float, gain_db: float, roi: Roi | None = None) -> None:
        self._require_open()
        if not MIN_EXPOSURE_US <= exposure_us <= MAX_EXPOSURE_US:
            raise CameraError(
                f"exposure {exposure_us} µs outside {MIN_EXPOSURE_US} to {MAX_EXPOSURE_US}"
            )
        if not 0.0 <= gain_db <= MAX_GAIN_DB:
            raise CameraError(f"gain {gain_db} dB outside 0 to {MAX_GAIN_DB}")
        rows, cols = synth.IMAGE_SHAPE
        if roi is not None and (
            roi.x < 0
            or roi.y < 0
            or roi.x + roi.width > cols
            or roi.y + roi.height > rows
            or roi.width <= 0
            or roi.height <= 0
        ):
            raise CameraError(f"ROI {roi} outside the {cols} x {rows} sensor")
        with self._lock:
            self._exposure_us = exposure_us
            self._gain_db = gain_db
            self._roi = roi

    @property
    def exposure_us(self) -> float:
        return self._exposure_us

    @property
    def gain_db(self) -> float:
        return self._gain_db

    def _gain_factor(self) -> float:
        return (self._exposure_us / REFERENCE_EXPOSURE_US) * 10 ** (self._gain_db / 20.0)

    def _render(self, binning: int) -> Frame:
        with self._lock:
            scene = self._scene(self._current_mode())
            if self._roi is not None:
                r = self._roi
                scene = scene[r.y : r.y + r.height, r.x : r.x + r.width]
            if binning > 1:
                rows = scene.shape[0] // binning * binning
                cols = scene.shape[1] // binning * binning
                scene = (
                    scene[:rows, :cols]
                    .reshape(rows // binning, binning, cols // binning, binning)
                    .mean(axis=(1, 3), dtype=np.float32)
                )
            rng = self._rng if self._noise else None
            # Binning averages binning² pixels: noise drops accordingly.
            cpe = self._plate.counts_per_electron / (binning * binning)
            return synth.expose(
                scene, self._gain_factor(), rng, self._plate.read_noise / binning, cpe
            )

    def grab(self) -> Frame:
        self._require_open()
        start = time.perf_counter()
        frame = self._render(1)
        if self._simulate_timing:
            remaining = self._exposure_us / 1e6 - (time.perf_counter() - start)
            if remaining > 0:
                time.sleep(remaining)
        self.frames_grabbed += 1
        return frame

    def start_stream(self, callback: StreamCallback, binning: int = 4) -> None:
        self._require_open()
        if binning not in (1, 2, 4):
            raise CameraError("binning must be 1, 2 or 4")
        self.stop_stream()
        self._stream_stop.clear()

        def run() -> None:
            period = 1.0 / self._max_stream_fps
            while not self._stream_stop.is_set():
                t0 = time.perf_counter()
                try:
                    callback(self._render(binning))
                except Exception:
                    log.exception("stream callback failed")
                wait = max(period, self._exposure_us / 1e6) - (time.perf_counter() - t0)
                if wait > 0:
                    self._stream_stop.wait(wait)

        self._stream_thread = threading.Thread(target=run, name="SimCamera-stream", daemon=True)
        self._stream_thread.start()

    def stop_stream(self) -> None:
        thread = self._stream_thread
        if thread is not None:
            self._stream_stop.set()
            thread.join(timeout=5)
            self._stream_thread = None

    @property
    def streaming(self) -> bool:
        return self._stream_thread is not None

    def info(self) -> CameraInfo:
        rows, cols = synth.IMAGE_SHAPE
        return CameraInfo(
            model="SimCamera (MER2-1220 geometry)",
            serial=self._serial,
            pixel_size_um=1.85,
            width=cols,
            height=rows,
            simulated=True,
        )


__all__ = ["SimCamera", "bin_frame"]
