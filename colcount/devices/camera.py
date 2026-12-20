"""Camera interface (architecture §3.1)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

Frame = NDArray[np.uint16]
StreamCallback = Callable[[Frame], None]


class CameraError(RuntimeError):
    """The camera is missing, closed, or a grab failed."""


@dataclass(frozen=True)
class CameraInfo:
    model: str
    serial: str
    pixel_size_um: float
    width: int
    height: int
    bit_depth: int = 12
    simulated: bool = False


@dataclass(frozen=True)
class Roi:
    x: int
    y: int
    width: int
    height: int


class CameraInterface(ABC):
    """What the rest of the app needs from a camera. Frames are uint16, rows x cols."""

    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @property
    @abstractmethod
    def is_open(self) -> bool: ...

    @abstractmethod
    def configure(self, exposure_us: float, gain_db: float, roi: Roi | None = None) -> None: ...

    @abstractmethod
    def grab(self) -> Frame:
        """One full-resolution frame with the current settings."""

    @abstractmethod
    def start_stream(self, callback: StreamCallback, binning: int = 4) -> None:
        """Call ``callback`` from a camera thread with binned frames until stopped."""

    @abstractmethod
    def stop_stream(self) -> None: ...

    @abstractmethod
    def info(self) -> CameraInfo: ...

    def __enter__(self) -> CameraInterface:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def bin_frame(frame: Frame, factor: int) -> Frame:
    """Average ``factor`` x ``factor`` blocks (edges that do not fill a block are dropped)."""
    if factor == 1:
        return frame
    rows = frame.shape[0] // factor * factor
    cols = frame.shape[1] // factor * factor
    blocks = frame[:rows, :cols].reshape(rows // factor, factor, cols // factor, factor)
    return blocks.mean(axis=(1, 3), dtype=np.float32).round().astype(np.uint16)
