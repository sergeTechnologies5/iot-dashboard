#!/usr/bin/env bash
# Compile the controller to .mpy bytecode on the PC and upload it to the ESP8266.
# Usage: ./deploy.sh                       (board on the default port)
#        QR_URL=https://x.co/p/T1 ./deploy.sh
#        ./deploy.sh connect /dev/ttyUSB0
set -e
cd "$(dirname "$0")"
# Pay link shown as a QR on the idle screen (keep it short: <= ~30 chars draws at 2x and scans easily)
QR_URL="${QR_URL:-https://PAY.CUETRACK.BRACETECHONOLOGIES.COM}"
# Screen controller: ssd1306 (0.96" OLED) or sh1106 (1.3" OLED, e.g. JMD 1.3A). ROTATE=180 flips it.
# DUO=1: yellow/blue 0.96" module -> the QR is kept inside the blue area (away from the colour gap).
OLED="${OLED:-ssd1306}"
case "$OLED" in ssd1306|sh1106) ;; *) echo "OLED must be ssd1306 or sh1106" >&2; exit 1;; esac
echo "$OLED ${ROTATE:-0}${DUO:+ duo}" > oled.txt

MPY=.venv/bin/mpy-cross
[ -x "$MPY" ] || { python3 -m venv .venv && .venv/bin/pip install -q mpy-cross; }

$MPY -march=xtensa cuetrack.py
$MPY -march=xtensa display.py
$MPY -march=xtensa sh1106.py
python3 make_qr.py "$QR_URL"          # QR is built here: uQR needs more RAM than the board has
echo "Compiled: $(stat -c%s cuetrack.mpy) + $(stat -c%s display.mpy) bytes, screen: $(cat oled.txt)"

# remove old sources on the board so the .mpy files are imported (a .py would win and be compiled on-device)
mpremote "$@" exec "import os
for f in ('cuetrack.py','display.py','sh1106.py','uQR.py','uQR.mpy'):
    try: os.remove(f)
    except OSError: pass" \
  + cp cuetrack.mpy :cuetrack.mpy \
  + cp display.mpy :display.mpy \
  + cp sh1106.mpy :sh1106.mpy \
  + cp oled.txt :oled.txt \
  + cp qr.bin :qr.bin \
  + cp main.py :main.py \
  + reset
echo "Uploaded. Board is restarting."
