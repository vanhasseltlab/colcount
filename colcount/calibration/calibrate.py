"""Build a calibration record from one image of a plate (or the calibration target)."""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
from numpy.typing import NDArray

from colcount.calibration.drift import measure_image
from colcount.calibration.record import CalibrationRecord


def calibrate_from_image(
    img: NDArray[np.generic],
    device_id: str,
    flat_fields: Mapping[str, Mapping[str, str]] | None = None,
    notes: str = "",
) -> CalibrationRecord:
    geo = measure_image(img)
    return CalibrationRecord(
        device_id=device_id,
        um_per_px=geo.um_per_px,
        fiducials_px=tuple((float(x), float(y)) for x, y in geo.fiducials_px),
        focus_reference=geo.focus,
        flat_fields=flat_fields or {},
        notes=notes,
    )
