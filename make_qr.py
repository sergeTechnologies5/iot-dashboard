"""Build qr.bin for the table screen on the PC (the ESP8266 has too little RAM to run uQR).
Usage: python3 make_qr.py "http://10.76.222.205:3004"   -> writes qr.bin
Format: 1 byte size N, then N rows of ceil(N/8) bytes, MSB = leftmost module.
"""
import re
import sys

sys.modules.setdefault("ure", re)          # uQR imports MicroPython's ure
import warnings
warnings.filterwarnings("ignore")
from uQR import QRCode, ERROR_CORRECT_L  # noqa: E402

url = (sys.argv[1] if len(sys.argv) > 1 else "https://example.com/pay").upper()  # UPPERCASE -> alphanumeric mode: smaller QR, bigger border
q = QRCode(error_correction=ERROR_CORRECT_L, border=0)
q.add_data(url)
m = q.get_matrix()
n = len(m)
stride = (n + 7) // 8
out = bytearray([n])
for row in m:
    b = bytearray(stride)
    for x, v in enumerate(row):
        if v:
            b[x // 8] |= 0x80 >> (x % 8)
    out += b
open("qr.bin", "wb").write(out)
scale = 2 if (n + 2) * 2 <= 64 else 1
print("qr.bin: %r -> %dx%d modules, %d bytes, drawn at %dx (%d px)%s" % (
    url, n, n, len(out), scale, (n + 2) * scale, "" if scale == 2 else "  <- shorten the link to scan easily"))
