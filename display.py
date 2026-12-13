"""
CueTrack table screen: 128x64 OLED over I2C (SCL=IO5/D1, SDA=IO4/D2, VCC=3.3V).
Controller: SSD1306 (0.96" modules) or SH1106 (1.3" modules, e.g. JMD 1.3A), chosen by the
first word of oled.txt on the board ("ssd1306" / "sh1106", optional "180" to rotate); default ssd1306.
deploy.sh writes it:  OLED=sh1106 ./deploy.sh
Optional: if no OLED is found every call is a no-op, so the controller still runs.

main.py calls:
    display.init()                       once at boot
    display.boot("WiFi...")              boot progress
    display.state(...)                   on events (ONLINE / RELEASE / PLAY / OFFLINE / ...)
    display.tick()                       every loop (redraws at most once a second)
Table info (name, paybill, account, price) comes from the dashboard via MQTT
"DISP:{json}" and is saved to display.json so it survives reboots.
"""
import time

try:
    import ujson as json
except ImportError:
    import json

W, H = 128, 64
INFO_FILE = "display.json"
info = {"name": "Table", "paybill": "", "acc": "", "price": 0, "cur": "KES"}

# QR bitmap from qr.bin (loaded once)
_qr_rows = None
_qr_size = 0
_qr_for = None

oled = None
_fb = None
_cfb = None

mode = "BOOT"          # BOOT, IDLE, RELEASE, PLAY, OFFLINE, MSG
mode_since = 0         # ticks_ms when mode started
release_ms = 0         # gate open time for the countdown
msg = ("", "", "")     # (title, line1, line2) for MSG mode
msg_until = 0
online = False
rssi = 0
lock_reason = ""
_last_draw = 0
_dirty = True


# ---------- setup ----------
def _recover_bus(scl, sda):
    """Free a bus left stuck by a reset mid-transfer: 9 clocks then a STOP."""
    from machine import Pin
    c = Pin(scl, Pin.OUT, value=1)
    for _ in range(9):
        c.value(0); time.sleep_us(10); c.value(1); time.sleep_us(10)
    d = Pin(sda, Pin.OUT, value=0)
    time.sleep_us(10)
    d.value(1)
    time.sleep_us(10)


def _oled_cfg():
    """('ssd1306'|'sh1106', rotate, duo) from oled.txt. duo = yellow/blue module (16 yellow rows + gap)."""
    try:
        with open("oled.txt") as f:
            parts = f.read().strip().lower().split()
    except OSError:
        parts = []
    drv = parts[0] if parts and parts[0] in ("ssd1306", "sh1106") else "ssd1306"
    rot = 180 if "180" in parts else 0
    return drv, rot, "duo" in parts

# def init(scl=14, sda=12, driver=None):
# def init(scl=5, sda=4, driver=None):
def init(scl=14, sda=12, driver=None):
    global oled, _fb, _cfb, _rot, _duo
    load_info()
    try:
        from machine import Pin, SoftI2C
        import framebuf
        drv, rot, _duo = _oled_cfg()
        _rot = rot
        drv = driver or drv
        _recover_bus(scl, sda)
        # internal pull-ups (~30-50k): a stopgap when the module has none; 4.7k to 3.3V is the real fix
        p_scl = Pin(scl, Pin.OPEN_DRAIN, Pin.PULL_UP, value=1)
        p_sda = Pin(sda, Pin.OPEN_DRAIN, Pin.PULL_UP, value=1)
        i2c = SoftI2C(scl=p_scl, sda=p_sda, freq=50000, timeout=100000)
        addr = None
        for a in (0x3C, 0x3D):             # talk to the OLED directly; don't trust scan()
            try:
                i2c.writeto(a, b"\x00\xAE")   # display-off command = harmless probe
                addr = a
                break
            except OSError:
                pass
        if addr is None:
            print("OLED: no reply at 0x3C/0x3D, scan:", [hex(a) for a in i2c.scan()][:6])
            return False
        if drv == "sh1106":
            import sh1106
            oled = sh1106.SH1106_I2C(W, H, i2c, addr=addr, rotate=rot)
        else:
            import ssd1306
            oled = ssd1306.SSD1306_I2C(W, H, i2c, addr=addr)
            if rot == 180:
                oled.write_cmd(0xA0)   # segment remap off
                oled.write_cmd(0xC0)   # COM scan normal
        _cbuf = bytearray(8)
        _cfb = framebuf.FrameBuffer(_cbuf, 8, 8, framebuf.MONO_HLSB)
        print("OLED ready:", drv, "at", hex(addr))
        return True
    except Exception as e:
        print("OLED disabled:", e)
        oled = None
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
    changed = False
    if "qrbin" in c:
        save_qr(c["qrbin"])
    for k in ("name", "paybill", "acc", "price", "cur"):
        if k in c and c[k] != info.get(k):
            info[k] = c[k]
            changed = True
    if changed:
        with open(INFO_FILE, "w") as f:
            json.dump(info, f)
    _touch()


