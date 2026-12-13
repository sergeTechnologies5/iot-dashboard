#!/usr/bin/env bash
# Compile the CueTrack controller to .mpy on the PC and upload it. One firmware, two boards:
#   BOARD=st7789 (default)  ESP32 DevKit + 2.4" ST7789 TFT
#   BOARD=cyd               ESP32-2432S028 touch board (ILI9341 + XPT2046)
# Usage: ./deploy.sh                                   (board on the default port)
#        BOARD=cyd ./deploy.sh connect /dev/ttyUSB1
#        QR_URL=https://x.co/p/T1 ./deploy.sh connect /dev/ttyUSB0
set -e
cd "$(dirname "$0")"
BOARD="${BOARD:-st7789}"
# Pay link shown as a QR on the idle screen (the TFT draws up to ~45-char links at 5x, easy to scan)
QR_URL="${QR_URL:-https://PAY.CUETRACK.BRACETECHONOLOGIES.COM}"

case "$BOARD" in
  st7789) MODS="display st7789";            OTHER="display_cyd ili9341 touch lang" ;;
  cyd)    MODS="display_cyd ili9341 touch lang"; OTHER="display st7789" ;;
  *) echo "BOARD must be st7789 or cyd" >&2; exit 1 ;;
esac

MPY=../.venv/bin/mpy-cross                       # shared with the ESP8266 build in ../
[ -x "$MPY" ] || MPY=.venv/bin/mpy-cross
[ -x "$MPY" ] || { python3 -m venv .venv && .venv/bin/pip install -q mpy-cross && MPY=.venv/bin/mpy-cross; }

# ESP32 = xtensawin (the ESP8266 build uses xtensa)
CP=()
for m in cuetrack ota board $MODS; do
  $MPY -march=xtensawin "$m.py"
  echo "  $m.mpy $(stat -c%s "$m.mpy") bytes"
  CP+=(+ cp "$m.mpy" ":$m.mpy")
done
python3 make_qr.py "$QR_URL"          # QR built on the PC (keeps uQR off the board)
printf '{"board": "%s"}' "$BOARD" > board.json

# remove sources (a .py would win over the .mpy), the other board's display files and old CYD-only builds
RM="'cuetrack.py','ota.py','board.py','display.py','st7789.py','display_cyd.py','ili9341.py','touch.py','lang.py','cyd_main.mpy','cyd_main.py','demo.py','sh1106.py','sh1106.mpy','oled.txt'"
for m in $OTHER; do RM="$RM,'$m.mpy'"; done
mpremote "$@" exec "import os
for f in ($RM):
    try: os.remove(f)
    except OSError: pass" \
  "${CP[@]}" \
  + cp board.json :board.json \
  + cp qr.bin :qr.bin \
  + cp main.py :main.py \
  + reset
echo "Uploaded ($BOARD). Board is restarting."
