from machine import Pin, SoftI2C
import sh1106

N = 25
ROWS = [33350783, 17052993, 24438109, 24471389, 24467805, 17091905, 33379711, 39424, 26138136, 18499134, 32879163, 1140713, 23055713, 23813794, 17272571, 24125293, 19159028, 98576, 33365329, 17131280, 24404981, 24435651, 24398861, 17161009, 33405385]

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
