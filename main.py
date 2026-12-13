# Boot stub: the controller lives in cuetrack.mpy (pre-compiled with mpy-cross).
# Compiling the full .py source on the ESP8266 needs more RAM than is free -> MemoryError.
# Edit cuetrack.py / display.py on the PC, then run ./deploy.sh
import gc
gc.collect()
import cuetrack
