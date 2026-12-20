"""Build plan 1.4: protocol parsing, including partial lines and noise."""

from __future__ import annotations

import pytest

from colcount.devices import protocol as p


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            "CFU-COUNTER revC fw 1.1",
            p.IdReply("CFU-COUNTER", "revC", "1.1", "CFU-COUNTER revC fw 1.1"),
        ),
        (
            "cfu-counter revC fw 1.2",
            p.IdReply("CFU-COUNTER", "revC", "1.2", "cfu-counter revC fw 1.2"),
        ),
        ("OK MODE OFF", p.OkReply("MODE", "OFF", "OK MODE OFF")),
        ("OK MODE TOP RG", p.OkReply("MODE", "TOP RG", "OK MODE TOP RG")),
        ("OK FLIP 180", p.OkReply("FLIP", "180", "OK FLIP 180")),
        ("OK FLIPTEST 5 cycles", p.OkReply("FLIPTEST", "5 cycles", "OK FLIPTEST 5 cycles")),
        ("OK SERVO 1500", p.OkReply("SERVO", "1500", "OK SERVO 1500")),
        ("OK SET SERVO0 610", p.OkReply("SET", "SERVO0 610", "OK SET SERVO0 610")),
        ("ERR FLIP needs 0 or 180", p.ErrReply("FLIP needs 0 or 180", "ERR FLIP needs 0 or 180")),
        (
            "ERR internal OSError: x (lights off)",
            p.ErrReply("internal OSError: x (lights off)", "ERR internal OSError: x (lights off)"),
        ),
        (
            "STATUS MODE=BL FLIP=0 DRAWER=CLOSED",
            p.StatusReply("BL", 0, "CLOSED", "STATUS MODE=BL FLIP=0 DRAWER=CLOSED"),
        ),
        (
            "STATUS MODE=TOP RGW FLIP=180 DRAWER=OPEN",
            p.StatusReply("TOP RGW", 180, "OPEN", "STATUS MODE=TOP RGW FLIP=180 DRAWER=OPEN"),
        ),
        (
            "STATUS MODE=OFF FLIP=None DRAWER=None",
            p.StatusReply("OFF", None, None, "STATUS MODE=OFF FLIP=None DRAWER=None"),
        ),
        ("EVT DRAWER OPEN", p.DrawerEvent("OPEN", "EVT DRAWER OPEN")),
        ("EVT DRAWER CLOSED", p.DrawerEvent("CLOSED", "EVT DRAWER CLOSED")),
        ("  EVT DRAWER CLOSED  ", p.DrawerEvent("CLOSED", "EVT DRAWER CLOSED")),
    ],
)
def test_parse_known_lines(line: str, expected: p.Message) -> None:
    assert p.parse_line(line) == expected


def test_parse_help() -> None:
    msg = p.parse_line("Commands: ID, MODE OFF|BL|DF|TOP <RGBW>, FLIP 0|180")
    assert isinstance(msg, p.HelpReply)


@pytest.mark.parametrize(
    "line",
    [
        "",
        "garbage \ufffd\ufffd",
        "STATUS MODE=XX FLIP=0 DRAWER=OPEN",
        "STATUS MODE=BL FLIP=90 DRAWER=OPEN",
        "STATUS MODE=BL FLIP=0",
        "EVT DRAWER AJAR",
        "EVT SOMETHING",
        "OKAY",
        "MicroPython v1.24 on 2026-01-01",
    ],
)
def test_parse_noise_is_unknown(line: str) -> None:
    assert isinstance(p.parse_line(line), p.UnknownLine)


def test_splitter_partial_lines() -> None:
    s = p.LineSplitter()
    assert s.feed(b"OK MO") == []
    assert s.pending == "OK MO"
    assert s.feed(b"DE BL\r\nEVT DRA") == ["OK MODE BL"]
    assert s.feed(b"WER CLOSED\n") == ["EVT DRAWER CLOSED"]
    assert s.pending == ""


def test_splitter_terminators_and_blank_lines() -> None:
    s = p.LineSplitter()
    assert s.feed("A\rB\nC\r\n\r\n\nD") == ["A", "B", "C"]
    assert s.feed("\n") == ["D"]


def test_splitter_noise_bytes() -> None:
    s = p.LineSplitter()
    lines = s.feed(b"\x00\x1b[0m\xffOK MODE OFF\x07\n")
    assert len(lines) == 1
    assert lines[0].endswith("OK MODE OFF") or "OK MODE OFF" in lines[0]
    assert isinstance(p.parse_line(lines[0]), p.UnknownLine)  # leading junk: not trusted


def test_splitter_utf8_split_across_reads() -> None:
    s = p.LineSplitter()
    data = "ERR SERVO pulse (µs)\n".encode()
    i = data.index("µ".encode()) + 1  # cut inside the two-byte character
    assert s.feed(data[:i]) == []
    assert s.feed(data[i:]) == ["ERR SERVO pulse (µs)"]


def test_splitter_discards_runaway_line() -> None:
    s = p.LineSplitter(max_line=16)
    assert s.feed("X" * 100 + "\nOK MODE OFF\n") == ["OK MODE OFF"]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (("OFF",), "MODE OFF"),
        (("bl",), "MODE BL"),
        (("DF",), "MODE DF"),
        (("TOP",), "MODE TOP W"),
        (("TOP", "wgr"), "MODE TOP RGW"),
    ],
)
def test_cmd_mode(args: tuple[str, ...], expected: str) -> None:
    assert p.cmd_mode(*args) == expected


@pytest.mark.parametrize(
    "call",
    [
        lambda: p.cmd_mode("UV"),
        lambda: p.cmd_mode("TOP", "X"),
        lambda: p.cmd_mode("TOP", ""),
        lambda: p.cmd_flip(90),
        lambda: p.cmd_fliptest(0),
        lambda: p.cmd_fliptest(101),
        lambda: p.cmd_servo(300),
        lambda: p.cmd_set_servo(90, 1500),
        lambda: p.cmd_set_servo(0, 3000),
    ],
)
def test_bad_commands_rejected_before_sending(call: object) -> None:
    with pytest.raises(ValueError):
        call()  # type: ignore[operator]


def test_commands_fit_firmware_line_limit() -> None:
    for cmd in [p.cmd_mode("TOP", "RGBW"), p.cmd_set_servo(180, 2600), p.cmd_fliptest(100)]:
        assert len(cmd) <= p.MAX_COMMAND_LINE
