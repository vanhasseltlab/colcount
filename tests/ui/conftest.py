"""Qt screens run headless (offscreen platform) with the simulators."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from colcount.app.context import AppContext
from colcount.app.settings import PathsSettings, RunSettings, Settings
from colcount.data.store import DataStore
from colcount.devices.manager import Devices
from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController


@pytest.fixture
def ctx(tmp_data_root: Path) -> Iterator[AppContext]:
    ctrl = SimController(flip_time_scale=0.0)
    cam = SimCamera(light_mode=lambda: ctrl.light_mode, simulate_timing=False)
    ctrl.open()
    cam.open()
    settings = replace(
        Settings(),
        paths=PathsSettings(str(tmp_data_root)),
        run=RunSettings(settle_delay_s=0.01),
    )
    store = DataStore(tmp_data_root)
    store.add_user("Ana")
    c = AppContext(settings, store, Devices(cam, ctrl, True, True), "Ana", analysis_processes=0)
    yield c
    c.close()
