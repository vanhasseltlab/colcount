"""Controller interface (architecture §3.1) and the shared text-protocol client.

:class:`TextController` implements every command on top of a transport that
sends one line and returns the reply line. The real driver (pyserial) and the
simulator differ only in that transport, so the parsing and error handling are
tested once.
"""

from __future__ import annotations

import logging
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from colcount.devices import protocol as p

log = logging.getLogger(__name__)

DrawerCallback = Callable[[p.DrawerState], None]


class ControllerError(RuntimeError):
    """The controller replied with ERR, or with something unexpected."""


class ControllerTimeout(ControllerError):
    """No reply within the timeout."""


@dataclass(frozen=True)
class ControllerStatus:
    mode: str
    flip: int | None
    drawer: p.DrawerState | None

    @property
    def lights_on(self) -> bool:
        return self.mode != "OFF"

    @property
    def drawer_closed(self) -> bool:
        return self.drawer == "CLOSED"


class ControllerInterface(ABC):
    """What the app needs from the light/flip/drawer controller (firmware 1.1)."""

    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def set_mode(self, mode: str, colours: str = "W") -> None:
        """OFF, BL, DF or TOP; blocks until OK (includes the flip when needed)."""

    @abstractmethod
    def flip(self, pos: int) -> None: ...

    @abstractmethod
    def flip_test(self, n: int = 5) -> None: ...

    @abstractmethod
    def status(self) -> ControllerStatus: ...

    @abstractmethod
    def on_drawer(self, callback: DrawerCallback) -> Callable[[], None]:
        """Register a drawer callback; returns a function that unregisters it."""

    @abstractmethod
    def servo_raw(self, us: int) -> None: ...

    @abstractmethod
    def set_servo_endpoint(self, pos: int, us: int) -> None: ...

    @abstractmethod
    def firmware_version(self) -> p.IdReply: ...

    @property
    @abstractmethod
    def simulated(self) -> bool: ...

    def __enter__(self) -> ControllerInterface:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class TextController(ControllerInterface):
    """Commands, reply checks and drawer-event fan-out over a line transport."""

    def __init__(self) -> None:
        self._callbacks: list[DrawerCallback] = []
        self._cb_lock = threading.Lock()
        self._cmd_lock = threading.Lock()
        self.last_drawer: p.DrawerState | None = None
        #: Last mode the firmware confirmed ("OFF", "BL", "DF", "TOP RG"), without a round trip.
        self.mode_hint = "OFF"

    @abstractmethod
    def _transact(self, line: str, timeout_s: float) -> p.Reply:
        """Send one command line, return its reply (events are routed separately)."""

    # ------------------------------------------------------------- events
    def on_drawer(self, callback: DrawerCallback) -> Callable[[], None]:
        with self._cb_lock:
            self._callbacks.append(callback)

        def remove() -> None:
            with self._cb_lock:
                if callback in self._callbacks:
                    self._callbacks.remove(callback)

        return remove

    def _dispatch_event(self, event: p.DrawerEvent) -> None:
        self.last_drawer = event.state
        with self._cb_lock:
            callbacks = list(self._callbacks)
        for cb in callbacks:
            try:
                cb(event.state)
            except Exception:
                log.exception("drawer callback failed")

    # ----------------------------------------------------------- commands
    def _command(self, line: str, timeout_s: float = 2.0) -> p.Reply:
        with self._cmd_lock:
            reply = self._transact(line, timeout_s)
        if isinstance(reply, p.ErrReply):
            raise ControllerError(f"{line}: {reply.message}")
        return reply

    def _expect_ok(self, line: str, timeout_s: float = 2.0) -> p.OkReply:
        reply = self._command(line, timeout_s)
        if not isinstance(reply, p.OkReply) or reply.command != p.expected_ok(line):
            raise ControllerError(f"{line}: unexpected reply {reply.raw!r}")
        return reply

    def set_mode(self, mode: str, colours: str = "W") -> None:
        line = p.cmd_mode(mode, colours)
        reply = self._expect_ok(line)
        if reply.detail.upper() != line.removeprefix("MODE ").upper():
            raise ControllerError(f"{line}: unexpected reply {reply.raw!r}")
        self.mode_hint = reply.detail.upper()

    def flip(self, pos: int) -> None:
        self._expect_ok(p.cmd_flip(pos))
        self.mode_hint = "OFF"

    def flip_test(self, n: int = 5) -> None:
        # Two flips per cycle at ~0.7 s each, plus margin.
        self._expect_ok(p.cmd_fliptest(n), timeout_s=2.0 + 1.6 * n)
        self.mode_hint = "OFF"

    def status(self) -> ControllerStatus:
        reply = self._command(p.cmd_status())
        if not isinstance(reply, p.StatusReply):
            raise ControllerError(f"STATUS: unexpected reply {reply.raw!r}")
        if reply.drawer is not None:
            self.last_drawer = reply.drawer
        self.mode_hint = reply.mode
        return ControllerStatus(reply.mode, reply.flip, reply.drawer)

    def servo_raw(self, us: int) -> None:
        self._expect_ok(p.cmd_servo(us))
        self.mode_hint = "OFF"

    def set_servo_endpoint(self, pos: int, us: int) -> None:
        self._expect_ok(p.cmd_set_servo(pos, us))

    def firmware_version(self) -> p.IdReply:
        reply = self._command(p.cmd_id())
        if not isinstance(reply, p.IdReply):
            raise ControllerError(f"ID: unexpected reply {reply.raw!r}")
        return reply
