"""Build plan 1.1: CameraInterface + SimCamera."""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from colcount.devices.camera import CameraError, Roi, bin_frame
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController
from tests.data.synth import IMAGE_SHAPE, PlateSpec

PLATE = PlateSpec(n_colonies=50, seed=1)


@pytest.fixture(scope="module")
def cam() -> SimCamera:
    c = SimCamera(plate=PLATE, simulate_timing=False)
    c.open()
    return c


def test_frame_shape_dtype(cam: SimCamera) -> None:
    cam.configure(10_000, 0)
    frame = cam.grab()
    assert frame.shape == IMAGE_SHAPE == (3036, 4024)
    assert frame.dtype == np.uint16
    assert frame.max() <= 4095
    info = cam.info()
    assert (info.width, info.height, info.simulated) == (4024, 3036, True)


def test_exposure_doubles_mean_intensity(cam: SimCamera) -> None:
    cam.configure(5_000, 0)
    m1 = cam.grab().mean()
    cam.configure(10_000, 0)
    m2 = cam.grab().mean()
    assert m2 / m1 == pytest.approx(2.0, rel=0.01)


def test_gain_scales_intensity(cam: SimCamera) -> None:
    cam.configure(5_000, 0)
    m1 = cam.grab().mean()
    cam.configure(5_000, 6.0)
    m2 = cam.grab().mean()
    assert m2 / m1 == pytest.approx(10 ** (6 / 20), rel=0.01)


def test_saturation_clips_at_12_bit(cam: SimCamera) -> None:
    cam.configure(200_000, 0)
    assert cam.grab().max() == 4095


def test_roi(cam: SimCamera) -> None:
    cam.configure(10_000, 0, Roi(100, 200, 640, 480))
    full_cam = SimCamera(plate=PLATE, noise=False, simulate_timing=False)
    full_cam.open()
    full_cam.configure(10_000, 0)
    full = full_cam.grab()
    cam_nf = SimCamera(plate=PLATE, noise=False, simulate_timing=False)
    cam_nf.open()
    cam_nf.configure(10_000, 0, Roi(100, 200, 640, 480))
    roi = cam_nf.grab()
    assert roi.shape == (480, 640)
    assert np.array_equal(roi, full[200:680, 100:740])
    with pytest.raises(CameraError):
        cam.configure(10_000, 0, Roi(4000, 0, 100, 100))
    cam.configure(10_000, 0)


@pytest.mark.parametrize(("exposure", "gain"), [(1, 0), (2e6, 0), (1000, -1), (1000, 30)])
def test_invalid_settings_rejected(cam: SimCamera, exposure: float, gain: float) -> None:
    with pytest.raises(CameraError):
        cam.configure(exposure, gain)


def test_grab_when_closed_fails() -> None:
    c = SimCamera()
    with pytest.raises(CameraError):
        c.grab()


def test_grab_takes_at_least_the_exposure() -> None:
    c = SimCamera(plate=PLATE, simulate_timing=True)
    c.open()
    c.grab()  # build the scene first
    c.configure(300_000, 0)
    t0 = time.perf_counter()
    c.grab()
    assert time.perf_counter() - t0 >= 0.3


def test_stream_at_4x_binning_delivers_5_fps(cam: SimCamera) -> None:
    cam.configure(10_000, 0)
    cam.grab()  # scene cached
    frames: list[np.ndarray] = []
    got = threading.Event()

    def on_frame(f: np.ndarray) -> None:
        frames.append(f)
        got.set()

    cam.start_stream(on_frame, binning=4)
    try:
        got.wait(5)
        t0 = time.perf_counter()
        n0 = len(frames)
        time.sleep(2.0)
        fps = (len(frames) - n0) / (time.perf_counter() - t0)
    finally:
        cam.stop_stream()
    assert fps >= 5
    assert frames[-1].shape == (3036 // 4, 4024 // 4)
    assert frames[-1].dtype == np.uint16
    assert not cam.streaming


def test_binned_stream_matches_binned_grab() -> None:
    c = SimCamera(plate=PLATE, noise=False, simulate_timing=False)
    c.open()
    full = c.grab()
    box: list[np.ndarray] = []
    done = threading.Event()
    c.start_stream(lambda f: (box.append(f), done.set()), binning=2)
    done.wait(5)
    c.stop_stream()
    assert np.abs(box[0].astype(int) - bin_frame(full, 2).astype(int)).max() <= 1


def test_frames_follow_controller_lights() -> None:
    ctrl = SimController(flip_time_scale=0)
    ctrl.open()
    c = SimCamera(plate=PLATE, light_mode=lambda: ctrl.light_mode, simulate_timing=False)
    c.open()
    c.configure(10_000, 0)
    dark = c.grab().mean()
    ctrl.set_mode("BL")
    bl = c.grab()
    ctrl.set_mode("DF")
    df = c.grab()
    ctrl.set_mode("OFF")
    assert dark < 10
    assert bl.mean() > 10 * dark
    # Colonies dark in BL, bright in DF.
    assert c.truth is not None
    x, y = c.truth.colonies[0, :2].round().astype(int)
    agar_bl = np.median(bl[1500:1530, 2000:2030])
    agar_df = np.median(df[1500:1530, 2000:2030])
    assert bl[y, x] < agar_bl
    assert df[y, x] > agar_df


def test_set_image_replays_fixed_frame() -> None:
    c = SimCamera(noise=False, simulate_timing=False)
    c.open()
    img = np.full((100, 120), 1000, dtype=np.uint16)
    c.set_image(img)
    c.configure(20_000, 0)  # reference exposure: counts unchanged
    assert np.array_equal(c.grab(), img)
    c.configure(10_000, 0)
    assert int(c.grab()[0, 0]) == 500
