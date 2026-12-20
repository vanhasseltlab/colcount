# CFU counter rev B - controller firmware (MicroPython, Raspberry Pi Pico 2 / RP2350)
# Install: see 07_electronics/firmware/README.md. Commands: see command_reference.md.
#
# Pin map (screw-terminal board O-17):
#   GP0 ch1 backlight  GP1 ch2 darkfield  GP2 ch3 red  GP3 ch4 green  GP4 ch5 blue  GP5 ch6 white
#   GP6 servo signal (O-19)               GP7 drawer Hall sensor (O-31), active low
import sys, time, json
from machine import Pin, PWM

VERSION = "CFU-COUNTER revB fw 1.0"
CFG_FILE = "config.json"
CFG = {"servo_us_0": 600, "servo_us_180": 2400, "flip_ms": 700}   # end stops in P-06 set the real angle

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

def flip(pos, wait=True):
    """pos 0 = light side up (backlight), 180 = black side up (darkfield / top light)."""
    if state["flip"] == pos:
        return
    all_off()                       # never move the panel with lights on
    servo_us(CFG["servo_us_0"] if pos == 0 else CFG["servo_us_180"])
    if wait:
        time.sleep_ms(CFG["flip_ms"])
    state["flip"] = pos

def set_mode(words):
    m = words[0] if words else "OFF"
    if m == "OFF":
        all_off(); state["mode"] = "OFF"; return "OK MODE OFF"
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
    if cmd == "FLIP" and args and args[0] in ("0", "180"):
        flip(int(args[0])); return "OK FLIP " + args[0]
    if cmd == "FLIPTEST":
        return flip_test(int(args[0]) if args else 5)
    if cmd == "STATUS":
        return status()
    if cmd == "SERVO" and args:                       # raw pulse for calibration
        servo_us(int(args[0])); state["flip"] = None; return "OK SERVO " + args[0]
    if cmd == "SET" and len(args) == 2 and args[0] in ("SERVO0", "SERVO180"):
        key = "servo_us_0" if args[0] == "SERVO0" else "servo_us_180"
        CFG[key] = int(args[1]); save_cfg(); return "OK SET %s %s" % (args[0], args[1])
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
            reply = handle(buf); buf = ""
            if reply:
                print(reply)
        else:
            buf += ch
    else:
        time.sleep_ms(10)
