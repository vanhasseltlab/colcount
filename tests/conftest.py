"""Shared pytest options and markers (see docs/build_plan.md, test infrastructure)."""

from __future__ import annotations

import pytest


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
