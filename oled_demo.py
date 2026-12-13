"""
CueTrack OLED demo (standalone) - 128x64 SSD1306 over I2C.
Cycles through the screens a billiards table could show. Run on its own:
    mpremote cp oled_demo.py :  &&  mpremote run oled_demo.py
Needs the ssd1306 driver on the board:  mpremote mip install ssd1306
Wiring: SCL -> IO5 (D1), SDA -> IO4 (D2), VCC -> 3.3V, GND -> GND
"""
from machine import Pin, SoftI2C
import framebuf
import time
import ssd1306

# 100 kHz + long timeout: 400 kHz times out (ETIMEDOUT) on longer/breadboard wires
i2c = SoftI2C(scl=Pin(5), sda=Pin(4), freq=100000, timeout=50000)
found = i2c.scan()
print("I2C devices:", [hex(a) for a in found])
if len(found) > 4:
    raise SystemExit("I2C bus is noisy/floating (many fake devices): check SDA/SCL wires, GND and 4.7k pull-ups to 3.3V")
addr = 0x3C if 0x3C in found else 0x3D if 0x3D in found else None
if addr is None:
    raise SystemExit("OLED not found at 0x3C/0x3D: check SDA=IO4(D2), SCL=IO5(D1), VCC=3.3V, GND")
oled = ssd1306.SSD1306_I2C(128, 64, i2c, addr=addr)
W, H = 128, 64

# ---------- helpers ----------
_cbuf = bytearray(8)
_cfb = framebuf.FrameBuffer(_cbuf, 8, 8, framebuf.MONO_HLSB)


def big(text, x, y, s=2, c=1):
    """Text scaled s times (built-in font is only 8x8)."""
    for i, ch in enumerate(text):
        _cfb.fill(0)
        _cfb.text(ch, 0, 0, 1)
        ox = x + i * 8 * s
        for py in range(8):
            for px in range(8):
                if _cfb.pixel(px, py):
                    oled.fill_rect(ox + px * s, y + py * s, s, s, c)


def center(text, y, s=1, c=1):
    w = len(text) * 8 * s
    if s == 1:
        oled.text(text, (W - w) // 2, y, c)
    else:
        big(text, (W - w) // 2, y, s, c)


def header(title, right=""):
    """Inverted top bar: table name left, status/icon right."""
    oled.fill_rect(0, 0, W, 11, 1)
    oled.text(title, 2, 2, 0)
    if right:
        oled.text(right, W - len(right) * 8 - 2, 2, 0)


def wifi_icon(x, y, bars, c=0):
    for i in range(3):
        h = 2 + i * 2
        if i < bars:
            oled.fill_rect(x + i * 3, y + 6 - h, 2, h, c)
        else:
            oled.rect(x + i * 3, y + 6 - h, 2, h, c)


def progress(x, y, w, h, frac):
    oled.rect(x, y, w, h, 1)
    oled.fill_rect(x + 2, y + 2, int((w - 4) * max(0, min(1, frac))), h - 4, 1)


def ball(x, y, r, n):
    """Pool ball with its number."""
    oled.ellipse(x, y, r, r, 1, True)
    oled.ellipse(x, y, r - 3, r - 3, 0, True)
    t = str(n)
    oled.text(t, x - len(t) * 4 + 1, y - 3, 1)


# ---------- screens ----------
def scr_boot(step, total=3):
    oled.fill(0)
    ball(64, 20, 13, 8)
    center("CueTrack", 38)
    center(["WiFi...", "MQTT...", "Ready"][step], 48)
    progress(14, 57, 100, 6, (step + 1) / total)
    oled.show()


def scr_idle(table, paybill, account, price, credits):
    """Waiting for payment: how to pay + price."""
    oled.fill(0)
    header(table)
    wifi_icon(116, 2, 3)
    oled.text("M-PESA Paybill", 0, 14)
    big(paybill, 0, 24, 2)
    oled.text("Acc: " + account, 0, 42)
    oled.hline(0, 52, W, 1)
    oled.text("KES %d/game" % price, 0, 55)
    oled.text("Cr:%d" % credits, W - 40, 55)
    oled.show()


def scr_payment(amount, phone, games):
    """Flash on payment received."""
    for inv in (1, 0, 1, 0):
        oled.fill(inv)
        c = 0 if inv else 1
        center("PAID", 4, 3, c)
        center("KES %d" % amount, 32, 1, c)
        center(phone, 42, 1, c)
        center("%d game%s" % (games, "" if games == 1 else "s"), 54, 1, c)
        oled.show()
        time.sleep_ms(250)


def scr_release(ms_left, total_ms):
    """Gate open: countdown until it closes."""
    oled.fill(0)
    header("RELEASING", "")
    center("%d" % (ms_left // 1000 + 1), 16, 3)
    center("Collect balls", 44)
    progress(4, 55, 120, 8, 1 - ms_left / total_ms)
    oled.show()


def scr_game(table, elapsed_s, credits_left, max_min):
    """Game in play: running clock."""
    oled.fill(0)
    header(table, "PLAY")
    m, s = divmod(elapsed_s, 60)
    center("%02d:%02d" % (m, s), 18, 3)
    oled.hline(0, 46, W, 1)
    oled.text("Left: %d" % credits_left, 0, 52)
    oled.text("max%dm" % max_min, W - 48, 52)
    oled.show()


def scr_message(title, lines, inverted=False):
    """Offline / locked / free game / errors."""
    oled.fill(1 if inverted else 0)
    c = 0 if inverted else 1
    center(title, 6, 2, c)
    for i, ln in enumerate(lines):
        center(ln, 32 + i * 11, 1, c)
    oled.show()


def scr_qr_hint(url):
    """Short pay link (QR needs a qrcode lib; text fallback)."""
    oled.fill(0)
    header("Scan / visit")
    for i in range(0, len(url), 16):
        oled.text(url[i:i + 16], 0, 16 + (i // 16) * 10)
    oled.show()


# ---------- demo loop ----------
def demo():
    for i in range(3):
        scr_boot(i)
        time.sleep(1)
    while True:
        scr_idle("Table 1", "174379", "DTCT01", 50, 0)
        time.sleep(4)
        scr_payment(100, "2547****679", 2)
        hold = 5000
        t0 = time.ticks_ms()
        while (left := hold - time.ticks_diff(time.ticks_ms(), t0)) > 0:
            scr_release(left, hold)
            time.sleep_ms(100)
        for s in range(0, 8):
            scr_game("Table 1", 754 + s, 1, 45)
            time.sleep(1)
        scr_message("FREE", ["Free game", "approved by admin"])
        time.sleep(2)
        scr_message("LOCKED", ["Table locked", "See front desk"], inverted=True)
        time.sleep(2)
        scr_message("OFFLINE", ["Reconnecting WiFi", "Cash still OK"])
        time.sleep(2)


if __name__ == "__main__":
    try:
        demo()
    except KeyboardInterrupt:
        oled.fill(0)
        oled.show()
