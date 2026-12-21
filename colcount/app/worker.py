"""Analysis worker process (build plan 5.4, architecture §3.7).

Images are analysed in a separate process so the UI thread never blocks and a
crash in native code cannot take the app down. Jobs go in by file path (the
image is already on disk), results come back in submission order through
:meth:`AnalysisWorker.poll`, which a Qt timer calls.
"""

from __future__ import annotations

import logging
import multiprocessing as mp
from collections import deque
from collections.abc import Mapping
from concurrent.futures import Future, ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Job:
    job_id: int
    image_path: Path
    mode: str = "BL"
    count_type: str = "CFU"
    calibration: Mapping[str, Any] | None = None  # CalibrationRecord.to_dict()
    params: Mapping[str, Any] | None = None  # AnalysisParams fields
    flat_field: tuple[Path, Path] | None = None  # dark frame, gain map (TIFF paths)
    layout: Mapping[str, Any] | None = None  # GridLayout.to_dict() for spot plates
    context: Mapping[str, Any] | None = None  # passed back untouched (e.g. image id)


@dataclass(frozen=True)
class JobResult:
    job: Job
    result: dict[str, Any] | None  # AnalysisResult.to_dict()
    error: str = ""


def run_job(job: Job) -> dict[str, Any]:
    """Executed in the worker process."""
    import tifffile

    from colcount.analysis.params import AnalysisParams
    from colcount.analysis.pipeline import analyze
    from colcount.calibration.record import CalibrationRecord

    image = tifffile.imread(job.image_path)
    cal = CalibrationRecord.from_dict(job.calibration) if job.calibration else None
    params = AnalysisParams(**job.params) if job.params else None
    flat = None
    if job.flat_field is not None:
        flat = (tifffile.imread(job.flat_field[0]), tifffile.imread(job.flat_field[1]))
    from colcount.analysis.layouts import layout_from_dict

    grid = layout_from_dict(job.layout)
    return analyze(image, job.mode, job.count_type, cal, params, flat, layout=grid).to_dict()


class AnalysisWorker:
    def __init__(self, processes: int = 1) -> None:
        # "spawn" everywhere: the Windows default, and safe with threads in the parent.
        self._pool = ProcessPoolExecutor(max_workers=processes, mp_context=mp.get_context("spawn"))
        self._queue: deque[tuple[Job, Future[dict[str, Any]]]] = deque()
        self._next_id = 1

    def submit(self, image_path: Path, **kwargs: Any) -> Job:
        job = Job(self._next_id, image_path, **kwargs)
        self._next_id += 1
        self._queue.append((job, self._pool.submit(run_job, job)))
        return job

    @property
    def pending(self) -> int:
        return len(self._queue)

    def poll(self) -> list[JobResult]:
        """Finished jobs at the front of the queue, in submission order; never blocks."""
        out: list[JobResult] = []
        while self._queue and self._queue[0][1].done():
            job, fut = self._queue.popleft()
            exc = fut.exception()
            if exc is not None:
                log.error("analysis of %s failed: %s", job.image_path, exc)
                out.append(JobResult(job, None, f"{type(exc).__name__}: {exc}"))
            else:
                out.append(JobResult(job, fut.result()))
        return out

    def wait_all(self, timeout: float | None = None) -> list[JobResult]:
        """Block until every queued job is done (for scripts and tests)."""
        for _, fut in list(self._queue):
            fut.exception(timeout=timeout)
        return self.poll()

    def close(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)
