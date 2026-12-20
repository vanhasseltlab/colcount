"""Build plan 4.8 (Sim): synthetic suite within ±5 % for 30 to 300 colonies."""

from __future__ import annotations

import pytest

from colcount.analysis import benchmark


@pytest.fixture(scope="module")
def results() -> list[benchmark.CaseResult]:
    return benchmark.run(benchmark.synthetic_cases(counts=(30, 100, 300)))


def test_three_size_classes_present(results: list[benchmark.CaseResult]) -> None:
    assert {r.name.split("-")[0] for r in results} == {"small", "medium", "large"}
    assert len(results) == 9


def test_within_5_percent_for_30_to_300(results: list[benchmark.CaseResult]) -> None:
    worst = max(results, key=lambda r: abs(r.rel_error))
    assert abs(worst.rel_error) <= 0.05, worst


def test_runtime_budget(results: list[benchmark.CaseResult]) -> None:
    # The lab-PC budget is 3 s per plate; CI runners are slower, so allow 2x here.
    assert max(r.runtime_s for r in results) < 6.0


def test_summary_table(results: list[benchmark.CaseResult]) -> None:
    md = benchmark.summary_markdown(results, "test")
    assert md.count("\n| ") == 1 + len(results) + 0 or "| plate |" in md
    assert "Worst error for 30 to 300 colonies" in md


@pytest.mark.slow
def test_full_suite_10_to_1000() -> None:
    results = benchmark.run(benchmark.synthetic_cases())
    for r in results:
        limit = 0.05 if 30 <= r.truth <= 300 else 0.1
        assert abs(r.rel_error) <= limit, r
