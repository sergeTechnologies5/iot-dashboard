# Board profile: board.json {"board": "st7789"|"cyd"} written by deploy.sh (never touched by OTA).
NAME = "st7789"
try:
    import ujson
    with open("board.json") as _f:
        NAME = ujson.load(_f).get("board", NAME)
except Exception:
    pass

SHARED = ("cuetrack.mpy", "ota.mpy", "board.mpy")
if NAME == "cyd":                 # ESP32-2432S028 touch board (ILI9341 + XPT2046)
    SERVO_PIN = 22
    BTN_PIN = 27
    LED_PINS = (4, 16, 17)        # onboard RGB, active low
    LED_ACTIVE_LOW = True
    DISPLAY = "display_cyd"
    EARLY_NET = True              # Wi-Fi + MQTT before the display allocates its RAM
    FILES = SHARED + ("display_cyd.mpy", "ili9341.mpy", "touch.mpy", "lang.mpy")
else:                             # ESP32 DevKit + 2.4" ST7789
    NAME = "st7789"
    SERVO_PIN = 19
    BTN_PIN = 27
    LED_PINS = (2,)               # blue LED, active high
    LED_ACTIVE_LOW = False
    DISPLAY = "display"
    EARLY_NET = False
    FILES = SHARED + ("display.mpy", "st7789.mpy")
