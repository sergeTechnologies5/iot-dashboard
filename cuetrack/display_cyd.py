"""
CueTrack touch screen for the ESP32-2432S028 ("Cheap Yellow Display"): 320x240 ILI9341 + XPT2046 touch.

Standalone prototype; keeps the OLED display.py API so it can be plugged into a controller later:
    init() boot(text) state(mode, hold_ms) set_online(ok, rssi) lock(reason) unlock()
    message(title, l1, l2, ms) set_info(json) save_qr(hex) tick()
plus  on(event, fn)  for touch actions: end_game, test_gate, lock, unlock, lang.

Touch UX: big buttons (action on release, highlight while pressed), HOLD 2 s to end a game + confirm,
long-press the 8-ball logo 3 s for the staff PIN pad, info screens time out back to idle,
backlight dims after 2 min untouched. Language toggle EN / RW / FR on the idle screen.

Needs ili9341.py (rdagger) on the board; touch.py and lang.py from this folder.
"""
import time
import gc
import framebuf
import lang as L

try:
    import ujson as json
except ImportError:
    import json

W, H = 320, 240
INFO_FILE = "display.json"
QR_FILE = "qr.bin"
SETTINGS_FILE = "settings.json"
STAFF_FILE = "staff.json"
HELP_PHONE = "+254702261679"

info = {"name": "Table", "paybill": "", "acc": "", "price": 0, "cur": "KES"}
fw = ""                      # firmware version, set by cuetrack.py; shown small on the idle screen
settings = {"lang": "en", "bright": 100}
staff = {"pin": "1234", "changed": False}

DIM_AFTER_MS = 120000
HOLD_END_MS = 2000
LOGO_HOLD_MS = 3000
UI_TIMEOUT = {"HOW": 20000, "HELP": 20000, "CONFIRM": 10000, "PIN": 30000,
              "STAFF": 60000, "BRIGHT": 60000, "INFO": 60000}


# ---------- palette (billiard hall: deep felt, brass, cream) ----------
def rgb(r, g, b):
    return (r & 0xF8) << 8 | (g & 0xFC) << 3 | b >> 3


BG = rgb(6, 32, 24)
FELT = rgb(11, 64, 46)
FELT_HI = rgb(24, 108, 76)
RAIL = rgb(58, 34, 20)
BRASS = rgb(214, 175, 88)
BRASS_HI = rgb(250, 214, 130)
BRASS_DK = rgb(140, 108, 48)
CREAM = rgb(246, 238, 218)
MUTED = rgb(132, 168, 150)
WHITE = 0xFFFF
BLACK = 0x0000
RED = rgb(200, 44, 40)
RED_HI = rgb(236, 80, 70)
RED_DK = rgb(96, 16, 18)
AMBER = rgb(244, 164, 44)
GREEN = rgb(64, 204, 124)

tft = None
touch = None
_bl = None
_led = None

# ---------- table state ----------
mode = "BOOT"                # BOOT, IDLE, RELEASE, PLAY, OFFLINE, LOCKED
mode_since = 0
release_ms = 0
msg = ("", "", "")
msg_until = 0
online = False
rssi = 0
lock_reason = ""

# ---------- UI state ----------
_ui = None                   # None or HOW, HELP, CONFIRM, PIN, STAFF, BRIGHT, INFO, CAL
_ui_since = 0
_dirty = True
_last_draw = 0
_drawn = None
_last_val = None
_buttons = []                # [id, x, y, w, h, label, style]
_handlers = {}

_t_down = None               # (x, y, ms) of the current press
_t_btn = None
_t_used = False
_t_up_since = None
_last_touch = 0
_dim = False

_pin_buf = ""
_pin_mode = "enter"          # enter, new, confirm
_pin_new = ""
_pin_fail = 0
_pin_lock_until = 0
_cal_pts = []

_qr_rows = None
_qr_size = 0
_qr_loaded = False


def T(key):
    return L.t(settings["lang"], key)