# ---------- state changes (called from main.py) ----------
def _touch():
    global _dirty
    _dirty = True


def state(new_mode, hold_ms=0):
    global mode, mode_since, release_ms
    mode = new_mode
    mode_since = time.ticks_ms()
    if new_mode == "RELEASE":
        release_ms = hold_ms
    _touch()


def set_online(ok, signal=0):
    global online, rssi
    online, rssi = ok, signal
    if mode == "LOCKED":
        pass                       # stays locked until UNLOCK
    elif not ok and mode in ("IDLE", "PLAY"):
        state("OFFLINE")
    elif ok and mode in ("OFFLINE", "BOOT"):
        state("IDLE")
    _touch()


def lock(reason=""):
    global lock_reason
    lock_reason = reason
    state("LOCKED")


def unlock():
    state("IDLE")


def message(title, line1="", line2="", ms=3000):
    """Temporary banner, then back to the previous screen."""
    global msg, msg_until
    msg = (title, line1, line2)
    msg_until = time.ticks_add(time.ticks_ms(), ms)
    _touch()


def boot(step_text):
    if not oled:
        return
    oled.fill(0)
    _ball(64, 20, 13, 8)
    _center("CueTrack", 38)
    _center(step_text, 50)
    oled.show()


def tick():
    """Redraw when something changed, or once a second for clocks."""
    global _last_draw, _dirty, mode
    if not oled:
        return
    now = time.ticks_ms()
    timed = mode in ("RELEASE", "PLAY") or msg_until
    if not _dirty and not (timed and time.ticks_diff(now, _last_draw) >= 1000):
        return
    _last_draw = now
    _dirty = False
    try:
        _draw(now)
    except OSError as e:
        print("OLED write failed:", e)   # loose wire: keep the controller running


