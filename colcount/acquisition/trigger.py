"""Drawer trigger (build plan 5.2): drawer closed + settle delay -> one ``plate_ready``.

Repeated CLOSED events (bounce, reconnect, a STATUS re-sync) while a trigger is
pending or after it fired give no extra trigger; the drawer has to open again
first. Opening during the settle delay cancels the pending trigger.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from colcount.devices.controller import ControllerInterface

log = logging.getLogger(__name__)

Scheduler = Callable[[float, Callable[[], None]], Callable[[], None]]


def thread_scheduler(delay_s: float, fn: Callable[[], None]) -> Callable[[], None]:
    """Run ``fn`` after ``delay_s`` on a timer thread; returns a cancel function."""
    timer = threading.Timer(delay_s, fn)
    timer.daemon = True
    timer.start()
    return timer.cancel


class DrawerTrigger:
    def __init__(
        self,
        controller: ControllerInterface,
        settle_s: float,
        on_plate_ready: Callable[[], None],
        on_drawer: Callable[[str], None] | None = None,
        scheduler: Scheduler = thread_scheduler,
    ) -> None:
        self.settle_s = settle_s
        self._ready = on_plate_ready
        self._on_drawer = on_drawer
        self._schedule = scheduler
        self._lock = threading.Lock()
        self._armed = True  # waiting for a CLOSED
        self._cancel: Callable[[], None] | None = None
        self._generation = 0
        self.enabled = True
        self._unsubscribe = controller.on_drawer(self._event)

    def close(self) -> None:
        self._unsubscribe()
        with self._lock:
            self._cancel_pending()

    def _cancel_pending(self) -> None:
        if self._cancel is not None:
            self._cancel()
            self._cancel = None
        self._generation += 1

    def _event(self, state: str) -> None:
        if self._on_drawer:
            self._on_drawer(state)
        with self._lock:
            if state == "OPEN":
                self._cancel_pending()
                self._armed = True
                return
            if not (self._armed and self.enabled):
                return
            self._armed = False
            generation = self._generation

            def fire() -> None:
                with self._lock:
                    if generation != self._generation:
                        return
                    self._cancel = None
                log.debug("plate ready")
                self._ready()

            self._cancel = self._schedule(self.settle_s, fire)
