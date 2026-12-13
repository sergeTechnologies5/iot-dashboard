#!/usr/bin/env bash
# Build an OTA release bundle: compiles the CueTrack modules to release/*.mpy and prints name,size,sha256
# (upload these files in the dashboard Firmware page).
set -e
cd "$(dirname "$0")"
MPY=../.venv/bin/mpy-cross
[ -x "$MPY" ] || MPY=.venv/bin/mpy-cross
[ -x "$MPY" ] || { python3 -m venv .venv && .venv/bin/pip install -q mpy-cross && MPY=.venv/bin/mpy-cross; }
mkdir -p release
echo "name,size,sha256"
for m in cuetrack ota board display st7789 display_cyd ili9341 touch lang; do
  "$MPY" -march=xtensawin -o "release/$m.mpy" "$m.py"
  echo "$m.mpy,$(stat -c%s "release/$m.mpy"),$(sha256sum "release/$m.mpy" | cut -d' ' -f1)"
done
