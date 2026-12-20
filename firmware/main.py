# CFU counter rev C - controller firmware 1.1 (MicroPython, Raspberry Pi Pico 2 / RP2350)
# Install: see firmware/README.md. Commands: see command_reference.md.
#
# Pin map (screw-terminal board O-17):
#   GP0 ch1 backlight  GP1 ch2 darkfield  GP2 ch3 red  GP3 ch4 green  GP4 ch5 blue  GP5 ch6 white
#   GP6 servo signal (O-19)               GP7 drawer Hall sensor (O-31), active low
import sys, time, json
from machine import Pin, PWM

VERSION = "CFU-COUNTER revC fw 1.1"
CFG_FILE = "config.json"
CFG = {"servo_us_0": 600, "servo_us_180": 2400, "flip_ms": 700}   # end stops in P-06 set the real angle
SERVO_MIN_US, SERVO_MAX_US = 400, 2600   # accepted range for SERVO / SET SERVO0|SERVO180
FLIPTEST_MAX = 100
MAX_LINE = 128                            # longer input lines are discarded with an ERR

try:
    with open(CFG_FILE) as f:
        CFG.update(json.load(f))
except Exception:
    pass

def save_cfg():
    with open(CFG_FILE, "w") as f:
        json.dump(CFG, f)

CH = {name: Pin(gp, Pin.OUT, value=0) for name, gp in
      (("BL", 0), ("DF", 1), ("R", 2), ("G", 3), ("B", 4), ("W", 5))}
servo = PWM(Pin(6)); servo.freq(50)
drawer = Pin(7, Pin.IN, Pin.PULL_UP)
led = Pin("LED", Pin.OUT)

state = {"mode": "OFF", "flip": None, "drawer": None}

def all_off():
    for p in CH.values():
        p.value(0)

def servo_us(us):
    servo.duty_ns(int(us) * 1000)

def lights_off():
    """Switch every channel off and record it, so STATUS never reports a mode whose lights are off."""
    all_off()
    state["mode"] = "OFF"

def int_arg(text, lo, hi, what):
    """Parse an integer argument in [lo, hi]; raise ValueError with a readable message otherwise."""
    try:
        v = int(text)
    except ValueError:
        raise ValueError("%s must be a whole number, got %s" % (what, text))
    if not lo <= v <= hi:
        raise ValueError("%s must be %d to %d, got %d" % (what, lo, hi, v))
    return v

def flip(pos, wait=True):
    """pos 0 = light side up (backlight), 180 = black side up (darkfield / top light)."""
    if state["flip"] == pos:
        return
    lights_off()                    # never move the panel with lights on
    servo_us(CFG["servo_us_0"] if pos == 0 else CFG["servo_us_180"])
    if wait:
        time.sleep_ms(CFG["flip_ms"])
    state["flip"] = pos

def set_mode(words):
    m = words[0] if words else "OFF"
    if m == "OFF":
        lights_off(); return "OK MODE OFF"
    if m == "BL":
        flip(0); all_off(); CH["BL"].value(1); state["mode"] = "BL"; return "OK MODE BL"
    if m == "DF":
        flip(180); all_off(); CH["DF"].value(1); state["mode"] = "DF"; return "OK MODE DF"
    if m == "TOP":
        colours = "".join(words[1:]) if len(words) > 1 else "W"
        if not colours or any(c not in "RGBW" for c in colours):
            return "ERR TOP needs R, G, B, W or a combination, e.g. TOP W or TOP RG"
        flip(180); all_off()
        for c in colours:
            CH[c].value(1)
        state["mode"] = "TOP " + colours; return "OK MODE TOP " + colours
    return "ERR unknown mode; use OFF, BL, DF or TOP <R|G|B|W>"

def flip_test(n=5):
    for i in range(n):
        flip(180); flip(0)
    return "OK FLIPTEST %d cycles" % n

def status():
    return "STATUS MODE=%s FLIP=%s DRAWER=%s" % (state["mode"], state["flip"], state["drawer"])

def handle(line):
    w = line.strip().upper().split()
    if not w:
        return None
    cmd, args = w[0], w[1:]
    if cmd in ("ID", "HELLO"):
        return VERSION
    if cmd == "MODE":
        return set_mode(args)
    if cmd == "OFF":
        return set_mode(["OFF"])
    if cmd == "FLIP":
        if len(args) != 1 or args[0] not in ("0", "180"):
            return "ERR FLIP needs 0 or 180"
        lights_off()                # lights off even when the panel is already there
        flip(int(args[0])); return "OK FLIP " + args[0]
    if cmd == "FLIPTEST":
        n = int_arg(args[0], 1, FLIPTEST_MAX, "FLIPTEST cycles") if args else 5
        lights_off()
        return flip_test(n)
    if cmd == "STATUS":
        return status()
    if cmd == "SERVO":                                # raw pulse for calibration
        if len(args) != 1:
            return "ERR SERVO needs one pulse width in us, e.g. SERVO 1500"
        us = int_arg(args[0], SERVO_MIN_US, SERVO_MAX_US, "SERVO pulse (us)")
        lights_off()                # the panel moves, so lights go off first
        servo_us(us); state["flip"] = None; return "OK SERVO %d" % us
    if cmd == "SET":
        if len(args) != 2 or args[0] not in ("SERVO0", "SERVO180"):
            return "ERR SET needs SERVO0 or SERVO180 and a pulse width in us"
        us = int_arg(args[1], SERVO_MIN_US, SERVO_MAX_US, args[0] + " pulse (us)")
        key = "servo_us_0" if args[0] == "SERVO0" else "servo_us_180"
        CFG[key] = us; save_cfg()
        state["flip"] = None        # next FLIP/MODE re-drives the servo to the new end position
        return "OK SET %s %d" % (args[0], us)
    if cmd == "HELP":
        return "Commands: ID, MODE OFF|BL|DF|TOP <RGBW>, FLIP 0|180, FLIPTEST [n], STATUS, SERVO <us>, SET SERVO0|SERVO180 <us>"
    return "ERR unknown command (try HELP)"

# ----------------------------------------------------------------- main loop
all_off()
flip(0)
print(VERSION)
try:
    import select
    poll = select.poll(); poll.register(sys.stdin, select.POLLIN)
except Exception:
    poll = None

buf = ""
overflow = False
last_drawer, stable_since = None, time.ticks_ms()
while True:
    # drawer sensor with 50 ms debounce, reported as events
    v = drawer.value()
    if v != last_drawer:
        last_drawer, stable_since = v, time.ticks_ms()
    elif time.ticks_diff(time.ticks_ms(), stable_since) > 50:
        d = "CLOSED" if v == 0 else "OPEN"
        if d != state["drawer"]:
            state["drawer"] = d
            print("EVT DRAWER " + d)
            led.value(1 if d == "CLOSED" else 0)
    # serial commands
    if poll and poll.poll(10):
        ch = sys.stdin.read(1)
        if ch in ("\n", "\r"):
            line, buf = buf, ""
            if overflow:
                overflow = False
                reply = "ERR line too long (max %d characters)" % MAX_LINE
            else:
                try:
                    reply = handle(line)
                except ValueError as e:
                    reply = "ERR " + str(e)
                except Exception as e:      # never let one bad command stop the firmware
                    all_off(); state["mode"] = "OFF"
                    reply = "ERR internal %s: %s (lights off)" % (type(e).__name__, e)
            if reply:
                print(reply)
        elif len(buf) >= MAX_LINE:
            overflow = True
        else:
            buf += ch
    else:
        time.sleep_ms(10)
