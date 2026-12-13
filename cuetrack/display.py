"""
CueTrack table screen: 2.4" 240x320 ST7789 colour TFT on the ESP32 (see st7789.py for wiring).
Same API as the OLED display.py, so cuetrack.py drives it unchanged:
    init() boot(text) state(mode, hold_ms) set_online(ok, rssi) lock(reason) unlock()
    message(title, l1, l2, ms) set_info(json) save_qr(hex) tick()
Table info (name, paybill, account, price) comes from the dashboard via MQTT "DISP:{json}"
and is saved to display.json; the pay QR is qr.bin (built on the PC by make_qr.py).
"""
import time

try:
    import ujson as json
except ImportError:
    import json

from st7789 import H, W, rgb

INFO_FILE = "display.json"
QR_FILE = "qr.bin"
info = {"name": "Table", "paybill": "", "acc": "", "price": 0, "cur": "KES"}
fw = ""                 # firmware version, set by cuetrack.py; shown small at the bottom of the idle screen


def _fw_line(y):
    if fw:
        v = str(fw)
        tft.center(v if v[:1] in "vV" else "v" + v, y, MUTED, BG, 1)

# palette: billiard felt, brass, cream
BG = rgb(6, 32, 24)
FELT = rgb(11, 64, 46)
BRASS = rgb(214, 175, 88)
CREAM = rgb(246, 238, 218)
MUTED = rgb(132, 168, 150)
WHITE = 0xFFFF
BLACK = 0x0000
AMBER = rgb(244, 164, 44)
GREEN = rgb(64, 204, 124)
RED = rgb(200, 44, 40)
RED_DK = rgb(96, 16, 18)

tft = None
mode = "BOOT"           # BOOT, IDLE, RELEASE, PLAY, OFFLINE, LOCKED
mode_since = 0
release_ms = 0
msg = ("", "", "")
msg_until = 0
online = False
rssi = 0
lock_reason = ""
_dirty = True
_last_draw = 0
_drawn = None           # key of the screen currently on the panel (static parts drawn once)
_last_val = None        # last value drawn in the changing area (timer / countdown)
_qr_rows = None
_qr_size = 0
_qr_loaded = False


# ---------- setup ----------
def init(*_a, **_k):
    global tft
    load_info()
    try:
        from st7789 import ST7789
        tft = ST7789()
        tft.fill(BG)
        print("TFT ready: ST7789 %dx%d" % (W, H))
        return True
    except Exception as e:
        print("TFT disabled:", e)
        tft = None
        return False


def load_info():
    try:
        with open(INFO_FILE) as f:
            info.update(json.load(f))
    except Exception:
        pass


def set_info(text):
    """DISP:{"name":"Table 1","paybill":"174379","acc":"DTCT01","price":50,"cur":"KES"}"""
    c = json.loads(text)
    c = {k.lower(): v for k, v in c.items()}
    if "qrbin" in c:
        save_qr(c["qrbin"])
    changed = False
    for k in ("name", "paybill", "acc", "price", "cur"):
        if k in c and c[k] != info.get(k):
            info[k] = c[k]
            changed = True
    if changed:
        with open(INFO_FILE, "w") as f:
            json.dump(info, f)
    _repaint()


def save_qr(hexdata):
    import ubinascii
    with open(QR_FILE, "wb") as f:
        f.write(ubinascii.unhexlify(hexdata))
    _qr_load()
    _repaint()


def _qr_load():
    global _qr_rows, _qr_size, _qr_loaded
    _qr_loaded = True
    try:
        with open(QR_FILE, "rb") as f:
            d = f.read()
        _qr_size = d[0]
        _qr_rows = memoryview(d)[1:]
        print("QR loaded: %dx%d" % (_qr_size, _qr_size))
    except OSError:
        _qr_rows = None
        print("No qr.bin: idle screen shows text")


# ---------- state changes (called from cuetrack.py) ----------
def _repaint():
    global _dirty, _drawn
    _dirty = True
    _drawn = None


def state(new_mode, hold_ms=0):
    global mode, mode_since, release_ms
    mode = new_mode
    mode_since = time.ticks_ms()
    if new_mode == "RELEASE":
        release_ms = hold_ms
    _repaint()


def set_online(ok, signal=0):
    global online, rssi
    changed = ok != online or _bars(signal, ok) != _bars(rssi, online)
    online, rssi = ok, signal
    if mode == "LOCKED":
        pass
    elif not ok and mode in ("IDLE", "PLAY"):
        state("OFFLINE")
    elif ok and mode in ("OFFLINE", "BOOT"):
        state("IDLE")
    elif changed and tft and _drawn and _drawn in ("IDLE", "PLAY", "RELEASE") and not msg_until:
        _wifi(206, 12)