# ---------- drawing ----------
def _draw(now):
    global msg_until, mode
    if mode != "IDLE" or msg_until:
        _set_contrast(255)
    if msg_until:
        if time.ticks_diff(msg_until, now) > 0:
            return _scr_message(*msg)
        msg_until = 0
    el = time.ticks_diff(now, mode_since)
    if mode == "RELEASE":
        left = release_ms - el
        if left <= 0:
            state("PLAY")
            return _draw(now)
        return _scr_release(left)
    if mode == "PLAY":
        if el > 90 * 60000:          # no END received: fall back to idle after 90 min
            state("IDLE")
            return _draw(now)
        return _scr_play(el // 1000)
    if mode == "OFFLINE":
        return _scr_message("OFFLINE", "Reconnecting...", "Pay at counter")
    if mode == "LOCKED":
        return _scr_locked()
    return _scr_idle()


def _header(title, right=""):
    oled.fill_rect(0, 0, W, 11, 1)
    oled.text(title[:12], 2, 2, 0)
    if right:
        oled.text(right, W - len(right) * 8 - 2, 2, 0)


def _wifi(x, y):
    bars = 0 if not online else 3 if rssi > -60 else 2 if rssi > -75 else 1
    for i in range(3):
        h = 2 + i * 2
        (oled.fill_rect if i < bars else oled.rect)(x + i * 3, y + 6 - h, 2, h, 0)


QR_FILE = "qr.bin"     # built on the PC by make_qr.py (uQR needs more RAM than the ESP8266 has)


def _qr_load():
    """Load the pre-built QR bitmap once (~100-170 bytes). Format: size byte + rows of ceil(n/8) bytes."""
    global _qr_rows, _qr_size, _qr_for
    _qr_for = True
    try:
        with open(QR_FILE, "rb") as f:
            d = f.read()
        _qr_size = d[0]
        _qr_rows = memoryview(d)[1:]
        print("QR loaded: %dx%d" % (_qr_size, _qr_size))
    except OSError:
        _qr_rows = None
        print("No qr.bin: idle screen shows text")


def save_qr(hexdata):
    """DISP {"qrbin":"<hex>"}: a new QR bitmap from the dashboard."""
    import ubinascii
    with open(QR_FILE, "wb") as f:
        f.write(ubinascii.unhexlify(hexdata))
    _qr_load()
    _touch()


QR_CONTRAST = 40       # dimmer while the QR shows: full brightness blooms and phones can't read it
_contrast = None


def _set_contrast(v):
    global _contrast
    if v != _contrast:
        _contrast = v
        oled.contrast(v)


_rot = 0
_duo = False


def _qr_area():
    """(top row, height) the QR may use: on a yellow/blue module stay inside the 48 blue rows."""
    if _duo:
        return (0, 48) if _rot == 180 else (16, 48)
    return 0, H


def _qr_geom():
    """Scale s and quiet zone q (modules). q=0 means inverted 3x: lit modules on the black screen,
    which then acts as the quiet zone (a lit 3x box with a border doesn't fit 64 px)."""
    n = _qr_size
    ah = _qr_area()[1]
    if n * 3 <= ah:
        return 3, 0
    for s in (2, 1):
        for q in (4, 3, 2, 1):
            if (n + 2 * q) * s <= ah:
                return s, q
    return 1, 1


def _draw_qr(x0, y0, s, q):
    """Lit box (quiet zone q modules) with dark modules; q=0 draws inverted. Returns box width."""
    n = _qr_size
    stride = (n + 7) // 8
    box = (n + 2 * q) * s
    inv = q == 0
    if not inv:
        oled.fill_rect(x0, y0, box, box, 1)
    c = 1 if inv else 0
    for y in range(n):
        o = y * stride
        for x in range(n):
            if _qr_rows[o + (x >> 3)] & (0x80 >> (x & 7)):
                oled.fill_rect(x0 + (x + q) * s, y0 + (y + q) * s, s, s, c)
    return box


def _scr_idle():
    if _qr_for is None:
        _qr_load()
    oled.fill(0)
    if _qr_rows:
        _set_contrast(QR_CONTRAST)
        sc, qz = _qr_geom()
        ay, ah = _qr_area()
        x0 = 3 if qz == 0 else 0           # inverted: keep a dark margin on the left
        box = _draw_qr(x0, ay + (ah - (_qr_size + 2 * qz) * sc) // 2, sc, qz)
        x = x0 + box + 4
        cols = (W - x) // 8
        oled.text("Scan to"[:cols], x, 10)
        oled.text("pay &"[:cols], x, 22)
        oled.text("play"[:cols], x, 34)
        if info["price"]:
            oled.text(("%s%s" % (info["cur"][:1] if cols < 7 else info["cur"] + " ", info["price"]))[:cols], x, 54)
        oled.show()
        return
    _header(str(info["name"]))
    _wifi(116, 2)
    if info["paybill"]:
        oled.text("M-PESA Paybill", 0, 14)
        _big(str(info["paybill"])[:8], 0, 24, 2)
        oled.text(("Acc: " + str(info["acc"]))[:16], 0, 42)
    else:
        _center("Insert coin", 18, 1)
        _center("or pay at", 28, 1)
        _center("the counter", 38, 1)
    oled.hline(0, 52, W, 1)
    if info["price"]:
        oled.text("%s %s/game" % (info["cur"], info["price"]), 0, 55)
    else:
        _center("Ready to play", 55)
    oled.show()


def _scr_release(left_ms):
    oled.fill(0)
    _header("RELEASING")
    _center("%d" % (left_ms // 1000 + 1), 16, 3)
    _center("Collect balls", 44)
    frac = 1 - left_ms / release_ms if release_ms else 1
    oled.rect(4, 55, 120, 8, 1)
    oled.fill_rect(6, 57, int(116 * max(0, min(1, frac))), 4, 1)
    oled.show()


def _scr_play(sec):
    oled.fill(0)
    _header(str(info["name"]), "PLAY")
    m, s = divmod(sec, 60)
    _center("%02d:%02d" % (m, s), 18, 3)
    oled.hline(0, 46, W, 1)
    _center("Good game!", 52)
    oled.show()


def _scr_message(title, l1="", l2=""):
    oled.fill(0)
    _center(title[:8], 6, 2)
    _center(l1[:16], 32)
    _center(l2[:16], 44)
    oled.show()


def _scr_locked():
    """Inverted so it stands out from across the room."""
    oled.fill(1)
    _center("LOCKED", 4, 2, 0)
    r = lock_reason or "Table closed"
    _center(r[:16], 26, 1, 0)
    if len(r) > 16:
        _center(r[16:32], 36, 1, 0)
    _center("See front desk", 52, 1, 0)
    oled.show()


# ---------- helpers ----------
def _big(text, x, y, s=2, c=1):
    """Built-in font is 8x8; scale it up for prices / timers."""
    for i, ch in enumerate(text):
        _cfb.fill(0)
        _cfb.text(ch, 0, 0, 1)
        ox = x + i * 8 * s
        for py in range(8):
            for px in range(8):
                if _cfb.pixel(px, py):
                    oled.fill_rect(ox + px * s, y + py * s, s, s, c)


def _center(text, y, s=1, c=1):
    w = len(text) * 8 * s
    if s == 1:
        oled.text(text, (W - w) // 2, y, c)
    else:
        _big(text, (W - w) // 2, y, s, c)


def _ball(x, y, r, n):
    oled.ellipse(x, y, r, r, 1, True)
    oled.ellipse(x, y, r - 3, r - 3, 0, True)
    t = str(n)
    oled.text(t, x - len(t) * 4 + 1, y - 3, 1)