# ---------- setup ----------
def init(*_args, **_kw):
    global tft, touch, _bl, _led, _last_touch
    load_info()
    _load(SETTINGS_FILE, settings)
    _load(STAFF_FILE, staff)
    try:
        from machine import Pin, SPI, PWM
        from ili9341 import Display
        spi = SPI(1, baudrate=40000000, sck=Pin(14), mosi=Pin(13), miso=Pin(12))
        tft = Display(spi, dc=Pin(2), cs=Pin(15), rst=Pin(15), width=W, height=H, rotation=0, bgr=False)  # panel is native landscape, RGB order
        tft.clear(BG)
        try:
            _bl = PWM(Pin(21), freq=5000)
        except Exception:
            Pin(21, Pin.OUT, value=1)
        _apply_bright(settings["bright"])
        try:
            _led = (Pin(4, Pin.OUT, value=1), Pin(16, Pin.OUT, value=1), Pin(17, Pin.OUT, value=1))
        except Exception:
            _led = None
        print("TFT ready: ILI9341 %dx%d" % (W, H))
    except Exception as e:
        print("TFT disabled:", e)
        tft = None
        return False
    try:
        import touch as _touch
        _touch.init()
        touch = _touch
        print("Touch ready, calibrated:", _touch.calibrated)
    except Exception as e:
        print("Touch disabled:", e)
        touch = None
    _last_touch = time.ticks_ms()
    return True


def _load(path, into):
    try:
        with open(path) as f:
            into.update(json.load(f))
    except Exception:
        pass


def _save(path, data):
    try:
        with open(path, "w") as f:
            json.dump(data, f)
    except Exception as e:
        print("save failed:", path, e)


def load_info():
    _load(INFO_FILE, info)


def set_info(text):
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
        _save(INFO_FILE, info)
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
    except OSError:
        _qr_rows = None


def on(event, fn):
    """Hook touch actions: end_game, test_gate, lock, unlock, lang."""
    _handlers[event] = fn


def _emit(event, *args):
    fn = _handlers.get(event)
    if fn:
        try:
            fn(*args)
        except Exception as e:
            print("handler", event, "failed:", e)
    else:
        print("UI event:", event, *args)


# ---------- table state changes ----------
def _repaint():
    global _dirty, _drawn, _buttons
    _dirty = True
    _drawn = None
    _buttons = []


def state(new_mode, hold_ms=0):
    global mode, mode_since, release_ms, _ui
    mode = new_mode
    mode_since = time.ticks_ms()
    if new_mode == "RELEASE":
        release_ms = hold_ms
    if _ui in ("HOW", "HELP", "CONFIRM"):
        _ui = None                       # table events win over customer info screens
    _wake()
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
    elif changed and tft and _drawn and _drawn.split(":")[0] in ("IDLE", "PLAY", "RELEASE") and not msg_until:
        _wifi(286, 10)


def lock(reason=""):
    global lock_reason
    lock_reason = reason
    state("LOCKED")


def unlock():
    state("IDLE")


def message(title, line1="", line2="", ms=3000):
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
        tft.clear(BG)
        _rails()
        _eight_ball(160, 84, 44)
        x = (W - 8 * 24) // 2
        text(x, 144, "Cue", CREAM, BG, 3)
        text(x + 72, 144, "Track", BRASS, BG, 3)
    tft.fill_rectangle(20, 186, W - 40, 16, BG)
    center(186, step_text[:36], MUTED, BG, 2 if len(step_text) <= 17 else 1)
    _set_led(0, 0, 1)


# ---------- main loop hook ----------
def tick():
    global _last_draw, _dirty, _ui, _dim
    if not tft:
        return
    now = time.ticks_ms()
    try:
        _poll_touch(now)
    except Exception as e:
        print("touch error:", e)
    if _ui in UI_TIMEOUT and time.ticks_diff(now, _ui_since) > UI_TIMEOUT[_ui]:
        _close_ui()
    if not _dim and mode == "IDLE" and _ui is None and time.ticks_diff(now, _last_touch) > DIM_AFTER_MS:
        _dim = True
        _apply_bright(12)
    timed = (mode in ("RELEASE", "PLAY") and _ui in (None, "CONFIRM")) or msg_until
    if not _dirty and not (timed and time.ticks_diff(now, _last_draw) >= 1000):
        return
    _last_draw = now
    _dirty = False
    try:
        _draw(now)
    except Exception as e:
        print("TFT draw failed:", e)