def lock(reason=""):
    global lock_reason
    lock_reason = reason
    state("LOCKED")


def unlock():
    state("IDLE")


def message(title, line1="", line2="", ms=3000):
    """Temporary banner, then back to the previous screen."""
    global msg, msg_until, _dirty
    msg = (title, line1, line2)
    msg_until = time.ticks_add(time.ticks_ms(), ms)
    _dirty = True


def boot(step_text):
    global _drawn
    if not tft:
        return
    if _drawn != "BOOT":
        _drawn = "BOOT"
        tft.fill(BG)
        _ball(120, 110, 40)
        tft.text("Cue", 48, 170, CREAM, BG, 3)
        tft.text("Track", 120, 170, BRASS, BG, 3)
    tft.fill_rect(0, 220, W, 16, BG)
    tft.center(step_text, 220, MUTED, BG, 2)


# ---------- main loop hook ----------
def tick():
    """Redraw when something changed, or once a second for the timers."""
    global _last_draw, _dirty
    if not tft:
        return
    now = time.ticks_ms()
    timed = mode in ("RELEASE", "PLAY") or msg_until
    if not _dirty and not (timed and time.ticks_diff(now, _last_draw) >= 1000):
        return
    _last_draw = now
    _dirty = False
    try:
        _draw(now)
    except Exception as e:
        print("TFT draw failed:", e)


