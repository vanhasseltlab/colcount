"""Simulated controller (build plan 1.4).

Speaks the real text protocol to a :class:`FirmwareEmulator`, so commands,
replies and errors go through the same parser as the serial driver. Drawer
events are scripted: :meth:`set_drawer` for an immediate change,
:meth:`emit_raw` for any line (noise, duplicates), :meth:`play` for a timed
sequence on a background thread.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable

from colcount.devices import protocol as p
from colcount.devices.controller import ControllerError, TextController
from colcount.devices.firmware_emulator import FirmwareEmulator

log = logging.getLogger(__name__)


class SimController(TextController):
    def __init__(self, flip_time_scale: float = 1.0, drawer_closed: bool | None = False) -> None:
        """``flip_time_scale`` multiplies the simulated 0.7 s flip (0 = instant, for tests)."""
        super().__init__()
        self._scale = flip_time_scale
        self.emulator = FirmwareEmulator(sleep=self._sleep)
        self._open = False
        self._initial_drawer = drawer_closed
        self._player: threading.Thread | None = None
        self._player_stop = threading.Event()
        self.sent: list[str] = []

    def _sleep(self, seconds: float) -> None:
        if self._scale > 0:
            time.sleep(seconds * self._scale)

    @property
    def simulated(self) -> bool:
        return True

    @property
    def light_mode(self) -> str:
        """Current firmware mode, e.g. ``"BL"``; plug into ``SimCamera(light_mode=...)``."""
        return self.emulator.state.mode

    def open(self) -> None:
        self._open = True
        if self._initial_drawer is not None and self.emulator.state.drawer is None:
            self.emulator.set_drawer(self._initial_drawer)
        self.status()  # as the real driver does after connecting
        log.info("SimController opened (%s)", p.parse_line(self.emulator.boot_line()))

    def close(self) -> None:
        self.stop_playback()
        self._open = False

    def _transact(self, line: str, timeout_s: float) -> p.Reply:
        if not self._open:
            raise ControllerError("controller is not open")
        self.sent.append(line)
        replies = self.emulator.feed(line + "\n")
        if not replies:
            raise ControllerError(f"{line}: no reply")
        msg = p.parse_line(replies[-1])
        if isinstance(msg, (p.DrawerEvent, p.UnknownLine)):
            raise ControllerError(f"{line}: unexpected reply {msg.raw!r}")
        return msg

    # -------------------------------------------------------- scripting
    def set_drawer(self, closed: bool) -> None:
        """Move the drawer; fires callbacks if the debounced state changes."""
        line = self.emulator.set_drawer(closed)
        if line is not None:
            self.emit_raw(line)

    def emit_raw(self, line: str) -> None:
        """Deliver any line as if it came from the serial port (events, noise)."""
        msg = p.parse_line(line)
        if isinstance(msg, p.DrawerEvent):
            self._dispatch_event(msg)
        else:
            log.debug("ignored unsolicited line %r", line)

    def play(
        self, script: Iterable[tuple[float, bool]], on_done: Callable[[], None] | None = None
    ) -> None:
        """Run ``(delay_s, closed)`` steps on a background thread."""
        self.stop_playback()
        self._player_stop.clear()
        steps = list(script)

        def run() -> None:
            for delay, closed in steps:
                if self._player_stop.wait(delay):
                    return
                self.set_drawer(closed)
            if on_done:
                on_done()

        self._player = threading.Thread(target=run, name="SimController-drawer", daemon=True)
        self._player.start()

    def wait_playback(self, timeout: float | None = None) -> None:
        if self._player is not None:
            self._player.join(timeout)

    def stop_playback(self) -> None:
        if self._player is not None:
            self._player_stop.set()
            self._player.join(timeout=5)
            self._player = None
