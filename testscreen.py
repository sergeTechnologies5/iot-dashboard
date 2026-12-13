import sys
import qrcode

text = sys.argv[1] if len(sys.argv) > 1 else "https://example.com"

qr = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_L)
qr.add_data(text)
qr.make(fit=True)
matrix = qr.get_matrix()
n = len(matrix)
rows = [int("".join("1" if c else "0" for c in r), 2) for r in matrix]

code = f'''from machine import Pin, SoftI2C
import sh1106

N = {n}
ROWS = {rows}

i2c = SoftI2C(scl=Pin(14), sda=Pin(12), freq=400000)
oled = sh1106.SH1106_I2C(128, 64, i2c, addr=0x3C)

s = max(1, 64 // (N + 2))          # module size in pixels, leaves a quiet zone
size = N * s
x0 = (128 - size) // 2
y0 = (64 - size) // 2

oled.fill(1)                        # white background
for y, row in enumerate(ROWS):
    for x in range(N):
        if (row >> (N - 1 - x)) & 1:
            oled.fill_rect(x0 + x * s, y0 + y * s, s, s, 0)   # black module
oled.show()
'''
open("qr_show.py", "w").write(code)
print(f"QR {n}x{n}, wrote qr_show.py  (text: {text})")