# ---------- drawing ----------
def _draw(now):
    global msg_until, _drawn
    if msg_until:
        if time.ticks_diff(msg_until, now) > 0:
            if _drawn != "MSG":
                _scr_message(*msg)
            return
        msg_until = 0
        _drawn = None
    el = time.ticks_diff(now, mode_since)
    if mode == "RELEASE":
        left = release_ms - el
        if left <= 0:
            state("PLAY")
            return _draw(now)
        return _scr_release(left)
    if mode == "PLAY":
        if el > 90 * 60000:            # no END received: back to idle after 90 min
            state("IDLE")
            return _draw(now)
        return _scr_play(el // 1000)
    if mode == "OFFLINE":
        return _scr_offline()
    if mode == "LOCKED":
        return _scr_locked()
    return _scr_idle()


def _begin(key):
    """True when the static parts of screen `key` must be drawn."""
    global _drawn, _last_val
    if _drawn == key:
        return False
    _drawn = key
    _last_val = None
    return True


def _bars(signal, ok):
    return 0 if not ok else 3 if signal > -60 else 2 if signal > -75 else 1


def _wifi(x, y):
    bars = _bars(rssi, online)
    for i in range(3):
        h = 6 + i * 6
        tft.fill_rect(x + i * 8, y + 18 - h, 6, h, CREAM if i < bars else FELT)
        if i >= bars:
            tft.rect(x + i * 8, y + 18 - h, 6, h, MUTED)


def _header(pill="", pill_fg=BLACK, pill_bg=BRASS):
    tft.fill_rect(0, 0, W, 42, FELT)
    tft.fill_rect(0, 42, W, 2, BRASS)
    room = 200 - (len(pill) * 8 + 16 if pill else 0)
    name = str(info["name"])
    size = 2 if len(name) * 16 <= room else 1
    tft.text(name[:room // (8 * size)], 8, 21 - 4 * size, CREAM, FELT, size)
    if pill:
        pw = len(pill) * 8 + 12
        x = 200 - pw
        tft.fill_rect(x, 12, pw, 18, pill_bg)
        tft.text(pill, x + 6, 17, pill_fg, pill_bg)
    _wifi(206, 12)


def _draw_qr(x0, y0, s, q):
    """White box with quiet zone q, dark modules, streamed row by row in one window."""
    n = _qr_size
    stride = (n + 7) // 8
    box = (n + 2 * q) * s
    tft._start(x0, y0, box, box)
    white = b"\xff\xff" * s
    black = b"\x00\x00" * s
    quiet = b"\xff\xff" * box
    for _ in range(q * s):
        tft.spi.write(quiet)
    pad = white * q
    for y in range(n):
        o = y * stride
        row = bytearray(pad)
        for x in range(n):
            row += black if _qr_rows[o + (x >> 3)] & (0x80 >> (x & 7)) else white
        row += pad
        for _ in range(s):
            tft.spi.write(row)
    for _ in range(q * s):
        tft.spi.write(quiet)
    tft._end()
    return box


def _scr_idle():
    if not _qr_loaded:
        _qr_load()
    if not _begin("IDLE"):
        return
    tft.fill(BG)
    _header()
    if _qr_rows:
        q = 3
        s = max(1, 200 // (_qr_size + 2 * q))
        box = (_qr_size + 2 * q) * s
        y0 = 52
        tft.fill_rect((W - box) // 2 - 4, y0 - 4, box + 8, box + 8, BRASS)
        _draw_qr((W - box) // 2, y0, s, q)
        y = y0 + box + 14
        tft.center("Scan to pay", y, CREAM, BG, 2)
        if info["price"]:
            tft.center("%s %s / game" % (info["cur"], info["price"]), y + 26, BRASS, BG, 2)
        _fw_line(min(H - 9, y + 48))
        return
    if info["paybill"]:
        tft.center("M-PESA PAYBILL", 70, MUTED, BG, 2)
        tft.center(str(info["paybill"])[:7], 100, BRASS, BG, 4)
        tft.center("Acc: " + str(info["acc"])[:10], 150, CREAM, BG, 2)
    else:
        tft.center("Insert coin", 90, CREAM, BG, 2)
        tft.center("or pay at", 120, CREAM, BG, 2)
        tft.center("the counter", 150, CREAM, BG, 2)
    if info["price"]:
        tft.fill_rect(20, 200, W - 40, 2, BRASS)
        tft.center("%s %s / game" % (info["cur"], info["price"]), 220, BRASS, BG, 2)
    _fw_line(246)


def _scr_release(left_ms):
    global _last_val
    if _begin("RELEASE"):
        tft.fill(BG)
        _header("RELEASING", BLACK, AMBER)
        tft.center("Collect balls", 210, CREAM, BG, 2)
        tft.rect(18, 260, W - 36, 24, MUTED, 2)
    secs = "%d" % (left_ms // 1000 + 1)
    if secs != _last_val:
        tft.fill_rect(0, 80, W, 96, BG)
        tft.center(secs, 88, AMBER, BG, 10)
        frac = 1 - left_ms / release_ms if release_ms else 1
        tft.fill_rect(22, 264, int((W - 44) * max(0, min(1, frac))), 16, AMBER)
        _last_val = secs


def _scr_play(sec):
    global _last_val
    if _begin("PLAY"):
        tft.fill(BG)
        _header("PLAY", BLACK, GREEN)
        tft.center("GAME TIME", 80, MUTED, BG, 2)
        tft.fill_rect(20, 200, W - 40, 2, BRASS)
        tft.center("Good game!", 230, BRASS, BG, 3)
    m, s = divmod(sec, 60)
    t = "%02d:%02d" % (m, s)
    if t != _last_val:
        tft.center(t, 120, CREAM, BG, 5)
        _last_val = t


def _scr_offline():
    if not _begin("OFFLINE"):
        return
    tft.fill(BG)
    _header("OFFLINE", BLACK, AMBER)
    tft.fill_rect(104, 90, 32, 32, AMBER)
    tft.text("!", 108, 92, BLACK, AMBER, 4)
    tft.center("Reconnecting...", 160, CREAM, BG, 2)
    tft.center("Pay at counter", 210, BRASS, BG, 2)


def _scr_locked():
    if not _begin("LOCKED"):
        return
    tft.fill(RED_DK)
    tft.fill_rect(0, 0, W, 8, RED)
    tft.fill_rect(0, H - 8, W, 8, RED)
    tft.center("LOCKED", 70, WHITE, RED_DK, 4)
    r = lock_reason or "Table closed"
    for i in range(3):
        part = r[i * 15:(i + 1) * 15]
        if part:
            tft.center(part, 140 + i * 24, CREAM, RED_DK, 2)
    tft.center("See front desk", 260, rgb(255, 190, 180), RED_DK, 2)


def _scr_message(title, l1="", l2=""):
    global _drawn
    _drawn = "MSG"
    x, y, w, h = 14, 90, W - 28, 150
    tft.fill_rect(x - 3, y - 3, w + 6, h + 6, BRASS)
    tft.fill_rect(x, y, w, h, FELT)
    tft.center(title[:12], y + 18, BRASS, FELT, 3 if len(title) <= 12 else 2)
    tft.center(l1[:13], y + 70, CREAM, FELT, 2)
    tft.center(l2[:13], y + 104, MUTED, FELT, 2)


def _ball(x, y, r):
    """Simple 8-ball: black disc, white centre, '8'."""
    for dy in range(-r, r + 1, 2):
        dx = int((r * r - dy * dy) ** 0.5)
        tft.fill_rect(x - dx, y + dy, 2 * dx, 2, BLACK)
    rr = r // 2
    for dy in range(-rr, rr + 1, 2):
        dx = int((rr * rr - dy * dy) ** 0.5)
        tft.fill_rect(x - dx, y + dy, 2 * dx, 2, WHITE)
    tft.text("8", x - 8, y - 8, BLACK, WHITE, 2)


# OTA test build 1.0.0.1: no logic change. Comments are stripped by mpy-cross, so this unused
# constant is what makes the .mpy (and its sha256) differ, letting the board download the file.
_OTA_TEST_BUILD = "1.0.0.1"
