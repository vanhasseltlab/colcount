"""Logic of the Calibration screen (build plan 3.8), without Qt.

- :func:`check_image`: fiducials, scale, focus and the three levelling
  indicators from one backlight frame (guided levelling and scale check).
- :func:`capture_flat_field`: dark + bright reference per light mode.
- :func:`save_calibration`: a new calibration record from a frame.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

import numpy as np
from numpy.typing import NDArray

from colcount.acquisition.capture import LED_SETTLE_S
from colcount.calibration.calibrate import calibrate_from_image
from colcount.calibration.drift import measure_image
from colcount.calibration.fiducials import CalibrationError
from colcount.calibration.flatfield import average_frames, flat_field
from colcount.calibration.geometry import FIDUCIALS_MM, NOMINAL_UM_PER_PX, nominal_px
from colcount.calibration.record import CalibrationRecord
from colcount.calibration.tilt import LevellingIndicators, levelling_indicators, tilt_from_fiducials
from colcount.data.store import DataStore
from colcount.devices.camera import CameraInterface
from colcount.devices.controller import ControllerInterface

SCALE_TOLERANCE = 0.01  # 30 mm +- 0.3 mm


@dataclass(frozen=True)
class CalibrationCheck:
    ok: bool
    messages: list[str] = field(default_factory=list)
    um_per_px: float | None = None
    scale_bar_mm: float | None = None  # the 30 mm bar measured at the nominal scale
    focus: float | None = None
    focus_ratio: float | None = None  # against the last calibration
    indicators: LevellingIndicators | None = None
    tilt_x_deg: float | None = None
    tilt_y_deg: float | None = None
    rotation_deg: float | None = None
    fiducials_px: list[tuple[float, float]] = field(default_factory=list)


def check_image(
    img: NDArray[np.generic], previous: CalibrationRecord | None = None
) -> CalibrationCheck:
    try:
        geo = measure_image(img)
    except CalibrationError as exc:
        return CalibrationCheck(False, [f"marks not found: {exc}"])
    t = tilt_from_fiducials(geo.fiducials_px, nominal_px(FIDUCIALS_MM, shape=img.shape[:2]))
    ind = levelling_indicators(t)
    bar_mm = 30.0 * NOMINAL_UM_PER_PX / geo.um_per_px
    msgs = []
    scale_ok = abs(bar_mm - 30.0) <= 30.0 * SCALE_TOLERANCE
    if not scale_ok:
        msgs.append(f"scale bar measures {bar_mm:.2f} mm (30 ± 0.3): check the camera height")
    if not ind.all_ok:
        msgs.append("levelling: adjust until all three indicators are green")
    ratio = None
    if previous is not None and previous.comparable_focus:
        ratio = geo.focus / previous.comparable_focus
        if ratio < 0.7:
            msgs.append(f"focus is {ratio:.0%} of the last calibration")
    return CalibrationCheck(
        ok=scale_ok and ind.all_ok and (ratio is None or ratio >= 0.7),
        messages=msgs,
        um_per_px=geo.um_per_px,
        scale_bar_mm=bar_mm,
        focus=geo.focus,
        focus_ratio=ratio,
        indicators=ind,
        tilt_x_deg=t.tilt_x_deg,
        tilt_y_deg=t.tilt_y_deg,
        rotation_deg=t.rotation_deg,
        fiducials_px=[(float(x), float(y)) for x, y in geo.fiducials_px],
    )


def grab_in_mode(
    camera: CameraInterface,
    controller: ControllerInterface,
    mode: str,
    exposure_us: float,
    gain_db: float = 0.0,
    frames: int = 1,
    settle_s: float = LED_SETTLE_S,
) -> NDArray[np.float32]:
    import time

    controller.set_mode(mode)
    time.sleep(settle_s)
    camera.configure(exposure_us, gain_db)
    try:
        return average_frames([camera.grab() for _ in range(frames)])
    finally:
        controller.set_mode("OFF")


def capture_flat_field(
    store: DataStore,
    camera: CameraInterface,
    controller: ControllerInterface,
    modes: Mapping[str, float],
    stamp: str | None = None,
    frames: int = 4,
    settle_s: float = LED_SETTLE_S,
) -> dict[str, dict[str, str]]:
    """Dark + bright reference per mode (``{"BL": exposure_us}``) with a blank plate in.

    Returns ``{mode: {"dark": path, "gain": path}}`` for the calibration record.
    """
    stamp = stamp or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out: dict[str, dict[str, str]] = {}
    for mode, exposure in modes.items():
        dark = grab_in_mode(camera, controller, "OFF", exposure, frames=frames, settle_s=0)
        bright = grab_in_mode(camera, controller, mode, exposure, frames=frames, settle_s=settle_s)
        gain = flat_field(dark, bright)
        out[mode] = store.save_flat_field(stamp, mode, np.rint(dark).astype(np.uint16), gain)
    return out


def save_calibration(
    store: DataStore,
    img: NDArray[np.generic],
    device_id: str,
    flat_fields: Mapping[str, Mapping[str, str]] | None = None,
    notes: str = "",
) -> CalibrationRecord:
    if flat_fields is None:
        last = store.latest_calibration(device_id)
        flat_fields = last.flat_fields if last else {}
    record = calibrate_from_image(img, device_id, flat_fields, notes)
    saved = store.save_calibration(record)
    store.log_event("calibration", details={"device_id": device_id, "um_per_px": record.um_per_px})
    return saved
