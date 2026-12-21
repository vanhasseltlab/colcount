"""Segmentation behind one interface, with a slot for a learned model (build plan 9.3).

The classical segmentation of step 4 is the default and the fallback. An
``MLSegmenter`` can be plugged in later: it is only used when a model file and
a GPU (or an explicitly allowed CPU run) are there, and any failure falls back
to the classical path, so the app always counts.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import numpy as np
from numpy.typing import NDArray

from colcount.analysis.params import AnalysisParams
from colcount.analysis.segment import Segmentation, segment

log = logging.getLogger(__name__)

#: Environment variable with the path of a model file, if any.
MODEL_ENV = "COLCOUNT_MODEL"


@runtime_checkable
class Segmenter(Protocol):
    name: str

    def segment(
        self,
        signal: NDArray[np.float32],
        mask: NDArray[np.bool_],
        noise: float,
        um_per_px: float,
        params: AnalysisParams | None = None,
    ) -> Segmentation: ...


class ClassicalSegmenter:
    """Threshold, watershed splitting, size filter: the step 4 pipeline."""

    name = "classical"

    def segment(
        self,
        signal: NDArray[np.float32],
        mask: NDArray[np.bool_],
        noise: float,
        um_per_px: float,
        params: AnalysisParams | None = None,
    ) -> Segmentation:
        return segment(signal, mask, noise, um_per_px, params)


def gpu_available() -> bool:
    """True when a CUDA GPU can be used (torch installed and a device present)."""
    try:
        import torch
    except ImportError:
        return False
    try:
        return bool(torch.cuda.is_available())
    except Exception:  # pragma: no cover - driver trouble
        log.exception("could not query the GPU")
        return False


class MLSegmenter:
    """Slot for a learned segmenter. No model ships yet: loading always fails.

    Keeping the slot here means the pipeline, the parameters hash and the
    result format do not change when a model arrives (build plan 9.4).
    """

    name = "ml"

    def __init__(self, model_path: Path, allow_cpu: bool = False) -> None:
        self.model_path = model_path
        self.allow_cpu = allow_cpu
        self._model: Any = None

    def load(self) -> None:
        if not self.model_path.exists():
            raise FileNotFoundError(f"no model at {self.model_path}")
        if not self.allow_cpu and not gpu_available():
            raise RuntimeError("no GPU available for the learned segmenter")
        raise NotImplementedError("no learned segmenter is shipped yet")

    def segment(
        self,
        signal: NDArray[np.float32],
        mask: NDArray[np.bool_],
        noise: float,
        um_per_px: float,
        params: AnalysisParams | None = None,
    ) -> Segmentation:
        if self._model is None:
            self.load()
        raise NotImplementedError("no learned segmenter is shipped yet")


def get_segmenter(model_path: Path | None = None, allow_cpu: bool = False) -> tuple[Segmenter, str]:
    """The segmenter to use and why: the learned one if it loads, else the classical one."""
    path = model_path or (Path(os.environ[MODEL_ENV]) if os.environ.get(MODEL_ENV) else None)
    if path is None:
        return ClassicalSegmenter(), "classical: no model configured"
    ml = MLSegmenter(path, allow_cpu)
    try:
        ml.load()
    except Exception as exc:
        log.info("falling back to the classical segmenter: %s", exc)
        return ClassicalSegmenter(), f"classical: {exc}"
    return ml, "learned model"