# ---------- touch handling ----------
def _poll_touch(now):
    global _t_down, _t_btn, _t_used, _t_up_since, _last_touch, _ui_since, msg_until, _drawn, _dirty
    if not touch:
        return
    p = touch.read()
    if p:
        _t_up_since = None
        _last_touch = now
        if _t_down is None:                       # new press
            _t_down = (p[0], p[1], now)
            _t_used = False
            _t_btn = None
            _ui_since = now
            if _dim:
                _wake()
                _t_used = True                    # first touch only wakes the screen
                return
            if _ui == "CAL":
                _cal_tap()
                _t_used = True
                return
            if msg_until:                         # tap dismisses a banner
                msg_until = 0
                _drawn = None
                _dirty = True
                _t_used = True
                return
            _t_btn = _hit(p[0], p[1])
            if _t_btn:
                if _t_btn[6] == "hold":
                    _hold_bar(_t_btn, 0)
                else:
                    _btn(_t_btn, True)
            return
        held = time.ticks_diff(now, _t_down[2])
        if _t_used:
            return
        if _t_btn and _t_btn[6] == "hold":
            if _inside(_t_btn, p[0], p[1]):
                _hold_bar(_t_btn, held / HOLD_END_MS)
                if held >= HOLD_END_MS:
                    _t_used = True
                    _fire(_t_btn[0])
            else:
                _t_used = True                    # slid off: cancel
                _hold_bar(_t_btn, 0)
        elif _t_btn is None and _logo_zone(_t_down[0], _t_down[1]) and held >= LOGO_HOLD_MS:
            _t_used = True
            _open_pin("enter")
        return
    if _t_down is None:
        return
    if _t_up_since is None:                       # debounce the release (~60 ms)
        _t_up_since = now
        return
    if time.ticks_diff(now, _t_up_since) < 60:
        return
    b, used = _t_btn, _t_used
    _t_down = None
    _t_btn = None
    if b and b in _buttons:
        if b[6] == "hold":
            if not used:
                _hold_bar(b, 0)
        else:
            _btn(b, False)
            if not used:
                _fire(b[0])


def _inside(b, x, y):
    return b[1] <= x < b[1] + b[3] and b[2] <= y < b[2] + b[4]


def _hit(x, y):
    for b in reversed(_buttons):
        if _inside(b, x, y):
            return b
    # forgiving: 6 px slop around buttons
    for b in reversed(_buttons):
        if b[1] - 6 <= x < b[1] + b[3] + 6 and b[2] - 6 <= y < b[2] + b[4] + 6:
            return b
    return None


def _logo_zone(x, y):
    if _ui is not None:
        return False
    if mode in ("LOCKED", "OFFLINE"):
        return True                               # anywhere on these screens
    return x < 46 and y < 40


def _wake():
    global _dim, _last_touch
    _last_touch = time.ticks_ms()
    if _dim:
        _dim = False
        _apply_bright(settings["bright"])


def _apply_bright(pct):
    if _bl:
        _bl.duty(int(1023 * max(5, min(100, pct)) / 100))


def _open(ui):
    global _ui, _ui_since
    _ui = ui
    _ui_since = time.ticks_ms()
    _repaint()


def _close_ui():
    global _ui
    _ui = None
    _repaint()


def _fire(bid):
    global _pin_buf
    if bid == "how":
        _open("HOW")
    elif bid == "help":
        _open("HELP")
    elif bid in ("back", "exit"):
        _close_ui()
    elif bid == "lang":
        i = L.LANGS.index(settings["lang"]) if settings["lang"] in L.LANGS else 0
        settings["lang"] = L.LANGS[(i + 1) % len(L.LANGS)]
        _save(SETTINGS_FILE, settings)
        _emit("lang", settings["lang"])
        _repaint()
    elif bid == "end":
        _open("CONFIRM")
    elif bid == "end_yes":
        _close_ui()
        _emit("end_game")
        message(T("ended"), T("thanks"), T("playing"), ms=3000)
        state("IDLE")
    elif bid == "end_no":
        _close_ui()
    elif bid.startswith("k"):
        _pin_key(bid[1:])
    elif bid == "gate":
        _emit("test_gate")
        _close_ui()
        message(T("test"), T("gate_sent"), "", ms=2500)
    elif bid == "lock":
        _close_ui()
        if mode == "LOCKED":
            _emit("unlock")
            unlock()
        else:
            _emit("lock")
            lock(T("closed_staff"))
    elif bid == "bright":
        _open("BRIGHT")
    elif bid == "info":
        _open("INFO")
    elif bid == "cal":
        _cal_pts.clear()
        _open("CAL")
    elif bid == "chpin":
        _open_pin("new")
    elif bid in ("b-", "b+"):
        settings["bright"] = max(10, min(100, settings["bright"] + (10 if bid == "b+" else -10)))
        _apply_bright(settings["bright"])
        _save(SETTINGS_FILE, settings)
        _bright_value()


# ---------- staff PIN ----------
def _open_pin(pmode):
    global _pin_buf, _pin_mode
    _pin_buf = ""
    _pin_mode = pmode
    _open("PIN")


def _pin_key(k):
    global _pin_buf
    if k == "x":
        return _close_ui()
    if k == "del":
        _pin_buf = _pin_buf[:-1]
    elif k == "ok":
        if len(_pin_buf) == 4:
            return _pin_submit()
    elif len(_pin_buf) < 4:
        _pin_buf += k
        if len(_pin_buf) == 4:
            _pin_dots()
            return _pin_submit()
    _pin_dots()


