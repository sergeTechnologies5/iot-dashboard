"""
Minimal ST7789 driver for a 240x320 SPI TFT (2.4" module) on the ESP32. RGB565, big-endian.
Text uses the built-in 8x8 framebuf font scaled by an integer size.

Wiring (VSPI):  SCL->18  SDA->23  CS->5  DC->16  RST->4  BL->3.3V  VCC->3.3V  GND->GND
"""
import struct
import time

import framebuf
from machine import SPI, Pin

W, H = 240, 320


def rgb(r, g, b):
    return (r & 0xF8) << 8 | (g & 0xFC) << 3 | b >> 3


class ST7789:
    def __init__(self, sck=18, mosi=23, cs=5, dc=16, rst=4, baud=40_000_000, madctl=0x00):
        self.spi = SPI(2, baudrate=baud, polarity=0, phase=0, sck=Pin(sck), mosi=Pin(mosi))
        self.cs = Pin(cs, Pin.OUT, value=1)
        self.dc = Pin(dc, Pin.OUT, value=1)
        self.rst = Pin(rst, Pin.OUT, value=1)
        self._g = framebuf.FrameBuffer(bytearray(8), 8, 8, framebuf.MONO_HLSB)
        self.rst(0); time.sleep_ms(50); self.rst(1); time.sleep_ms(150)
        self._cmd(0x01); time.sleep_ms(150)       # software reset
        self._cmd(0x11); time.sleep_ms(120)       # sleep out
        self._cmd(0x3A, b"\x55")                   # RGB565
        self._cmd(0x36, bytes([madctl]))           # 0x00 portrait (Adafruit rotation 2), 0xC0 flipped
        self._cmd(0x21)                            # inversion on (needed by ST7789 IPS panels)
        self._cmd(0x13)
        self._cmd(0x29); time.sleep_ms(50)        # display on

    # ---------- low level ----------
    def _cmd(self, c, data=None):
        self.cs(0)
        self.dc(0)
        self.spi.write(bytes([c]))
        if data:
            self.dc(1)
            self.spi.write(data)
        self.cs(1)

    def _start(self, x, y, w, h):
        self._cmd(0x2A, struct.pack(">HH", x, x + w - 1))
        self._cmd(0x2B, struct.pack(">HH", y, y + h - 1))
        self.cs(0)
        self.dc(0)
        self.spi.write(b"\x2C")
        self.dc(1)

    def _end(self):
        self.cs(1)

    # ---------- drawing ----------
    def fill_rect(self, x, y, w, h, c):
        x, y = max(0, x), max(0, y)
        w, h = min(w, W - x), min(h, H - y)
        if w <= 0 or h <= 0:
            return
        self._start(x, y, w, h)
        line = struct.pack(">H", c) * w
        for _ in range(h):
            self.spi.write(line)
        self._end()

    def fill(self, c):
        self.fill_rect(0, 0, W, H, c)

    def rect(self, x, y, w, h, c, t=1):
        self.fill_rect(x, y, w, t, c)
        self.fill_rect(x, y + h - t, w, t, c)
        self.fill_rect(x, y, t, h, c)
        self.fill_rect(x + w - t, y, t, h, c)

    def blit(self, x, y, w, h, buf):
        if x < 0 or y < 0 or x + w > W or y + h > H:
            return
        self._start(x, y, w, h)
        self.spi.write(buf)
        self._end()

    def text(self, s, x, y, fg, bg, size=1):
        """Draw s in one SPI burst (background filled). Clipped to the screen width."""
        cell = 8 * size
        s = s[:max(0, (W - x) // cell)]
        if not s or y + cell > H:
            return
        w = len(s) * cell
        buf = bytearray(struct.pack(">H", bg) * (w * cell))
        hi, lo = fg >> 8, fg & 0xFF
        g = self._g
        for i, ch in enumerate(s):
            g.fill(0)
            g.text(ch, 0, 0, 1)
            ox = i * cell
            for py in range(8):
                for px in range(8):
                    if g.pixel(px, py):
                        for dy in range(size):
                            j = ((py * size + dy) * w + ox + px * size) * 2
                            for _ in range(size):
                                buf[j] = hi
                                buf[j + 1] = lo
                                j += 2
        self.blit(x, y, w, cell, buf)

    def center(self, s, y, fg, bg, size=1):
        cell = 8 * size
        s = s[:W // cell]
        self.text(s, (W - len(s) * cell) // 2, y, fg, bg, size)


# OTA test build 1.0.0.1: no logic change. Comments are stripped by mpy-cross, so this unused
# constant is what makes the .mpy (and its sha256) differ, letting the board download the file.
_OTA_TEST_BUILD = "1.0.0.1"
