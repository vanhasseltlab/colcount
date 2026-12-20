"""Shared pytest options and markers (see docs/build_plan.md, test infrastructure)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from colcount.devices.sim_camera import SimCamera
from colcount.devices.sim_controller import SimController


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--hardware", action="store_true", help="run tests that need the box")
    parser.addoption("--slow", action="store_true", help="run slow (nightly) tests")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    skip_hw = pytest.mark.skip(reason="needs hardware: run with --hardware")
    skip_slow = pytest.mark.skip(reason="slow: run with --slow")
    for item in items:
        if "hardware" in item.keywords and not config.getoption("--hardware"):
            item.add_marker(skip_hw)
        if "slow" in item.keywords and not config.getoption("--slow"):
            item.add_marker(skip_slow)


@pytest.fixture
def sim_controller() -> Iterator[SimController]:
    """Open simulated controller with instant flips, drawer open."""
    ctrl = SimController(flip_time_scale=0.0)
    ctrl.open()
    yield ctrl
    ctrl.close()


@pytest.fixture
def sim_camera(sim_controller: SimController) -> Iterator[SimCamera]:
    """Open simulated camera following the simulated controller's lights."""
    cam = SimCamera(light_mode=lambda: sim_controller.light_mode, simulate_timing=False)
    cam.open()
    yield cam
    cam.close()


@pytest.fixture
def tmp_data_root(tmp_path: Path) -> Path:
    root = tmp_path / "data_root"
    root.mkdir()
    return root
