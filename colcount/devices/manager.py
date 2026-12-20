"""Device discovery with simulator fallback (build plan 1.6).

The app starts with zero, one or two real devices. Whatever is missing is
replaced by a simulator (unless ``devices.allow_simulation`` is false) and
:attr:`Devices.banner` says so, for a visible banner in the UI.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from colcount.app.settings import DevicesSettings
from colcount.devices.camera import CameraInterface
from colcount.devices.controller import ControllerInterface, TextController
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController

log = logging.getLogger(__name__)

CameraFinder = Callable[[DevicesSettings], CameraInterface | None]
ControllerFinder = Callable[[DevicesSettings], ControllerInterface | None]


class DeviceError(RuntimeError):
    """A device is missing and simulation is not allowed."""


@dataclass
class Devices:
    camera: CameraInterface
    controller: ControllerInterface
    camera_simulated: bool
    controller_simulated: bool

    @property
    def any_simulated(self) -> bool:
        return self.camera_simulated or self.controller_simulated

    @property
    def banner(self) -> str | None:
        """Text for the simulation banner, or None when both devices are real."""
        missing = [
            name
            for name, sim in (
                ("camera", self.camera_simulated),
                ("controller", self.controller_simulated),
            )
            if sim
        ]
        if not missing:
            return None
        return "SIMULATION MODE: " + " and ".join(missing) + " not found, using simulator"

    def close(self) -> None:
        for dev in (self.camera, self.controller):
            try:
                dev.close()
            except Exception:
                log.exception("closing %s failed", type(dev).__name__)


def find_daheng_camera(settings: DevicesSettings) -> CameraInterface | None:
    """Real camera, when the Daheng driver is available (build plan 1.3)."""
    try:
        from colcount.devices import daheng  # type: ignore[attr-defined]
    except ImportError:
        return None
    return daheng.find_camera(settings.camera_serial)  # type: ignore[no-any-return]


def find_pico_controller(settings: DevicesSettings) -> ControllerInterface | None:
    """Real controller, when the serial driver is available (build plan 1.5)."""
    try:
        from colcount.devices import pico  # type: ignore[attr-defined]
    except ImportError:
        return None
    return pico.find_controller(settings.com_port)  # type: ignore[no-any-return]


DEFAULT_CAMERA_FINDERS: tuple[CameraFinder, ...] = (find_daheng_camera,)
DEFAULT_CONTROLLER_FINDERS: tuple[ControllerFinder, ...] = (find_pico_controller,)


def _first(
    finders: Sequence[Callable[[DevicesSettings], object]], settings: DevicesSettings
) -> object:
    for finder in finders:
        try:
            dev = finder(settings)
        except Exception:
            log.exception("device discovery with %s failed", getattr(finder, "__name__", finder))
            continue
        if dev is not None:
            return dev
    return None


def discover(
    settings: DevicesSettings,
    camera_finders: Sequence[CameraFinder] = DEFAULT_CAMERA_FINDERS,
    controller_finders: Sequence[ControllerFinder] = DEFAULT_CONTROLLER_FINDERS,
    sim_flip_time_scale: float = 1.0,
) -> Devices:
    """Find and open both devices; fall back to simulators for what is missing."""
    controller = _first(controller_finders, settings)
    camera = _first(camera_finders, settings)
    missing = [n for n, d in (("camera", camera), ("controller", controller)) if d is None]
    if missing and not settings.allow_simulation:
        raise DeviceError(f"not found: {', '.join(missing)} (simulation is switched off)")

    controller_sim = controller is None
    if controller is None:
        controller = SimController(flip_time_scale=sim_flip_time_scale)
    assert isinstance(controller, ControllerInterface)

    camera_sim = camera is None
    if camera is None:
        ctrl = controller
        light = (lambda: ctrl.mode_hint) if isinstance(ctrl, TextController) else (lambda: "BL")
        camera = SimCamera(light_mode=light)
    assert isinstance(camera, CameraInterface)

    controller.open()
    camera.open()
    devices = Devices(camera, controller, camera_sim, controller_sim)
    if devices.banner:
        log.warning(devices.banner)
    else:
        log.info("camera and controller found")
    return devices
