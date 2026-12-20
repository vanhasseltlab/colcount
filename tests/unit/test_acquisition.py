"""Build plan 5.2 (DrawerTrigger) and 5.3 (CaptureSequence)."""

from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np
import pytest

from colcount.acquisition.capture import CaptureSequence
from colcount.acquisition.profile import DEFAULT_PROFILES, ImagingProfile, ModeSetting
from colcount.acquisition.trigger import DrawerTrigger
from colcount.devices.camera import CameraError
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController


class FakeScheduler:
    """Deterministic stand-in for timers: run() fires everything due."""

    def __init__(self) -> None:
        self.now = 0.0
        self.jobs: list[tuple[float, Callable[[], None], list[bool]]] = []

    def __call__(self, delay: float, fn: Callable[[], None]) -> Callable[[], None]:
        cancelled = [False]
        self.jobs.append((self.now + delay, fn, cancelled))
        return lambda: cancelled.__setitem__(0, True)

    def advance(self, dt: float) -> None:
        self.now += dt
        due = [j for j in self.jobs if j[0] <= self.now]
        self.jobs = [j for j in self.jobs if j[0] > self.now]
        for _, fn, cancelled in due:
            if not cancelled[0]:
                fn()


@pytest.fixture
def trig(sim_controller: SimController) -> tuple[DrawerTrigger, FakeScheduler, list[int]]:
    sched = FakeScheduler()
    fired: list[int] = []
    t = DrawerTrigger(sim_controller, 0.5, lambda: fired.append(1), scheduler=sched)
    return t, sched, fired


def test_bouncing_events_give_one_trigger(sim_controller: SimController, trig) -> None:  # type: ignore[no-untyped-def]
    _, sched, fired = trig
    for _ in range(5):
        sim_controller.emit_raw("EVT DRAWER CLOSED")
    sched.advance(0.6)
    sim_controller.emit_raw("EVT DRAWER CLOSED")  # late duplicate after firing
    sched.advance(1.0)
    assert fired == [1]


def test_settle_delay_respected(sim_controller: SimController, trig) -> None:  # type: ignore[no-untyped-def]
    _, sched, fired = trig
    sim_controller.set_drawer(True)
    sched.advance(0.49)
    assert fired == []
    sched.advance(0.02)
    assert fired == [1]


def test_open_during_settle_cancels(sim_controller: SimController, trig) -> None:  # type: ignore[no-untyped-def]
    _, sched, fired = trig
    sim_controller.set_drawer(True)
    sched.advance(0.2)
    sim_controller.set_drawer(False)
    sched.advance(1.0)
    assert fired == []
    sim_controller.set_drawer(True)
    sched.advance(0.5)
    assert fired == [1]


def test_each_open_close_cycle_triggers(sim_controller: SimController, trig) -> None:  # type: ignore[no-untyped-def]
    t, sched, fired = trig
    for _ in range(3):
        sim_controller.set_drawer(True)
        sched.advance(0.6)
        sim_controller.set_drawer(False)
    assert fired == [1, 1, 1]
    t.close()
    sim_controller.set_drawer(True)
    sched.advance(1)
    assert fired == [1, 1, 1]


def test_real_timer(sim_controller: SimController) -> None:
    fired: list[float] = []
    t0 = time.perf_counter()
    DrawerTrigger(sim_controller, 0.2, lambda: fired.append(time.perf_counter() - t0))
    sim_controller.set_drawer(True)
    time.sleep(0.5)
    assert len(fired) == 1 and fired[0] >= 0.2


# ----------------------------------------------------------------- capture
def test_single_mode_capture(sim_camera: SimCamera, sim_controller: SimController) -> None:
    seq = CaptureSequence(sim_camera, sim_controller, led_settle_s=0)
    res = seq.run(DEFAULT_PROFILES["clear agar"])
    assert len(res.frames) == 1
    f = res.primary
    assert f.image.shape == (3036, 4024) and f.setting.mode == "BL"
    assert f.image.mean() > 200  # lights were on while grabbing
    assert sim_controller.light_mode == "OFF"  # and off afterwards
    assert sim_camera.exposure_us == 5000
    assert sim_controller.sent[-2:] == ["MODE BL", "MODE OFF"]


def test_multi_mode_order_minimises_flips(
    sim_camera: SimCamera, sim_controller: SimController
) -> None:
    profile = ImagingProfile(
        "x",
        (ModeSetting("TOP", 1000, colours="RG"), ModeSetting("BL", 1000), ModeSetting("DF", 1000)),
    )
    flips0 = sim_controller.emulator.state.flips
    res = CaptureSequence(sim_camera, sim_controller, led_settle_s=0).run(profile)
    assert [f.setting.light for f in res.frames] == ["BL", "DF", "TOP RG"]
    assert sim_controller.emulator.state.flips - flips0 == 1  # 0 -> 180 once


def test_frames_averaged(sim_camera: SimCamera, sim_controller: SimController) -> None:
    profile = ImagingProfile("avg", (ModeSetting("BL", 5000, frames=4),))
    res = CaptureSequence(sim_camera, sim_controller, led_settle_s=0).run(profile)
    single = CaptureSequence(sim_camera, sim_controller, led_settle_s=0).run(
        DEFAULT_PROFILES["clear agar"]
    )
    region = (slice(1400, 1500), slice(1900, 2000))
    assert res.primary.image[region].std() < single.primary.image[region].std()


def test_lights_off_after_failure(sim_controller: SimController) -> None:
    cam = SimCamera()  # never opened: grab fails
    with pytest.raises(CameraError):
        CaptureSequence(cam, sim_controller, led_settle_s=0).run(DEFAULT_PROFILES["clear agar"])
    assert sim_controller.light_mode == "OFF"


def test_capture_timing_budget(sim_controller: SimController) -> None:
    """Sim: flip and LED settle well inside the 3 s capture budget (realistic timing)."""
    ctrl = SimController(flip_time_scale=1.0)
    ctrl.open()
    ctrl.flip(180)  # force a real flip back to 0 for BL
    cam = SimCamera(light_mode=lambda: ctrl.light_mode, simulate_timing=True)
    cam.open()
    cam.grab()  # build scenes once
    res = CaptureSequence(cam, ctrl).run(DEFAULT_PROFILES["clear agar"])
    assert res.duration_s >= 0.7 + 0.1 + 0.005  # flip + LED settle + exposure
    # The hardware part of the budget (flip, LED settle) must fit with room to
    # spare. The simulated grab also renders the synthetic scene, which takes
    # seconds on a slow CI runner, so the total is only checked loosely.
    assert res.timings["BL_mode_s"] < 1.5
    assert res.duration_s < 10.0


def test_profile_validation_and_round_trip() -> None:
    with pytest.raises(ValueError):
        ImagingProfile("empty", ())
    with pytest.raises(ValueError):
        ImagingProfile("bad", (ModeSetting("UV", 1),))
    p = DEFAULT_PROFILES["opaque agar"]
    assert ImagingProfile.from_dict(p.to_dict()) == p
    assert np.isclose(p.modes[0].gain_db, 6.0)
