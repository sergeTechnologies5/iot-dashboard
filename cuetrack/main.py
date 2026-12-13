# Boot stub: the controller lives in cuetrack.mpy (pre-compiled with mpy-cross by deploy.sh).
# Edit cuetrack.py / display.py / st7789.py on the PC, then run ./deploy.sh
# OTA rollback guard: a trial firmware that fails to reach MQTT within 2 boots is replaced by the .bak files.
import gc
try:
    import os, ujson
    with open("ota.json") as f:
        s = ujson.load(f)
    if s.get("trial"):
        if s.get("boots", 0) >= 2:
            for n in s.get("files", []):
                try:
                    os.stat(n + ".bak")
                    try:
                        os.remove(n)
                    except OSError:
                        pass
                    os.rename(n + ".bak", n)
                except OSError:
                    pass
            s["trial"] = False
            s["rolled"] = True
            s["v"] = s.get("pv")
        else:
            s["boots"] = s.get("boots", 0) + 1
        with open("ota.json", "w") as f:
            ujson.dump(s, f)
    s = None
except Exception:
    pass
gc.collect()
import cuetrack
