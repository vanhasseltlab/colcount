"""Build plan 1.6: device manager starts with 0, 1 or 2 devices present (Sim)."""

from __future__ import annotations

import pytest

from colcount.app.settings import DevicesSettings
from colcount.devices.manager import DeviceError, discover
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController


def none_found(_: DevicesSettings) -> None:
    return None


def test_start_with_no_devices_uses_simulators() -> None:
    devices = discover(DevicesSettings(), [none_found], [none_found], sim_flip_time_scale=0)
    try:
        assert isinstance(devices.camera, SimCamera)
        assert isinstance(devices.controller, SimController)
        assert devices.camera_simulated and devices.controller_simulated
        assert devices.banner is not None
        assert "camera and controller" in devices.banner
        # Simulated camera follows the simulated controller's lights.
        devices.camera.configure(10_000, 0)
        devices.controller.set_mode("BL")
        lit = devices.camera.grab().mean()
        devices.controller.set_mode("OFF")
        dark = devices.camera.grab().mean()
        assert lit > 10 * dark
    finally:
        devices.close()


def test_default_finders_without_drivers_fall_back() -> None:
    devices = discover(DevicesSettings(), sim_flip_time_scale=0)
    try:
        assert devices.any_simulated
    finally:
        devices.close()


def test_one_real_device_only_other_simulated() -> None:
    real_ctrl = SimController(flip_time_scale=0)  # stands in for a real controller

    devices = discover(DevicesSettings(), [none_found], [lambda s: real_ctrl])
    try:
        assert devices.controller is real_ctrl
        assert not devices.controller_simulated
        assert devices.camera_simulated
        assert devices.banner == "SIMULATION MODE: camera not found, using simulator"
    finally:
        devices.close()


def test_both_present_no_banner() -> None:
    cam = SimCamera(simulate_timing=False)
    ctrl = SimController(flip_time_scale=0)
    devices = discover(DevicesSettings(), [lambda s: cam], [lambda s: ctrl])
    try:
        assert devices.banner is None
        assert cam.is_open
    finally:
        devices.close()


def test_failing_finder_is_skipped() -> None:
    def broken(_: DevicesSettings) -> None:
        raise OSError("USB gone")

    devices = discover(DevicesSettings(), [broken], [broken], sim_flip_time_scale=0)
    try:
        assert devices.camera_simulated and devices.controller_simulated
    finally:
        devices.close()


def test_simulation_disallowed_raises() -> None:
    with pytest.raises(DeviceError, match="camera, controller"):
        discover(DevicesSettings(allow_simulation=False), [none_found], [none_found])
