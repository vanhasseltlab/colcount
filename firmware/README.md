# Controller firmware (Pico 2, O-16)

## Install (10 minutes, no programming)
1. Download the MicroPython firmware for **Raspberry Pi Pico 2** (RP2350) from micropython.org (Download → Raspberry Pi Pico 2). It is a `.uf2` file.
2. Hold the **BOOTSEL** button on the Pico, plug in the USB cable (O-21), release the button. A drive called `RP2350` appears.
3. Drag the `.uf2` file onto that drive. The Pico restarts.
4. Install **Thonny** (thonny.org). In Thonny: Tools → Options → Interpreter → "MicroPython (Raspberry Pi Pico)".
5. Open `main.py` from this folder in Thonny, then File → Save as… → "Raspberry Pi Pico" → name it `main.py`.
6. Unplug and replug the USB cable. The Pico now starts the firmware automatically.

## Test (Module 6 of the build guide)
In Thonny's shell (or any serial terminal, 115200 baud, line ending LF) type:
```
ID
MODE BL
MODE DF
MODE TOP W
MODE TOP R
MODE OFF
FLIPTEST
STATUS
```
Open and close the drawer: the shell prints `EVT DRAWER OPEN` / `EVT DRAWER CLOSED` and the Pico's green LED follows.

## Servo end positions
The printed end stops in P-06 set the real angle. The servo only needs to push slightly past them:
- `SERVO 600` and `SERVO 2400` move the servo to raw pulse widths (µs).
- If the panel does not reach a stop, increase the range a little (e.g. `SET SERVO0 550`, `SET SERVO180 2450`). Settings are stored in `config.json` on the Pico.
- If the servo buzzes loudly against a stop, reduce the range by 50 µs.

See `command_reference.md` for the full protocol.
