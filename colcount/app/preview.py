"""Imaging setup / preview (build plan 7.3), without Qt.

The operator puts a test plate in, captures it in every light mode, tunes
exposure, gain and top-light colour per mode while watching the automatic
count, and saves the chosen modes as an imaging profile.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

import numpy as np
from numpy.typing import NDArray

from colcount.acquisition.capture import LED_SETTLE_S, CaptureSequence
from colcount.acquisition.profile import MODE_ORDER, ImagingProfile, ModeSetting
from colcount.analysis.params import AnalysisParams
from colcount.analysis.pipeline import AnalysisResult, analyze
from colcount.calibration.record import CalibrationRecord
from colcount.devices.camera import CameraInterface
from colcount.devices.controller import ControllerInterface

DEFAULT_SETTINGS = {
    "BL": ModeSetting("BL", 5000.0),
    "DF": ModeSetting("DF", 20000.0, 6.0),
    "TOP": ModeSetting("TOP", 20000.0, 0.0, "W"),
}


@dataclass(frozen=True)
class PreviewFrame:
    setting: ModeSetting
    image: NDArray[np.uint16]
    result: AnalysisResult
    saturated_fraction: float
    median_level: float  # fraction of full scale

    @property
    def exposure_hint(self) -> str:
        if self.saturated_fraction > 0.01:
            return "over-exposed: lower exposure or gain"
        if self.median_level < 0.05:
            return "under-exposed: raise exposure or gain"
        return "exposure ok"


class PreviewModel:
    def __init__(
        self,
        camera: CameraInterface,
        controller: ControllerInterface,
        count_type: str = "CFU",
        calibration: CalibrationRecord | None = None,
        led_settle_s: float = LED_SETTLE_S,
    ) -> None:
        self.settings: dict[str, ModeSetting] = dict(DEFAULT_SETTINGS)
        self.enabled: set[str] = set(MODE_ORDER)
        self.count_type = count_type
        self.calibration = calibration
        self._seq = CaptureSequence(camera, controller, led_settle_s)
        self.frames: dict[str, PreviewFrame] = {}

    @classmethod
    def from_profile(cls, profile: ImagingProfile, *args: object, **kw: object) -> PreviewModel:
        m = cls(*args, **kw)  # type: ignore[arg-type]
        for s in profile.modes:
            m.settings[s.mode] = s
        m.enabled = {s.mode for s in profile.modes}
        return m

    def set(
        self,
        mode: str,
        exposure_us: float | None = None,
        gain_db: float | None = None,
        colours: str | None = None,
        frames: int | None = None,
    ) -> None:
        s = self.settings[mode]
        self.settings[mode] = replace(
            s,
            exposure_us=s.exposure_us if exposure_us is None else float(exposure_us),
            gain_db=s.gain_db if gain_db is None else float(gain_db),
            colours=s.colours if colours is None else colours,
            frames=s.frames if frames is None else int(frames),
        )

    def capture_all(self, modes: Iterable[str] | None = None) -> dict[str, PreviewFrame]:
        """Capture the given (default: enabled) modes of the plate in the drawer and count each."""
        wanted = sorted(
            set(modes) if modes is not None else self.enabled, key=MODE_ORDER.__getitem__
        )
        if not wanted:
            raise ValueError("no light mode selected")
        profile = ImagingProfile("preview", tuple(self.settings[m] for m in wanted))
        result = self._seq.run(profile)
        params = AnalysisParams()
        for f in result.frames:
            r = analyze(f.image, f.setting.mode, self.count_type, self.calibration, params)
            vals = f.image[::8, ::8]
            sat = float(np.count_nonzero(vals >= params.full_scale)) / vals.size
            self.frames[f.setting.mode] = PreviewFrame(
                f.setting, f.image, r, sat, float(np.median(vals)) / params.full_scale
            )
        return {m: self.frames[m] for m in wanted}

    def profile(self, name: str, modes: Iterable[str] | None = None) -> ImagingProfile:
        """The chosen settings as a profile; capture order puts backlight first."""
        chosen = sorted(
            set(modes) if modes is not None else self.enabled, key=MODE_ORDER.__getitem__
        )
        if not chosen:
            raise ValueError("no light mode selected")
        return ImagingProfile(name.strip(), tuple(self.settings[m] for m in chosen))
