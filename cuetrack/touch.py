"""
XPT2046 resistive touch on the ESP32-2432S028 (CYD): own SPI bus CLK=25 MOSI=32 MISO=39 CS=33, IRQ=36.
read() -> (x, y) in 320x240 screen pixels, or None. Calibration (3 taps) is stored in touch.json.
"""
from machine import Pin, SoftSPI

try:
    import ujson as json
except ImportError:
    import json

CAL_FILE = "touch.json"
# measured on this CYD (rotation=0 landscape): raw Y -> screen X, raw X -> screen Y
cal = {"swap": True, "ax": 280 / 3169, "bx": 20 - 280 * 371 / 3169, "ay": 200 / 2919, "by": 20 - 200 * 629 / 2919}
calibrated = False
last_raw = None

_spi = None
_cs = None
_irq = None
_tx = bytearray(3)
_rx = bytearray(3)


def init():
    global _spi, _cs, _irq, calibrated
    _spi = SoftSPI(baudrate=1000000, polarity=0, phase=0, sck=Pin(25), mosi=Pin(32), miso=Pin(39))
    _cs = Pin(33, Pin.OUT, value=1)
    _irq = Pin(36, Pin.IN)
    try:
        with open(CAL_FILE) as f:
            cal.update(json.load(f))
        calibrated = True
    except Exception:
        calibrated = True                         # measured defaults above; staff can recalibrate


def _sample(cmd):
    _tx[0] = cmd
    _cs(0)
    _spi.write_readinto(_tx, _rx)
    _cs(1)
    return ((_rx[1] << 8) | _rx[2]) >> 3


Z_MIN = 120          # pressure threshold (Z1); light brushes / noise read below this


def pressure():
    return _sample(0xB0)


def raw():
    """Median raw (x, y) of a steady firm press, else None. Uses pressure, not the noisy IRQ line."""
    if _spi is None or pressure() < Z_MIN:
        return None
    _sample(0xD0)                                 # first conversion after switching is unsettled
    xs = []
    ys = []
    for _ in range(7):
        xs.append(_sample(0xD0))
        ys.append(_sample(0x90))
    if pressure() < Z_MIN:                        # finger lifted mid-burst
        return None
    xs.sort()
    ys.sort()
    if xs[5] - xs[1] > 120 or ys[5] - ys[1] > 120:
        return None                               # jittery -> not a clean press
    x, y = xs[3], ys[3]
    if not (100 < x < 4000 and 100 < y < 4000):
        return None
    return x, y


def read():
    global last_raw
    r = raw()
    last_raw = r
    if r is None:
        return None
    u, v = (r[1], r[0]) if cal["swap"] else r
    x = int(cal["ax"] * u + cal["bx"])
    y = int(cal["ay"] * v + cal["by"])
    return min(319, max(0, x)), min(239, max(0, y))


def calibrate(pts):
    """pts = raw readings for screen points (20,20), (300,20), (20,220)."""
    global calibrated
    (u1, v1), (u2, v2), (u3, v3) = pts
    swap = abs(v2 - v1) > abs(u2 - u1)        # moving right changed the 'y' channel -> axes swapped
    if swap:
        u1, v1, u2, v2, u3, v3 = v1, u1, v2, u2, v3, u3
    if abs(u2 - u1) < 800 or abs(v3 - v1) < 600:   # crosses are far apart; tiny spread = bad taps
        return False
    ax = 280 / (u2 - u1)
    ay = 200 / (v3 - v1)
    cal.update(swap=swap, ax=ax, bx=20 - ax * u1, ay=ay, by=20 - ay * v1)
    with open(CAL_FILE, "w") as f:
        json.dump(cal, f)
    calibrated = True
    return True
