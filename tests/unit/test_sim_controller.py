"""Build plan 1.4: SimController and the firmware model behind it."""

from __future__ import annotations

import threading

import pytest

from colcount.devices.controller import ControllerError
from colcount.devices.firmware_emulator import FirmwareEmulator
from colcount.devices.sim_controller import SimController


def test_id_and_status_after_open(sim_controller: SimController) -> None:
    v = sim_controller.firmware_version()
    assert (v.revision, v.firmware) == ("revC", "1.1")
    st = sim_controller.status()
    assert (st.mode, st.flip, st.drawer) == ("OFF", 0, "OPEN")
    assert not st.lights_on
    assert not st.drawer_closed
    assert sim_controller.sent[0] == "STATUS"  # driver polls once after connecting


@pytest.mark.parametrize(
    ("mode", "colours", "flip", "channels"),
    [
        ("BL", "W", 0, {"BL"}),
        ("DF", "W", 180, {"DF"}),
        ("TOP", "W", 180, {"W"}),
        ("TOP", "RG", 180, {"R", "G"}),
        ("OFF", "W", 0, set()),
    ],
)
def test_set_mode(
    sim_controller: SimController, mode: str, colours: str, flip: int, channels: set[str]
) -> None:
    sim_controller.set_mode(mode, colours)
    st = sim_controller.status()
    assert st.flip == flip
    on = {k for k, v in sim_controller.emulator.state.channels.items() if v}
    assert on == channels
    assert sim_controller.emulator.state.moved_with_lights_on == 0


def test_mode_hint_tracks_firmware(sim_controller: SimController) -> None:
    sim_controller.set_mode("TOP", "BR")
    assert sim_controller.mode_hint == "TOP RB"
    sim_controller.flip(0)
    assert sim_controller.mode_hint == "OFF"


def test_flip_and_fliptest(sim_controller: SimController) -> None:
    sim_controller.set_mode("BL")
    sim_controller.flip(180)
    st = sim_controller.status()
    assert (st.mode, st.flip) == ("OFF", 180)
    before = sim_controller.emulator.state.flips
    sim_controller.flip_test(3)
    assert sim_controller.emulator.state.flips - before == 6 - 1  # already at 180
    assert sim_controller.status().flip == 0


def test_servo_commands(sim_controller: SimController) -> None:
    sim_controller.set_mode("BL")
    sim_controller.servo_raw(1500)
    st = sim_controller.status()
    assert (st.mode, st.flip) == ("OFF", None)
    sim_controller.set_servo_endpoint(0, 620)
    assert sim_controller.emulator.state.config["servo_us_0"] == 620
    sim_controller.set_mode("BL")
    assert sim_controller.emulator.state.servo_us == 620


def test_err_reply_raises_and_changes_nothing(sim_controller: SimController) -> None:
    sim_controller.set_mode("DF")
    with pytest.raises(ControllerError, match="unknown command"):
        sim_controller._command("BOGUS")
    with pytest.raises(ControllerError, match="must be 400 to 2600"):
        sim_controller._command("SERVO 9999")
    assert sim_controller.status().mode == "DF"


def test_closed_controller_refuses(sim_controller: SimController) -> None:
    sim_controller.close()
    with pytest.raises(ControllerError):
        sim_controller.status()


def test_drawer_events_and_unsubscribe(sim_controller: SimController) -> None:
    events: list[str] = []
    remove = sim_controller.on_drawer(events.append)
    sim_controller.set_drawer(True)
    sim_controller.set_drawer(True)  # no change: no event (firmware reports changes only)
    sim_controller.set_drawer(False)
    remove()
    sim_controller.set_drawer(True)
    assert events == ["CLOSED", "OPEN"]
    assert sim_controller.status().drawer == "CLOSED"


def test_raw_noise_lines_ignored(sim_controller: SimController) -> None:
    events: list[str] = []
    sim_controller.on_drawer(events.append)
    sim_controller.emit_raw("CFU-COUNTER revC fw 1.1")  # reboot banner
    sim_controller.emit_raw("\ufffdjunk")
    sim_controller.emit_raw("EVT DRAWER CLOSED")
    sim_controller.emit_raw("EVT DRAWER CLOSED")  # duplicates reach the trigger as-is
    assert events == ["CLOSED", "CLOSED"]


def test_callback_exception_does_not_stop_others(sim_controller: SimController) -> None:
    got: list[str] = []

    def bad(_: str) -> None:
        raise RuntimeError("boom")

    sim_controller.on_drawer(bad)
    sim_controller.on_drawer(got.append)
    sim_controller.set_drawer(True)
    assert got == ["CLOSED"]


def test_scripted_drawer_sequence(sim_controller: SimController) -> None:
    events: list[str] = []
    done = threading.Event()
    sim_controller.on_drawer(events.append)
    sim_controller.play([(0.01, True), (0.01, False), (0.01, True)], on_done=done.set)
    assert done.wait(2)
    assert events == ["CLOSED", "OPEN", "CLOSED"]


# ------------------------------------------------------------ firmware model
def test_emulator_framing_and_line_limit() -> None:
    fw = FirmwareEmulator(sleep=lambda s: None)
    assert fw.feed("id\r\n") == ["CFU-COUNTER revC fw 1.1"]  # CR then LF: one reply
    assert fw.feed("MODE ") == []
    assert fw.feed("bl\n") == ["OK MODE BL"]
    assert fw.feed("X" * 200 + "\n") == ["ERR line too long (max 128 characters)"]
    assert fw.state.mode == "BL"


@pytest.mark.parametrize(
    ("line", "reply"),
    [
        ("HELLO", "CFU-COUNTER revC fw 1.1"),
        ("OFF", "OK MODE OFF"),
        ("MODE", "OK MODE OFF"),
        ("MODE TOP", "OK MODE TOP W"),
        ("MODE TOP X", "ERR TOP needs R, G, B, W or a combination, e.g. TOP W or TOP RG"),
        ("MODE UV", "ERR unknown mode; use OFF, BL, DF or TOP <R|G|B|W>"),
        ("FLIP 90", "ERR FLIP needs 0 or 180"),
        ("FLIPTEST 0", "ERR FLIPTEST cycles must be 1 to 100, got 0"),
        ("FLIPTEST x", "ERR FLIPTEST cycles must be a whole number, got X"),
        ("SERVO", "ERR SERVO needs one pulse width in us, e.g. SERVO 1500"),
        ("SET SERVO90 1500", "ERR SET needs SERVO0 or SERVO180 and a pulse width in us"),
        ("NOPE", "ERR unknown command (try HELP)"),
    ],
)
def test_emulator_replies_match_firmware(line: str, reply: str) -> None:
    fw = FirmwareEmulator(sleep=lambda s: None)
    assert fw.feed(line + "\n") == [reply]


def test_emulator_never_moves_with_lights_on() -> None:
    fw = FirmwareEmulator(sleep=lambda s: None)
    for line in [
        "MODE BL",
        "MODE DF",
        "MODE BL",
        "MODE TOP RGB",
        "FLIP 0",
        "MODE DF",
        "FLIPTEST 2",
        "MODE BL",
        "SERVO 1500",
        "MODE TOP W",
        "MODE BL",
    ]:
        fw.feed(line + "\n")
    assert fw.state.moved_with_lights_on == 0
