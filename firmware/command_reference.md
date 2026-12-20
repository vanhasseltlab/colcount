# Controller command reference (firmware 1.1)

USB serial (CDC), any baud, commands end with LF. Case-insensitive. Each command returns one line.

| Command | Reply | Effect |
|---|---|---|
| `ID` | `CFU-COUNTER revC fw 1.1` | Identify the device |
| `MODE OFF` | `OK MODE OFF` | All lights off |
| `MODE BL` | `OK MODE BL` | Flip to 0° (light side up), backlight on (ch1) |
| `MODE DF` | `OK MODE DF` | Flip to 180° (black side up), darkfield ring on (ch2) |
| `MODE TOP <colours>` | `OK MODE TOP W` | Flip to 180°, top light on with any of R, G, B, W (e.g. `TOP RG`) |
| `FLIP 0` / `FLIP 180` | `OK FLIP 0` | Move the panel only; lights switch off (mode becomes OFF) even if the panel is already there |
| `FLIPTEST [n]` | `OK FLIPTEST 5 cycles` | Lights off, then flip back and forth n times (default 5, 1 to 100) |
| `STATUS` | `STATUS MODE=BL FLIP=0 DRAWER=CLOSED` | Report state |
| `SERVO <µs>` | `OK SERVO 1500` | Lights off, then raw servo pulse for calibration (400 to 2600 µs) |
| `SET SERVO0 <µs>` / `SET SERVO180 <µs>` | `OK SET …` | Store end-position pulse widths (400 to 2600 µs); the next flip drives to the new value |
| `HELP` | list | n/a |

Unsolicited events: `EVT DRAWER OPEN`, `EVT DRAWER CLOSED` (50 ms debounce).

Errors: a bad or missing argument, an unknown command or a line longer than 128 characters returns one `ERR …` line and changes nothing. The firmware keeps running after any error; an unexpected internal error switches the lights off and replies `ERR internal …`.

## Rules built into the firmware
- Only one light mode at a time; switching modes turns everything off first.
- The panel never moves with lights on (`MODE`, `FLIP`, `FLIPTEST` and `SERVO` all switch the lights off before moving), and `STATUS` always reports the lights that are actually on.
- After power-up: all lights off, panel at 0°.
- Flip takes ~0.7 s (`flip_ms` in `config.json`). The capture software should wait for the `OK` reply before exposing.

## Suggested capture sequence (for the software team)
1. Wait for `EVT DRAWER CLOSED`.
2. For each requested mode: send `MODE …`, wait for `OK`, wait 100 ms for the LEDs to settle, capture with the fixed exposure for that mode.
3. Send `MODE OFF`. Save images with plate ID, mode, exposure, gain, time, firmware version.