def _pin_submit():
    global _pin_buf, _pin_mode, _pin_new, _pin_fail, _pin_lock_until
    now = time.ticks_ms()
    entered, _pin_buf = _pin_buf, ""
    if _pin_mode == "enter":
        if time.ticks_diff(_pin_lock_until, now) > 0:
            message("PIN", T("try_later"), "", ms=2000)
        elif entered == str(staff["pin"]):
            _pin_fail = 0
            if not staff.get("changed"):
                _pin_mode = "new"                 # default PIN: must choose a new one first
                _repaint()
                return
            return _open("STAFF")
        else:
            _pin_fail += 1
            if _pin_fail >= 3:
                _pin_fail = 0
                _pin_lock_until = time.ticks_add(now, 60000)
                message("PIN", T("try_later"), "", ms=2500)
            else:
                message("PIN", T("wrong"), "", ms=1500)
    elif _pin_mode == "new":
        if entered == "1234":
            message("PIN", T("pick_other"), "", ms=1500)
        else:
            _pin_new = entered
            _pin_mode = "confirm"
            _repaint()
            return
    elif _pin_mode == "confirm":
        if entered == _pin_new:
            staff["pin"] = entered
            staff["changed"] = True
            _save(STAFF_FILE, staff)
            _open("STAFF")
            message(T("saved"), T("pin_saved"), "", ms=2000)
            return
        _pin_mode = "new"
        message("PIN", T("mismatch"), "", ms=1500)
        _repaint()
        return
    _pin_dots()


# ---------- calibration ----------
CAL_TARGETS = ((20, 20), (300, 20), (20, 220))


