"""
Interactive touch demo for the CYD - no WiFi / MQTT / backend needed.
    mpremote connect /dev/ttyUSB0 run display/demo.py
First run asks for touch calibration (tap 3 crosses). Then use the screen:
  - Idle: "How to pay", "Help", language button (EN/RW/FR)
  - long-press the 8-ball logo 3 s -> staff PIN (default 1234, you must set a new one)
  - Staff menu "Test gate" simulates a paid game: release countdown -> play timer
  - In play: HOLD the red button 2 s -> confirm -> game ends
"""
import time
import display as d

d.init()
for step in ("Gate...", "WiFi...", "MQTT..."):
    d.boot(step)
    time.sleep_ms(600)

if not d.info.get("acc"):
    d.info.update({"name": "Table 01", "price": 500, "cur": "RWF", "acc": "DTC-01"})

# standalone: wire the touch actions to local fake table events
d.on("test_gate", lambda: d.state("RELEASE", 8000))
d.on("end_game", lambda: print("-> controller would publish END"))
d.on("lock", lambda: print("-> controller would lock the table"))
d.on("unlock", lambda: print("-> controller would unlock the table"))
d.on("lang", lambda l: print("-> language", l))

d.set_online(True, -58)
if d.touch and not d.touch.calibrated:
    d._cal_pts.clear()
    d._open("CAL")

print("Touch demo running - Ctrl-C to stop")
while True:
    d.tick()
    time.sleep_ms(20)
