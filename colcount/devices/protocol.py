"""Controller text protocol, firmware 1.1 (architecture §7, firmware/command_reference.md).

Pure functions and small classes, no I/O: framing a byte stream into lines,
parsing reply and event lines, and formatting commands. Shared by the real
driver (pyserial) and the simulator.
"""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass
from typing import Literal

DrawerState = Literal["OPEN", "CLOSED"]
FlipPos = Literal[0, 180]
MAX_COMMAND_LINE = 128  # firmware limit
TOP_COLOURS = "RGBW"


@dataclass(frozen=True)
class IdReply:
    model: str
    revision: str
    firmware: str
    raw: str


@dataclass(frozen=True)
class OkReply:
    command: str  # first word after OK, e.g. "MODE", "FLIP", "FLIPTEST"
    detail: str  # rest of the line, e.g. "BL", "TOP RG", "5 cycles"
    raw: str


@dataclass(frozen=True)
class ErrReply:
    message: str
    raw: str


@dataclass(frozen=True)
class StatusReply:
    mode: str  # "OFF", "BL", "DF" or "TOP <colours>"
    flip: int | None  # None after a raw SERVO move or SET, until the next flip
    drawer: DrawerState | None  # None until the firmware has read the sensor once
    raw: str


@dataclass(frozen=True)
class HelpReply:
    text: str
    raw: str


@dataclass(frozen=True)
class DrawerEvent:
    state: DrawerState
    raw: str


@dataclass(frozen=True)
class UnknownLine:
    raw: str


Message = IdReply | OkReply | ErrReply | StatusReply | HelpReply | DrawerEvent | UnknownLine
Reply = IdReply | OkReply | ErrReply | StatusReply | HelpReply

_ID_RE = re.compile(r"^(CFU-COUNTER)\s+(rev\S+)\s+fw\s+(\S+)$", re.IGNORECASE)
_STATUS_RE = re.compile(
    r"^STATUS\s+MODE=(?P<mode>.+?)\s+FLIP=(?P<flip>\S+)\s+DRAWER=(?P<drawer>\S+)$",
    re.IGNORECASE,
)
_EVT_RE = re.compile(r"^EVT\s+DRAWER\s+(OPEN|CLOSED)$", re.IGNORECASE)
_MODE_RE = re.compile(r"^(OFF|BL|DF|TOP [RGBW]+)$")


def parse_line(line: str) -> Message:
    """Parse one line (without its terminator). Never raises."""
    text = line.strip()
    upper = text.upper()
    if m := _ID_RE.match(text):
        return IdReply(m.group(1).upper(), m.group(2), m.group(3), text)
    if m := _EVT_RE.match(text):
        return DrawerEvent(m.group(1).upper(), text)  # type: ignore[arg-type]
    if m := _STATUS_RE.match(text):
        mode = " ".join(m.group("mode").upper().split())
        flip_txt = m.group("flip").upper()
        drawer_txt = m.group("drawer").upper()
        if (
            _MODE_RE.match(mode)
            and flip_txt in ("0", "180", "NONE")
            and drawer_txt in ("OPEN", "CLOSED", "NONE")
        ):
            return StatusReply(
                mode=mode,
                flip=None if flip_txt == "NONE" else int(flip_txt),
                drawer=None if drawer_txt == "NONE" else drawer_txt,  # type: ignore[arg-type]
                raw=text,
            )
        return UnknownLine(text)
    if upper == "OK" or upper.startswith("OK "):
        rest = text[2:].strip()
        command, _, detail = rest.partition(" ")
        return OkReply(command.upper(), detail.strip(), text)
    if upper == "ERR" or upper.startswith("ERR "):
        return ErrReply(text[3:].strip(), text)
    if upper.startswith("COMMANDS:"):
        return HelpReply(text, text)
    return UnknownLine(text)


class LineSplitter:
    """Frame a noisy byte or text stream into lines.

    Accepts LF, CR and CRLF; keeps partial lines until the rest arrives;
    decodes bytes as UTF-8 with replacement; drops control characters and
    empty lines; a run-on line longer than ``max_line`` is discarded.
    """

    def __init__(self, max_line: int = 1024) -> None:
        self._buf: list[str] = []
        self._len = 0
        self._overflow = False
        self._max = max_line
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def feed(self, data: bytes | str) -> list[str]:
        text = self._decoder.decode(data) if isinstance(data, bytes) else data
        lines: list[str] = []
        for ch in text:
            if ch in "\r\n":
                if not self._overflow and self._len:
                    line = "".join(self._buf).strip()
                    if line:
                        lines.append(line)
                self._buf.clear()
                self._len = 0
                self._overflow = False
            elif ch == "\t" or (ch >= " " and ch != "\x7f"):
                if self._len >= self._max:
                    self._overflow = True
                    continue
                self._buf.append(ch)
                self._len += 1
        return lines

    @property
    def pending(self) -> str:
        return "".join(self._buf)


# ------------------------------------------------------------------ commands
def cmd_id() -> str:
    return "ID"


def cmd_status() -> str:
    return "STATUS"


def cmd_mode(mode: str, colours: str = "W") -> str:
    mode = mode.upper()
    if mode in ("OFF", "BL", "DF"):
        return f"MODE {mode}"
    if mode == "TOP":
        colours = colours.upper()
        if not colours or any(c not in TOP_COLOURS for c in colours):
            raise ValueError(f"TOP colours must be a combination of R, G, B, W, got {colours!r}")
        # Firmware ignores repeats; keep a canonical order.
        canonical = "".join(c for c in TOP_COLOURS if c in colours)
        return f"MODE TOP {canonical}"
    raise ValueError(f"unknown mode {mode!r}; use OFF, BL, DF or TOP")


def cmd_flip(pos: int) -> str:
    if pos not in (0, 180):
        raise ValueError("flip position must be 0 or 180")
    return f"FLIP {pos}"


def cmd_fliptest(n: int = 5) -> str:
    if not 1 <= n <= 100:
        raise ValueError("FLIPTEST cycles must be 1 to 100")
    return f"FLIPTEST {n}"


def cmd_servo(us: int) -> str:
    if not 400 <= us <= 2600:
        raise ValueError("servo pulse must be 400 to 2600 µs")
    return f"SERVO {us}"


def cmd_set_servo(pos: int, us: int) -> str:
    if pos not in (0, 180):
        raise ValueError("servo end position must be 0 or 180")
    if not 400 <= us <= 2600:
        raise ValueError("servo pulse must be 400 to 2600 µs")
    return f"SET SERVO{pos} {us}"


def expected_ok(command: str) -> str:
    """The OK reply's command word for a command line (``MODE BL`` -> ``MODE``)."""
    word = command.split()[0].upper()
    return "MODE" if word == "OFF" else word
