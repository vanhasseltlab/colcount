"""Python model of firmware 1.1 (``firmware/main.py``), line in, line out.

Used by :class:`~colcount.devices.sim_controller.SimController` and to test
the serial driver without a Pico. Keep it in step with ``firmware/main.py``:
same replies, same rules (lights off before any movement, one mode at a time,
128-character line limit, ERR without side effects).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

VERSION = "CFU-COUNTER revC fw 1.1"
SERVO_MIN_US, SERVO_MAX_US = 400, 2600
FLIPTEST_MAX = 100
MAX_LINE = 128
HELP = (
    "Commands: ID, MODE OFF|BL|DF|TOP <RGBW>, FLIP 0|180, FLIPTEST [n], STATUS, "
    "SERVO <us>, SET SERVO0|SERVO180 <us>"
)


@dataclass
class EmulatorState:
    mode: str = "OFF"
    flip: int | None = None
    drawer: str | None = None
    channels: dict[str, bool] = field(
        default_factory=lambda: dict.fromkeys(("BL", "DF", "R", "G", "B", "W"), False)
    )
    config: dict[str, int] = field(
        default_factory=lambda: {"servo_us_0": 600, "servo_us_180": 2400, "flip_ms": 700}
    )
    servo_us: int | None = None
    flips: int = 0  # number of physical moves, for tests
    moved_with_lights_on: int = 0  # must stay 0


class FirmwareEmulator:
    """Feed it characters; it returns reply lines, exactly like the firmware main loop."""

    def __init__(self, sleep: Callable[[float], None] = time.sleep) -> None:
        self.state = EmulatorState()
        self._sleep = sleep
        self._buf = ""
        self._overflow = False
        self._all_off()
        self._flip(0)

    def boot_line(self) -> str:
        return VERSION

    # --------------------------------------------------------- hardware
    def _all_off(self) -> None:
        for k in self.state.channels:
            self.state.channels[k] = False

    def _lights_off(self) -> None:
        self._all_off()
        self.state.mode = "OFF"

    def _servo(self, us: int) -> None:
        if any(self.state.channels.values()):
            self.state.moved_with_lights_on += 1
        self.state.servo_us = us

    def _flip(self, pos: int) -> None:
        if self.state.flip == pos:
            return
        self._lights_off()
        cfg = self.state.config
        self._servo(cfg["servo_us_0"] if pos == 0 else cfg["servo_us_180"])
        self._sleep(cfg["flip_ms"] / 1000.0)
        self.state.flip = pos
        self.state.flips += 1

    def set_drawer(self, closed: bool) -> str | None:
        """Sensor change after debounce; returns the event line, or None if unchanged."""
        d = "CLOSED" if closed else "OPEN"
        if d == self.state.drawer:
            return None
        self.state.drawer = d
        return "EVT DRAWER " + d

    # --------------------------------------------------------- commands
    @staticmethod
    def _int_arg(text: str, lo: int, hi: int, what: str) -> int:
        try:
            v = int(text)
        except ValueError:
            raise ValueError(f"{what} must be a whole number, got {text}") from None
        if not lo <= v <= hi:
            raise ValueError(f"{what} must be {lo} to {hi}, got {v}")
        return v

    def _set_mode(self, words: list[str]) -> str:
        m = words[0] if words else "OFF"
        ch = self.state.channels
        if m == "OFF":
            self._lights_off()
            return "OK MODE OFF"
        if m == "BL":
            self._flip(0)
            self._all_off()
            ch["BL"] = True
            self.state.mode = "BL"
            return "OK MODE BL"
        if m == "DF":
            self._flip(180)
            self._all_off()
            ch["DF"] = True
            self.state.mode = "DF"
            return "OK MODE DF"
        if m == "TOP":
            colours = "".join(words[1:]) if len(words) > 1 else "W"
            if not colours or any(c not in "RGBW" for c in colours):
                return "ERR TOP needs R, G, B, W or a combination, e.g. TOP W or TOP RG"
            self._flip(180)
            self._all_off()
            for c in colours:
                ch[c] = True
            self.state.mode = "TOP " + colours
            return "OK MODE TOP " + colours
        return "ERR unknown mode; use OFF, BL, DF or TOP <R|G|B|W>"

    def _status(self) -> str:
        s = self.state
        return f"STATUS MODE={s.mode} FLIP={s.flip} DRAWER={s.drawer}"

    def handle(self, line: str) -> str | None:
        w = line.strip().upper().split()
        if not w:
            return None
        cmd, args = w[0], w[1:]
        if cmd in ("ID", "HELLO"):
            return VERSION
        if cmd == "MODE":
            return self._set_mode(args)
        if cmd == "OFF":
            return self._set_mode(["OFF"])
        if cmd == "FLIP":
            if len(args) != 1 or args[0] not in ("0", "180"):
                return "ERR FLIP needs 0 or 180"
            self._lights_off()
            self._flip(int(args[0]))
            return "OK FLIP " + args[0]
        if cmd == "FLIPTEST":
            n = self._int_arg(args[0], 1, FLIPTEST_MAX, "FLIPTEST cycles") if args else 5
            self._lights_off()
            for _ in range(n):
                self._flip(180)
                self._flip(0)
            return f"OK FLIPTEST {n} cycles"
        if cmd == "STATUS":
            return self._status()
        if cmd == "SERVO":
            if len(args) != 1:
                return "ERR SERVO needs one pulse width in us, e.g. SERVO 1500"
            us = self._int_arg(args[0], SERVO_MIN_US, SERVO_MAX_US, "SERVO pulse (us)")
            self._lights_off()
            self._servo(us)
            self.state.flip = None
            return f"OK SERVO {us}"
        if cmd == "SET":
            if len(args) != 2 or args[0] not in ("SERVO0", "SERVO180"):
                return "ERR SET needs SERVO0 or SERVO180 and a pulse width in us"
            us = self._int_arg(args[1], SERVO_MIN_US, SERVO_MAX_US, args[0] + " pulse (us)")
            key = "servo_us_0" if args[0] == "SERVO0" else "servo_us_180"
            self.state.config[key] = us
            self.state.flip = None
            return f"OK SET {args[0]} {us}"
        if cmd == "HELP":
            return HELP
        return "ERR unknown command (try HELP)"

    def feed(self, text: str) -> list[str]:
        """Characters from the host; returns reply lines (main-loop framing)."""
        replies: list[str] = []
        for ch in text:
            if ch in ("\n", "\r"):
                line, self._buf = self._buf, ""
                if self._overflow:
                    self._overflow = False
                    reply: str | None = f"ERR line too long (max {MAX_LINE} characters)"
                else:
                    try:
                        reply = self.handle(line)
                    except ValueError as e:
                        reply = "ERR " + str(e)
                    except Exception as e:
                        self._lights_off()
                        reply = f"ERR internal {type(e).__name__}: {e} (lights off)"
                if reply:
                    replies.append(reply)
            elif len(self._buf) >= MAX_LINE:
                self._overflow = True
            else:
                self._buf += ch
        return replies