def _cal_tap():
    r = touch.last_raw
    if not r:
        return
    for p in _cal_pts:                        # same spot again -> ignore (bounce / double tap)
        if abs(p[0] - r[0]) < 400 and abs(p[1] - r[1]) < 400:
            return
    _cal_pts.append(r)
    if len(_cal_pts) < 3:
        _repaint()
        return
    ok = touch.calibrate(list(_cal_pts))
    _cal_pts.clear()
    if not ok:
        message("ERROR", "Try again", "", ms=2000)
        _repaint()                            # stay on the calibration screen
        return
    _close_ui()
    message(T("saved"), T("cal_done"), "", ms=2500)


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
    if _ui:
        return _draw_ui()
    el = time.ticks_diff(now, mode_since)
    if mode == "RELEASE":
        left = release_ms - el
        if left <= 0:
            state("PLAY")
            return _draw(now)
        return _scr_release(left)
    if mode == "PLAY":
        if el > 90 * 60000:
            state("IDLE")
            return _draw(now)
        return _scr_play(el // 1000)
    if mode == "OFFLINE":
        return _scr_offline()
    if mode == "LOCKED":
        return _scr_locked()
    return _scr_idle()


def _begin(key):
    global _drawn, _last_val, _buttons
    if _drawn == key:
        return False
    _drawn = key
    _last_val = None
    _buttons = []
    return True


def _header(pill="", pill_fg=BLACK, pill_bg=BRASS, lang_btn=False):
    tft.fill_rectangle(0, 0, W, 38, FELT)
    tft.fill_rectangle(0, 38, W, 2, BRASS)
    _eight_ball(20, 19, 13)
    name = str(info["name"])
    room = (214 if lang_btn else 230) - 40
    if pill:
        room -= len(pill) * 8 + 24
    sc = fit(name, room, 2)
    name = name[:max(1, room // (8 * sc))]
    text(40, 19 - 4 * sc, name, CREAM, FELT, sc)
    if pill:
        pw = len(pill) * 8 + 16
        x = 278 - pw
        _rrect(x, 9, pw, 20, 10, pill_bg)
        text(x + 8, 15, pill, pill_fg, pill_bg)
    if lang_btn:
        _add("lang", 222, 7, 56, 26, settings["lang"].upper(), "pill")
    _wifi(286, 10)


def _scr_idle():
    if not _qr_loaded:
        _qr_load()
    if not _begin("IDLE:" + settings["lang"]):
        return
    _set_led(0, 1, 0)
    tft.clear(BG)
    _header(lang_btn=True)
    _add("how", 8, 192, 150, 42, T("how"))
    _add("help", 166, 192, 146, 42, T("help"))
    if _qr_rows:
        n = _qr_size
        q = 2
        s = 1
        for sc in (5, 4, 3, 2):
            if (n + 2 * q) * sc <= 142:
                s = sc
                break
        box = (n + 2 * q) * s
        x0, y0 = 12, 46 + (142 - box) // 2
        _rrect(x0 - 3, y0 - 3, box + 6, box + 6, 6, BRASS)
        _draw_qr(x0, y0, s, q)
        rx = x0 + box + 12
        cw = W - rx - 6
        word = T("scan")
        text(rx, 50, word, BRASS, BG, fit(word, cw, 3))
        text(rx, 80, T("to_pay"), CREAM, BG, fit(T("to_pay"), cw, 2))
        text(rx, 100, T("and_play"), CREAM, BG, fit(T("and_play"), cw, 2))
        tft.fill_rectangle(rx, 124, cw, 2, BRASS_DK)
        if info["price"]:
            text(rx, 134, T("per_game"), MUTED, BG)
            p = "%s %s" % (info["cur"], info["price"])
            text(rx, 148, p, BRASS, BG, fit(p, cw, 2))
        if info["acc"]:
            a = "%s %s" % (T("table"), info["acc"])
            text(rx, 172, a, MUTED, BG, fit(a, cw, 1))
        _fw_line(182)
        return
    if info["paybill"]:
        center(54, "M-PESA PAYBILL", MUTED, BG)
        center(70, str(info["paybill"])[:8], BRASS, BG, 4)
        center(112, str(info["acc"])[:16], CREAM, BG, 2)
    else:
        center(70, T("counter"), CREAM, BG, fit(T("counter"), 300, 2))
    if info["price"]:
        center(150, "%s %s" % (info["cur"], info["price"]), BRASS, BG, 2)
    _fw_line(176)


def _fw_line(y):
    if fw:
        v = str(fw)
        center(y, v if v[:1] in "vV" else "v" + v, MUTED, BG, 1)


def _scr_release(left_ms):
    global _last_val
    if _begin("RELEASE:" + settings["lang"]):
        _set_led(1, 1, 0)
        tft.clear(BG)
        _header(T("releasing"), BLACK, AMBER)
        center(150, T("collect"), CREAM, BG, fit(T("collect"), 300, 2))
        _rrect(28, 186, 264, 22, 11, FELT)
    secs = "%d" % (left_ms // 1000 + 1)
    frac = 1 - left_ms / release_ms if release_ms else 1
    bar = int(256 * max(0, min(1, frac)))
    if _last_val != secs:
        tft.fill_rectangle(60, 52, 200, 88, BG)
        center(60, secs, AMBER, BG, 9)
    if bar >= 8:
        _rrect(32, 190, bar, 14, 7, AMBER)
    _last_val = secs


def _scr_play(sec):
    global _last_val
    if _begin("PLAY:" + settings["lang"]):
        _set_led(0, 0, 1)
        tft.clear(BG)
        _header(T("in_play"), BLACK, GREEN)
        center(50, T("game_time"), MUTED, BG)
        center(140, T("good_game"), BRASS, BG, fit(T("good_game"), 300, 2))
        _add("end", 16, 172, 288, 58, T("hold_end"), "hold")
    m, s = divmod(sec, 60)
    t = "%02d:%02d" % (m, s) if m < 100 else "%d:%02d" % (m, s)
    if t != _last_val:
        center(66, t, CREAM, BG, 7)
        _last_val = t


def _scr_offline():
    if not _begin("OFFLINE:" + settings["lang"]):
        return
    _set_led(1, 0, 0)
    tft.clear(BG)
    _header(T("offline"), BLACK, AMBER)
    tft.fill_circle(160, 92, 30, AMBER)
    tft.fill_rectangle(156, 74, 8, 24, BG)
    tft.fill_rectangle(156, 104, 8, 8, BG)
    center(138, T("reconnecting"), CREAM, BG, fit(T("reconnecting"), 300, 2))
    center(170, T("paused")[:39], MUTED, BG)
    center(190, T("counter"), BRASS, BG, fit(T("counter"), 300, 2))


def _scr_locked():
    if not _begin("LOCKED:" + settings["lang"]):
        return
    _set_led(1, 0, 0)
    tft.clear(RED_DK)
    tft.fill_rectangle(0, 0, W, 6, RED)
    tft.fill_rectangle(0, H - 6, W, 6, RED)
    tft.fill_circle(160, 52, 22, CREAM)
    tft.fill_circle(160, 52, 14, RED_DK)
    tft.fill_rectangle(138, 52, 44, 8, RED_DK)
    _rrect(132, 58, 56, 42, 6, CREAM)
    tft.fill_circle(160, 74, 6, RED_DK)
    tft.fill_rectangle(158, 76, 4, 12, RED_DK)
    center(112, T("locked"), WHITE, RED_DK, fit(T("locked"), 300, 4))
    r = lock_reason or T("closed")
    for i, line in enumerate(wrap(r, 300, 2)[:2]):
        center(156 + i * 20, line, CREAM, RED_DK, 2)
    center(210, T("desk")[:39], rgb(255, 190, 180), RED_DK)


def _scr_message(title, l1="", l2=""):
    global _drawn
    _drawn = "MSG"
    x, y, w, h = 24, 56, 272, 132
    _rrect(x - 3, y - 3, w + 6, h + 6, 14, BRASS)
    _rrect(x, y, w, h, 12, FELT)
    center(y + 18, title, BRASS, FELT, fit(title, w - 16, 3))
    center(y + 62, l1, CREAM, FELT, fit(l1, w - 16, 2))
    center(y + 92, l2, MUTED, FELT, fit(l2, w - 16, 2))


# ---------- touch screens ----------
def _draw_ui():
    key = "UI:%s:%s:%s:%d" % (_ui, settings["lang"], _pin_mode if _ui == "PIN" else "", len(_cal_pts))
    if not _begin(key):
        return
    if _ui == "HOW":
        tft.clear(BG)
        _header()
        center(50, T("how"), BRASS, BG, fit(T("how"), 300, 2))
        for i, k in enumerate(("step1", "step2", "step3")):
            y = 82 + i * 34
            tft.fill_circle(28, y + 8, 13, BRASS)
            text(24, y + 4, str(i + 1), BLACK, BRASS)
            s = T(k)
            text(50, y + (0 if fit(s, 262, 2) == 2 else 4), s, CREAM, BG, fit(s, 262, 2))
        _add("back", 60, 190, 200, 42, T("back"))
    elif _ui == "HELP":
        tft.clear(BG)
        _header()
        center(52, T("help_t"), BRASS, BG, fit(T("help_t"), 300, 2))
        center(86, T("call"), CREAM, BG, fit(T("call"), 300, 2))
        center(114, HELP_PHONE, BRASS, BG, fit(HELP_PHONE, 300, 3))
        if info["acc"]:
            center(156, "%s %s" % (T("table"), info["acc"]), MUTED, BG)
        _add("back", 60, 190, 200, 42, T("back"))
    elif _ui == "CONFIRM":
        x, y, w, h = 16, 52, 288, 176
        _rrect(x - 3, y - 3, w + 6, h + 6, 14, BRASS)
        _rrect(x, y, w, h, 12, FELT)
        center(y + 22, T("end_q"), CREAM, FELT, fit(T("end_q"), w - 16, 2))
        _add("end_yes", x + 14, y + 66, w - 28, 44, T("yes_end"), "red")
        _add("end_no", x + 14, y + 120, w - 28, 44, T("keep"))
    elif _ui == "PIN":
        tft.clear(BG)
        tft.fill_rectangle(0, 0, W, 40, FELT)
        title = T({"enter": "staff", "new": "new_pin", "confirm": "confirm_pin"}[_pin_mode])
        text(10, 20 - 4 * fit(title, 190, 2), title, BRASS, FELT, fit(title, 190, 2))
        _pin_dots()
        _add("kx", 286, 6, 28, 28, "X", "pill")
        keys = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "del", "0", "ok")
        for i, k in enumerate(keys):
            cx, cy = 11 + (i % 3) * 101, 46 + (i // 3) * 48
            label = {"del": "<", "ok": "OK"}.get(k, k)
            _add("k" + k, cx, cy, 96, 44, label, "key")
    elif _ui == "STAFF":
        tft.clear(BG)
        _header(T("staff_menu"), BLACK, BRASS)
        tiles = (("gate", T("t_gate")), ("lock", T("t_unlock") if mode == "LOCKED" else T("t_lock")),
                 ("bright", T("t_bright")), ("info", T("t_info")), ("cal", T("t_cal")), ("chpin", T("t_pin")))
        for i, (bid, label) in enumerate(tiles):
            _add(bid, 8 + (i % 3) * 104, 46 + (i // 3) * 72, 96, 66, label, "tile")
        _add("exit", 60, 194, 200, 40, T("exit"))
    elif _ui == "BRIGHT":
        tft.clear(BG)
        _header(T("staff_menu"), BLACK, BRASS)
        center(52, T("brightness"), BRASS, BG, fit(T("brightness"), 300, 2))
        _add("b-", 16, 84, 76, 64, "-")
        _add("b+", 228, 84, 76, 64, "+")
        _bright_value()
        _add("back", 60, 190, 200, 42, T("back"))
    elif _ui == "INFO":
        tft.clear(BG)
        _header(T("info"), BLACK, BRASS)
        rows = _device_info()
        for i, (k, v) in enumerate(rows):
            text(14, 50 + i * 18, k, MUTED, BG)
            text(110, 50 + i * 18, str(v)[:25], CREAM, BG)
        _add("back", 60, 190, 200, 42, T("back"))
    elif _ui == "CAL":
        tft.clear(BG)
        tx, ty = CAL_TARGETS[len(_cal_pts)]
        tft.draw_line(tx - 14, ty, tx + 14, ty, BRASS)
        tft.draw_line(tx, ty - 14, tx, ty + 14, BRASS)
        tft.draw_circle(tx, ty, 8, CREAM)
        center(104, T("cal_tap"), CREAM, BG, fit(T("cal_tap"), 300, 2))
        center(132, "%d / 3" % (len(_cal_pts) + 1), MUTED, BG, 2)


def _pin_dots():
    for i in range(4):
        x = 226 + i * 14
        tft.fill_circle(x, 20, 5, FELT)
        if i < len(_pin_buf):
            tft.fill_circle(x, 20, 5, BRASS)
        else:
            tft.draw_circle(x, 20, 5, MUTED)


def _bright_value():
    tft.fill_rectangle(100, 92, 120, 48, BG)
    center(100, "%d%%" % settings["bright"], CREAM, BG, 4 if settings["bright"] < 100 else 3)


def _device_info():
    rows = []
    rows.append(("Device", info.get("device", "esp8266-2")))
    ip = "-"
    try:
        import network
        w = network.WLAN(network.STA_IF)
        if w.active() and w.isconnected():
            ip = w.ifconfig()[0]
    except Exception:
        pass
    rows.append(("IP", ip))
    rows.append(("Signal", "%d dBm" % rssi if online else "offline"))
    gc.collect()
    rows.append(("Free RAM", "%d KB" % (gc.mem_free() // 1024)))
    up = time.ticks_ms() // 1000
    rows.append(("Uptime", "%dh %02dm" % (up // 3600, up // 60 % 60)))
    rows.append(("Language", settings["lang"].upper()))
    rows.append(("Touch", "calibrated" if touch and touch.calibrated else "default"))
    return rows


# ---------- widgets ----------
def _add(bid, x, y, w, h, label, style="brass"):
    b = [bid, x, y, w, h, label, style]
    _buttons.append(b)
    _btn(b, False)
    return b


def _btn(b, pressed):
    _, x, y, w, h, label, style = b
    border = None
    if style == "red":
        bg, fg = (RED_HI if pressed else RED), WHITE
    elif style == "tile":
        bg, fg, border = (FELT_HI if pressed else FELT), CREAM, BRASS_DK
    elif style == "pill":
        bg, fg, border = (FELT_HI if pressed else BG), BRASS, BRASS_DK
    elif style == "key":
        bg, fg = (BRASS_HI if pressed else BRASS), BLACK
    elif style == "hold":
        bg, fg = RED, WHITE
    else:
        bg, fg = (BRASS_HI if pressed else BRASS), BLACK
    r = min(14, h // 2)
    if border:
        _rrect(x, y, w, h, r, border)
        _rrect(x + 2, y + 2, w - 4, h - 4, max(0, r - 2), bg)
    else:
        _rrect(x, y, w, h, r, bg)
    lines = label.split("\n")
    maxsc = 2 if h >= 30 else 1
    if style == "key":
        maxsc = 3
    longest = max(lines, key=len)
    sc = fit(longest, w - 14, maxsc)
    lh = 8 * sc
    total = len(lines) * lh + (len(lines) - 1) * 4
    if style == "hold":
        total += 10                                # room for the progress bar
    y0 = y + (h - total) // 2
    for i, ln in enumerate(lines):
        text(x + (w - len(ln) * 8 * sc) // 2, y0 + i * (lh + 4), ln, fg, bg, sc)
    if style == "hold":
        _hold_bar(b, 0)


def _hold_bar(b, frac):
    _, x, y, w, h, _, _ = b
    bx, by, bw = x + 20, y + h - 14, w - 40
    tft.fill_rectangle(bx, by, bw, 6, RED_DK)
    f = int(bw * max(0, min(1, frac)))
    if f:
        tft.fill_rectangle(bx, by, f, 6, WHITE)


# ---------- drawing helpers ----------
_gbuf = bytearray(8)
_gfb = framebuf.FrameBuffer(_gbuf, 8, 8, framebuf.MONO_HLSB)
_cbufs = {}


def fit(s, width, maxsc):
    sc = maxsc
    while sc > 1 and len(s) * 8 * sc > width:
        sc -= 1
    return sc


def wrap(s, width, sc):
    per = max(1, width // (8 * sc))
    out, line = [], ""
    for word in str(s).split():
        if line and len(line) + 1 + len(word) > per:
            out.append(line)
            line = word
        else:
            line = (line + " " + word) if line else word
    if line:
        out.append(line)
    return out


def text(x, y, s, fg, bg, sc=1):
    """Built-in 8x8 font scaled sc times, one SPI block per character."""
    s = str(s)
    cw = 8 * sc
    buf = _cbufs.get(sc)
    if buf is None:
        buf = _cbufs[sc] = bytearray(cw * cw * 2)
    mv = memoryview(buf)
    on = fg.to_bytes(2, "big") * sc
    off = bg.to_bytes(2, "big") * sc
    step = 2 * sc
    row_len = cw * 2
    for i, ch in enumerate(s):
        cx = x + i * cw
        if cx + cw > W:
            break
        _gfb.fill(0)
        _gfb.text(ch, 0, 0, 1)
        p = 0
        for ry in range(8):
            bits = _gbuf[ry]
            start = p
            for rx in range(8):
                mv[p:p + step] = on if bits & (0x80 >> rx) else off
                p += step
            for _ in range(sc - 1):
                mv[p:p + row_len] = mv[start:start + row_len]
                p += row_len
        tft.block(cx, y, cx + cw - 1, y + cw - 1, buf)


def center(y, s, fg, bg, sc=1):
    s = str(s)
    text(max(0, (W - len(s) * 8 * sc) // 2), y, s, fg, bg, sc)


def _rrect(x, y, w, h, r, c):
    r = min(r, w // 2, h // 2)
    tft.fill_rectangle(x + r, y, w - 2 * r, h, c)
    if r > 0:
        tft.fill_rectangle(x, y + r, r, h - 2 * r, c)
        tft.fill_rectangle(x + w - r, y + r, r, h - 2 * r, c)
        for cx, cy in ((x + r, y + r), (x + w - r - 1, y + r), (x + r, y + h - r - 1), (x + w - r - 1, y + h - r - 1)):
            tft.fill_circle(cx, cy, r, c)


def _rails():
    tft.fill_rectangle(0, 0, W, 8, RAIL)
    tft.fill_rectangle(0, H - 8, W, 8, RAIL)
    for x in (40, 160, 280):
        tft.fill_rectangle(x - 2, 2, 4, 4, BRASS)
        tft.fill_rectangle(x - 2, H - 6, 4, 4, BRASS)


def _eight_ball(x, y, r):
    tft.fill_circle(x, y, r, BLACK)
    tft.fill_circle(x - r // 3, y - r // 3, max(1, r // 6), rgb(70, 70, 70))
    ir = max(4, r * 9 // 20)
    tft.fill_circle(x, y, ir, WHITE)
    if ir >= 16:
        text(x - 8, y - 8, "8", BLACK, WHITE, 2)
    elif ir >= 5:
        text(x - 3, y - 4, "8", BLACK, WHITE)


def _bars(signal, ok):
    return 0 if not ok else 4 if signal > -55 else 3 if signal > -67 else 2 if signal > -78 else 1


def _wifi(x, y):
    tft.fill_rectangle(x, y, 28, 20, FELT)
    bars = _bars(rssi, online)
    for i in range(4):
        h = 5 + i * 5
        tft.fill_rectangle(x + i * 7, y + 20 - h, 5, h, (GREEN if bars >= 3 else AMBER) if i < bars else FELT_HI)
    if not online:
        tft.draw_line(x + 2, y + 2, x + 16, y + 16, RED)
        tft.draw_line(x + 16, y + 2, x + 2, y + 16, RED)


def _draw_qr(x0, y0, s, q):
    n = _qr_size
    stride = (n + 7) // 8
    box = (n + 2 * q) * s
    tft.fill_rectangle(x0, y0, box, box, WHITE)
    dark = b"\x00\x00" * s
    light = b"\xff\xff" * s
    rl = n * s * 2
    row = bytearray(rl)
    mv = memoryview(row)
    rowbuf = bytearray(rl * s)
    step = 2 * s
    for y in range(n):
        o = y * stride
        p = 0
        for x in range(n):
            mv[p:p + step] = dark if _qr_rows[o + (x >> 3)] & (0x80 >> (x & 7)) else light
            p += step
        for k in range(s):
            rowbuf[k * rl:(k + 1) * rl] = row
        px = x0 + q * s
        py = y0 + (y + q) * s
        tft.block(px, py, px + n * s - 1, py + s - 1, rowbuf)


def _set_led(r, g, b):
    if _led:
        _led[0].value(0 if r else 1)
        _led[1].value(0 if g else 1)
        _led[2].value(0 if b else 1)
