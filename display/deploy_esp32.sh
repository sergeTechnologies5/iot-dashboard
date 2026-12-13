#!/usr/bin/env bash
# Retired: the CYD now runs the shared CueTrack firmware (device ID, logs, OTA).
# cyd_main.py is kept for reference only.
echo "The CYD build moved to device/cuetrack. Use:"
echo "  BOARD=cyd $(cd "$(dirname "$0")/.." && pwd)/cuetrack/deploy.sh $*"
exit 1
