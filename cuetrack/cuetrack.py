import sys
if sys.platform != "esp32":   # this build uses ESP32-only pins (27, 19, 34); ESP8266 boards use ../cuetrack.py
    raise SystemExit("Wrong firmware: this is the ESP32 build, board is " + sys.platform + ". Flash device/deploy.sh instead.")
import network
import time
from umqtt.simple import MQTTClient
import machine
from machine import Pin, PWM
import gc
gc.collect()
import board            # board.json profile: pins, display module, boot order
display = __import__(board.DISPLAY)   # ST7789 (display) or CYD touch screen (display_cyd)
gc.collect()
import ota              # over-the-air updates (OTA_PROTOCOL.md)
gc.collect()


SSID = "admin"
PASSWORD = "test@home123"

MQTT_BROKER = "37.60.252.244"   # production VPS (local dev: "10.76.222.205")
MQTT_USER = "device"     # prod: "device" (see deploy/README.md)
MQTT_PASS = "f05db63b0d7933af9ba945b0466cc44a"     # prod device password (deploy/.env MQTT_DEVICE_PASSWORD)
def _device_id():
    """Unique per board: 'ct-' + the ESP32's factory MAC (machine.unique_id), e.g. ct-a4cf12b3c4d8.
    Optional override: put a custom id in device_id.txt on the board (letters, digits, - and _ only)."""
    try:
        with open("device_id.txt") as f:
            v = f.read().strip()
        if v and len(v) <= 40 and all(c.isalpha() or c.isdigit() or c in "-_" for c in v):
            return v
    except OSError:
        pass
    import ubinascii
    return "ct-" + ubinascii.hexlify(machine.unique_id()).decode()


CLIENT_ID = _device_id()  # link this id to a table in the dashboard (shown on the screen at boot)
print("CueTrack device id:", CLIENT_ID)

# ---------------- SELF-REGISTRATION ----------------
# First boot: REGISTER:{fw,ip,mac,rssi} on cuetrack/<id>/status. The backend stores the board and answers
# REGISTERED:<id> on cuetrack/<id>/cmd; we then save registered.json and never register again on later boots.
# REREGISTER from the dashboard (or deleting the file / reflashing) starts over.
REG_FILE = "registered.json"


def is_registered():
    try:
        import ujson
        with open(REG_FILE) as f:
            return ujson.load(f).get("id") == CLIENT_ID
    except Exception:
        return False


def mark_registered():
    import ujson
    with open(REG_FILE, "w") as f:
        ujson.dump({"id": CLIENT_ID, "fw": FIRMWARE, "up": time.time() - boot_time}, f)


def clear_registered():
    try:
        import os
        os.remove(REG_FILE)
    except OSError:
        pass

CMD_TOPIC = b"esp8266/cmd"
STATUS_TOPIC = b"esp8266/status"

# CueTrack per-device topics: link this board to a table with device id = CLIENT_ID
FIRMWARE = "v2.5.0-esp32"
_ota_state = ota.load_state()
if _ota_state.get("v"):
    FIRMWARE = str(_ota_state["v"])   # version installed by the last OTA
display.fw = FIRMWARE                 # shown under "Scan to pay" on the idle screen
ota_confirmed = False                 # trial cleared / rollback reported after the first MQTT connect
CT_STATUS = ("cuetrack/%s/status" % CLIENT_ID).encode()   # ONLINE/OFFLINE (retained), HB, ACK, PONG
CT_CMD = ("cuetrack/%s/cmd" % CLIENT_ID).encode()         # CW, PING:<nonce>, ...
CT_OTA = ("cuetrack/%s/ota" % CLIENT_ID).encode()         # binary OTA chunks (subscribed only while updating)
HB_INTERVAL = 15        # seconds; backend marks the table offline after 45 s of silence
last_hb = 0
boot_time = time.time()

# Connection hardening (broker log showed random "exceeded timeout" drops with k20)
KEEPALIVE = 60          # broker drops us after 1.5x this with no traffic; 20 s was too tight for a shaky link
WDT_MS = 120000         # hardware watchdog: reboot if the loop hangs (e.g. a socket stuck mid-connect)
wdt = None
reconnects = 0          # MQTT reconnects since boot (sent in the heartbeat)
wifi_drops = 0          # Wi-Fi losses since boot
last_err = ""           # last disconnect reason, sent once after reconnecting


def feed():
    if wdt is not None:
        wdt.feed()


def reset_reason():
    names = {}
    for n in ("PWRON_RESET", "HARD_RESET", "WDT_RESET", "DEEPSLEEP_RESET", "SOFT_RESET", "BROWNOUT_RESET"):
        if hasattr(machine, n):
            names[getattr(machine, n)] = n.replace("_RESET", "").lower()
    return names.get(machine.reset_cause(), str(machine.reset_cause()))


RESET_REASON = reset_reason()   # brownout = servo/power dip, wdt = hang, pwron = power cut

# ---------------- REMOTE LOGGING ----------------
# log("E", ...) prints, queues the line and ships it to the dashboard as LOG:{"lv","m","t"} on cuetrack/<id>/status
# (Device logs page). Errors (E) and fatal crashes (F) are also written to flash so they survive a reboot or
# an offline period and are sent as "[previous boot] ..." after the next connect.
# Levels: D debug, I info, W warning, E error, F fatal.
import ujson
LOG_FILE = "errlog.txt"
LOG_FILE_MAX = 4096     # bytes; the file restarts when full
LOG_Q_MAX = 30          # lines kept in RAM while offline (oldest dropped)
LOG_REMOTE_MIN = "I"    # lowest level sent to the dashboard (change remotely with LOGLEVEL:D/I/W/E)
_LV = "DIWEF"
_logq = []
_prev_file = False      # a log file from an earlier boot is waiting to be confirmed sent


def _persist(lv, msg):
    try:
        import os
        try:
            size = os.stat(LOG_FILE)[6]
        except OSError:
            size = 0
        with open(LOG_FILE, "a" if size < LOG_FILE_MAX else "w") as f:
            f.write("%s|%d|%s\n" % (lv, time.time() - boot_time, msg.replace("\n", " / ")))
    except Exception:
        pass


def log(lv, msg, persist=None):
    msg = str(msg)[:400]
    print("[%s] %s" % (lv, msg))
    if _LV.find(lv) >= _LV.find(LOG_REMOTE_MIN):
        if len(_logq) >= LOG_Q_MAX:
            _logq.pop(0)
        _logq.append((lv, msg, time.time() - boot_time))
    if persist or (persist is None and lv in ("E", "F")):
        _persist(lv, msg)


def exc_text(e):
    """Full traceback as one string (file/line numbers), for remote debugging."""
    try:
        import io, sys
        s = io.StringIO()
        sys.print_exception(e, s)
        return s.getvalue().strip()
    except Exception:
        return repr(e)


def load_prev_logs():
    """Queue the errors saved before the last reboot (sent once MQTT is up)."""
    global _prev_file
    try:
        with open(LOG_FILE) as f:
            lines = [l for l in f.read().split("\n") if l]
    except OSError:
        return
    for ln in lines[-15:]:
        p = ln.split("|", 2)
        if len(p) == 3:
            _logq.append((p[0], "[previous boot] " + p[2], int(p[1]) if p[1].isdigit() else 0))
    _prev_file = True


def flush_logs(max_lines=10):
    """Send queued lines; a failed publish raises so the main loop reconnects and keeps them for later."""
    global _prev_file
    n = 0
    while _logq and n < max_lines:
        lv, msg, t = _logq[0]
        client.publish(CT_STATUS, ("LOG:" + ujson.dumps({"lv": lv, "m": msg, "t": t})).encode())
        _logq.pop(0)
        n += 1
    if _prev_file and not _logq:
        try:
            import os
            os.remove(LOG_FILE)   # everything on flash has now reached the dashboard
        except OSError:
            pass
        _prev_file = False


def dump_log_file():
    """DUMPLOG command: re-send whatever is still on flash."""
    try:
        with open(LOG_FILE) as f:
            lines = [l for l in f.read().split("\n") if l][-20:]
    except OSError:
        lines = []
    if not lines:
        log("I", "DUMPLOG: flash log is empty")
    for ln in lines:
        p = ln.split("|", 2)
        _logq.append((p[0] if len(p) == 3 else "I", "[flash] " + (p[2] if len(p) == 3 else ln), 0))


load_prev_logs()
log("I", "Boot %s · id %s · reset: %s · free mem %d" % (FIRMWARE, CLIENT_ID, RESET_REASON, gc.mem_free()))
if RESET_REASON in ("brownout", "wdt"):
    log("E", "Abnormal reset: %s" % ("power dip (brownout)" if RESET_REASON == "brownout" else "watchdog (loop hung)"))
last_low_mem = 0

# Hard reset (EN/RST button) = installer asking to register again: drop the flag so REGISTER is sent after connect.
# Power cuts (pwron), watchdog and soft resets keep the flag, so normal reboots never re-register.
if RESET_REASON == "hard" and is_registered():
    clear_registered()
    log("I", "Hard reset: registration flag cleared, registering again")

LEDS = [machine.Pin(p, machine.Pin.OUT, value=1 if board.LED_ACTIVE_LOW else 0) for p in board.LED_PINS]

# ---------------- END GAME BUTTON ----------------
# Push button on GPIO27 to GND; the internal pull-up is used, so no resistor needed.
# (GPIO12 is avoided on the ESP32: it is a strapping pin and a pull-up there can stop the boot.)
BTN_PIN = board.BTN_PIN
BTN_ACTIVE_LOW = True
BTN_DEBOUNCE_MS = 80
BTN = Pin(BTN_PIN, Pin.IN, Pin.PULL_UP)
btn_down_since = None
btn_latched = False
game_active = False     # set on CW, cleared on END: stops a floating pin ending games at random
locked = False          # set by LOCK from the dashboard; re-sent by the backend on reconnect

client = None

# ---------------- SERVO (ball release gate) ----------------
# Servo signal on GPIO19, 50 Hz, 500-2400 us pulse. Power the servo from 5 V (VIN) with a common GND.
SERVO_PIN = board.SERVO_PIN
REST_ANGLE = 90         # gate closed / idle position
OPEN_ANGLE = 180        # gate open: balls released
OPEN_HOLD_MS = 15000     # how long the gate stays open
MOVE_MS = 6000           # time allowed for the servo to reach a position
SPEED_DPS = 0            # sweep speed in degrees/second from the dashboard; 0 = full speed (jump)

servo = None
servo_pos = None         # last angle written to the servo (None = unknown, e.g. right after boot)

# Calibration set by a Super Admin in the dashboard (CFG:{...}); persisted so it survives reboots
SERVO_CFG_FILE = "servo.json"


def load_servo_cfg():
    global REST_ANGLE, OPEN_ANGLE, OPEN_HOLD_MS, MOVE_MS, SPEED_DPS
    try:
        import ujson
        with open(SERVO_CFG_FILE) as f:
            c = ujson.load(f)
        REST_ANGLE = int(c.get("rest", REST_ANGLE))
        OPEN_ANGLE = int(c.get("open", OPEN_ANGLE))
        OPEN_HOLD_MS = int(c.get("hold", OPEN_HOLD_MS))
        MOVE_MS = int(c.get("move", MOVE_MS))
        SPEED_DPS = int(c.get("speed", SPEED_DPS))
        print("Servo cfg loaded:", c)
    except Exception:
        pass  # no saved calibration yet: keep defaults


def apply_servo_cfg(text):
    global REST_ANGLE, OPEN_ANGLE, OPEN_HOLD_MS, MOVE_MS, SPEED_DPS
    import ujson
    c = ujson.loads(text)
    speed = int(c.get("speed", SPEED_DPS))
    new = (max(0, min(180, int(c.get("rest", REST_ANGLE)))), max(0, min(180, int(c.get("open", OPEN_ANGLE)))),
           max(200, int(c.get("hold", OPEN_HOLD_MS))), max(100, int(c.get("move", MOVE_MS))),
           0 if speed <= 0 else max(10, min(720, speed)))
    if new == (REST_ANGLE, OPEN_ANGLE, OPEN_HOLD_MS, MOVE_MS, SPEED_DPS):
        return
    REST_ANGLE, OPEN_ANGLE, OPEN_HOLD_MS, MOVE_MS, SPEED_DPS = new
    with open(SERVO_CFG_FILE, "w") as f:
        ujson.dump({"rest": REST_ANGLE, "open": OPEN_ANGLE, "hold": OPEN_HOLD_MS, "move": MOVE_MS,
                    "speed": SPEED_DPS}, f)
    print("Servo cfg saved:", new)


def sweep_ms():
    """Time one rest<->open sweep takes at the configured speed (0 at full speed)."""
    return abs(OPEN_ANGLE - REST_ANGLE) * 1000 // SPEED_DPS if SPEED_DPS > 0 else 0


load_servo_cfg()


# ---------------- WIFI ----------------
def connect_wifi():
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    try:
        wlan.config(pm=wlan.PM_NONE)   # no modem sleep: power-save naps make the radio miss MQTT traffic
    except Exception:
        pass
    if wlan.isconnected():
        return
    try:
        wlan.disconnect()
    except Exception:
        pass
    wlan.connect(SSID, PASSWORD)
    n = 0
    while not wlan.isconnected():
        feed()
        display.boot("WiFi" + "." * (n % 4))
        n += 1
        if n % 20 == 0:                # stuck for 20 s: start the association again
            log("W", "Wi-Fi not connected after %ds (status %s), retrying" % (n, wlan.status()))
            try:
                wlan.disconnect()
                wlan.connect(SSID, PASSWORD)
            except Exception:
                pass
        time.sleep(1)
    print("WiFi connected:", wlan.ifconfig())


# ---------------- LED ----------------
def set_led(state):
    on = state == "ON"
    for p in LEDS:
        p.value(on != board.LED_ACTIVE_LOW)


# ---------------- MQTT CALLBACK ----------------
def on_msg(topic, msg):
    global game_active, locked, LOG_REMOTE_MIN
    if topic == CT_OTA:
        try:
            ota.handle_chunk(msg)         # binary: never decode
        except Exception as e:
            log("E", "OTA chunk failed: " + exc_text(e))
            ota.cancel("error %r" % e)
        return
    try:
        raw = msg.decode().strip()
        command = raw.upper()
        print("CMD:", command[:80])
        if command == "OTA:CANCEL":
            ota.cancel()
        elif command.startswith("OTA:"):
            feed()
            ota.start(raw[4:], client, CLIENT_ID, log, busy=game_active or locked or motor_busy(), fw=FIRMWARE)
        elif ota.active() and (command in ("CW", "OPEN", "CCW", "TEST") or command.startswith("ANGLE:")):
            log("W", "%s ignored: OTA in progress" % command)   # no ACK -> backend refunds
        elif command.startswith("PING"):
            # CueTrack ping: echo the nonce straight back
            nonce = raw.split(":", 1)[1] if ":" in raw else ""
            client.publish(CT_STATUS, ("PONG:" + nonce).encode())
        elif command in ["ON", "OFF"]:
            set_led(command)
            client.publish(STATUS_TOPIC, command)
        elif command == "CW" and locked:
            print("CW ignored: table locked")    # no ACK -> backend fails the release and refunds
            display.message("LOCKED", "Release refused", "", ms=2000)
        elif command.startswith("LOCK"):
            locked = True
            reason = raw.split(":", 1)[1].strip() if ":" in raw else ""
            display.lock(reason)
        elif command == "UNLOCK":
            locked = False
            display.unlock()
        elif command == "CW":
            game_active = True
            release_balls()                   # open the gate, hold, close (non-blocking)
            # CueTrack: acknowledge the release right away (backend fails + refunds after 15 s without ACK)
            client.publish(CT_STATUS, b"ACK")
            print("ACK sent")
            display.state("RELEASE", OPEN_HOLD_MS + MOVE_MS + 2 * sweep_ms())
        elif command.startswith("CFG:"):
            apply_servo_cfg(raw.split(":", 1)[1])   # calibration from the dashboard
            display.message("SAVED", "Gate calibration", "updated")
        elif command.startswith("DISP:"):
            display.set_info(raw.split(":", 1)[1])  # table name / paybill / account / price
        elif command.startswith("MSG:"):
            parts = raw.split(":", 1)[1].split("|")   # MSG:TITLE|line 1|line 2
            display.message(*(parts + ["", ""])[:3], ms=5000)
        elif command in ("END", "GAME:END"):
            game_active = False               # backend ended the game (portal / button / timeout)
            display.state("IDLE")
        elif command == "OPEN":
            release_balls()                   # calibration test: full cycle, no ACK / no credit
            display.message("TEST", "Gate test", "no credit used")
        elif command == "TEST":
            # sweep 0 -> 90 -> 180 -> 90, to check wiring
            servo_move(0, 1000); servo_move(90, 1000); servo_move(180, 1000); servo_move(REST_ANGLE, 500)
        elif command == "CCW":
            servo_move(0, OPEN_HOLD_MS); servo_move(REST_ANGLE, MOVE_MS)
        elif command.startswith("ANGLE:"):
            servo_move(int(command.split(":", 1)[1]), 800)   # manual positioning, e.g. ANGLE:45
        elif command == "STOP":
            motor_stop()
        elif command.startswith("LOGLEVEL:"):
            lv = command.split(":", 1)[1].strip()[:1]
            if lv and lv in _LV:
                LOG_REMOTE_MIN = lv
                log("I", "Remote log level set to " + lv)
        elif command.startswith("REGISTERED"):
            rid = raw.split(":", 1)[1].strip() if ":" in raw else CLIENT_ID
            if rid == CLIENT_ID and not is_registered():
                mark_registered()
                log("I", "Registered with the backend as " + CLIENT_ID)
                display.message("REGISTERED", CLIENT_ID, "assign in dashboard", ms=8000)
        elif command == "REREGISTER":
            clear_registered()
            log("I", "Re-registration requested")
            send_register()
        elif command == "DUMPLOG":
            dump_log_file()                   # re-send the errors still stored on flash
        elif command == "REBOOT":
            log("W", "Reboot requested from the dashboard", persist=True)
            try:
                flush_logs(30)
            except Exception:
                pass
            time.sleep_ms(500)
            machine.reset()
        else:
            log("W", "Unknown command: " + raw[:60])

    except Exception as e:
        log("E", "Command '%s' failed: %s" % (str(msg)[:40], exc_text(e)))


# ---------------- MQTT CONNECT ----------------
def send_heartbeat():
    global last_hb
    if board.EARLY_NET:
        gc.collect()          # CYD: give lwIP room before sending
    try:
        rssi = network.WLAN(network.STA_IF).status("rssi")
    except Exception:
        rssi = 0
    up = time.time() - boot_time
    client.publish(CT_STATUS, ('HB:{"rssi":%d,"fw":"%s","up":%d,"heap":%d,"rc":%d,"wd":%d,"rst":"%s","board":"%s"}'
                               % (rssi, FIRMWARE, up, gc.mem_free(), reconnects, wifi_drops, RESET_REASON,
                                  board.NAME)).encode())
    last_hb = time.time()
    try:
        display.set_online(True, rssi)   # display errors must not tear down MQTT
    except Exception as e:
        print("display online err:", e)
    global last_low_mem
    free = gc.mem_free()
    if free < 20000 and time.time() - last_low_mem > 600:   # warn at most every 10 min
        last_low_mem = time.time()
        gc.collect()
        log("W", "Low memory: %d bytes free (%d after gc)" % (free, gc.mem_free()))
    if rssi and rssi < -80:
        log("D", "Weak Wi-Fi signal: %d dBm" % rssi)


def connect_mqtt():
    global client, _hello_pending
    if client is not None:
        try:
            client.sock.close()   # free the dead socket (repeated reconnects otherwise leak them)
        except Exception:
            pass
    gc.collect()
    # keepalive 60: tolerates short Wi-Fi/ISP stalls; the backend watchdog still flags silence after 45 s
    c = MQTTClient(CLIENT_ID, MQTT_BROKER, user=MQTT_USER, password=MQTT_PASS, keepalive=KEEPALIVE)
    c.set_callback(on_msg)
    c.set_last_will(CT_STATUS, b"OFFLINE", retain=True, qos=1)
    c.connect()
    if board.EARLY_NET:
        c.sock.settimeout(5)  # CYD: fail fast instead of hanging on a dead link
    c.subscribe(CMD_TOPIC)
    c.subscribe(CT_CMD)

    print("MQTT connected & subscribed")
    client = c
    ota.on_connect(c)         # resubscribe the chunk topic if an update is running
    client.publish(CT_STATUS, b"ONLINE", retain=True, qos=1)
    if board.EARLY_NET:
        _hello_pending = True  # DIAG/REGISTER/OTA confirm sent from the main loop once the display has its RAM
        send_heartbeat()
    else:
        send_hello()
        send_heartbeat()
        flush_logs(30)        # errors from the offline period / previous boot


_hello_pending = False


def send_hello():
    global _hello_pending, last_err
    _hello_pending = False
    ota_after_connect()
    # diagnostics: why we (re)connected — shows up in the dashboard activity / device logs
    client.publish(CT_STATUS, ('DIAG:{"rst":"%s","rc":%d,"wd":%d,"err":"%s"}'
                               % (RESET_REASON, reconnects, wifi_drops, last_err.replace('"', "'"))).encode())
    last_err = ""
    if not is_registered():
        send_register()       # repeated on every (re)connect until the backend confirms


def ota_after_connect():
    """First connect after an OTA: confirm the trial (rollback guard in main.py) or report a rollback."""
    global ota_confirmed
    if ota_confirmed:
        return
    st = ota.load_state()
    try:
        if st.get("rolled"):
            client.publish(CT_STATUS, ("OTA:FAIL:" + ujson.dumps({"job": st.get("job"), "err": "rolled back"})).encode())
            log("E", "OTA job %s rolled back" % st.get("job"))
            st["rolled"] = False
            ota.save_state(st)
        elif st.get("trial"):
            st["trial"] = False
            st["boots"] = 0
            ota.save_state(st)
            log("I", "OTA %s confirmed" % st.get("v"))
        ota_confirmed = True
    except OSError:
        raise
    except Exception as e:
        log("E", "OTA state: %r" % e)
        ota_confirmed = True


def send_register():
    import ujson
    wlan = network.WLAN(network.STA_IF)
    try:
        import ubinascii
        mac = ubinascii.hexlify(wlan.config("mac"), ":").decode()
    except Exception:
        mac = ""
    try:
        rssi = wlan.status("rssi")
    except Exception:
        rssi = 0
    client.publish(CT_STATUS, ("REGISTER:" + ujson.dumps({"fw": FIRMWARE, "ip": wlan.ifconfig()[0], "mac": mac, "rssi": rssi,
                                                          "board": board.NAME})).encode())
    log("I", "Registration sent as " + CLIENT_ID)


# ---------------- RECONNECT LOGIC ----------------
def reconnect(reason=""):
    global reconnects, wifi_drops, last_err
    reconnects += 1
    last_err = str(reason)[:40]
    log("W", "Connection lost, reconnecting (%s)" % last_err)
    display.set_online(False)
    display.tick()
    feed()
    if not network.WLAN(network.STA_IF).isconnected():
        wifi_drops += 1
        last_err = "wifi lost; " + last_err
        log("W", "Wi-Fi lost (drop #%d), reconnecting" % wifi_drops)
        connect_wifi()               # the old code only retried MQTT, so a Wi-Fi drop meant minutes offline
    time.sleep(2)
    feed()
    try:
        connect_mqtt()
    except Exception as e:
        log("E", "MQTT reconnect failed: %r" % e)


# ---------------- NON-BLOCKING SERVO ----------------
# Moves are queued as (angle, hold_ms) and run by motor_update() from the main loop,
# so MQTT, heartbeats and PING keep working while the gate moves.
# With SPEED_DPS > 0 the gate sweeps towards the target in small steps; hold_ms starts on arrival.
motor_queue = []        # items: (angle, hold_ms)
motor_job = None        # current (angle, hold_ms)
motor_last = 0          # ticks_ms of the last step, then of the arrival
motor_arrived = False   # current job reached its angle (hold timer running)


def servo_on():
    global servo
    if servo is None:
        servo = PWM(Pin(SERVO_PIN), freq=50)
    return servo


def servo_off():
    # Release the PWM signal so the servo stops buzzing/holding
    global servo
    if servo is not None:
        servo.deinit()
        servo = None


def set_angle(angle):
    """Moves the servo to 0-180 degrees: 500-2400 us pulse (same as the Arduino attach(pin, 500, 2400))."""
    global servo_pos
    angle = max(0, min(180, angle))
    servo_pos = angle
    us = 500 + (2400 - 500) * angle / 180
    servo_on().duty_ns(int(us * 1000))


def servo_move(angle, hold_ms=MOVE_MS):
    motor_queue.append((angle, hold_ms))
    print("Servo: queued", angle, "deg for", hold_ms, "ms")


def release_balls():
    servo_move(OPEN_ANGLE, OPEN_HOLD_MS)
    servo_move(REST_ANGLE, MOVE_MS)


def motor_stop():
    global motor_job
    del motor_queue[:]
    motor_job = None
    set_angle(REST_ANGLE)
    time.sleep_ms(MOVE_MS)
    servo_off()


def motor_busy():
    return motor_job is not None or len(motor_queue) > 0


def motor_update():
    global motor_job, motor_last, motor_arrived
    now = time.ticks_ms()
    if motor_job is None:
        if not motor_queue:
            return
        motor_job = motor_queue.pop(0)
        motor_last = now
        motor_arrived = SPEED_DPS <= 0 or servo_pos is None
        if motor_arrived:
            set_angle(motor_job[0])       # full speed (or position unknown): jump straight there
        return
    if not motor_arrived:
        target = motor_job[0]
        step = SPEED_DPS * time.ticks_diff(now, motor_last) / 1000
        if step <= 0:
            return
        motor_last = now
        if abs(target - servo_pos) <= step:
            set_angle(target)
            motor_arrived = True          # hold timer starts now
        else:
            set_angle(servo_pos + step if target > servo_pos else servo_pos - step)
        return
    if time.ticks_diff(now, motor_last) >= motor_job[1]:
        motor_job = None
        if not motor_queue:
            servo_off()
            print("Servo: done")


def run_motor_for(ms):
    # Service the servo queue for up to `ms`
    t0 = time.ticks_ms()
    while motor_busy() and time.ticks_diff(time.ticks_ms(), t0) < ms:
        motor_update()
        time.sleep_ms(5)



# ---------------- MAIN ----------------
def poll_button():
    """Debounced End-game button: publish END once per press while a game is active."""
    global btn_down_since, btn_latched, game_active
    pressed = (BTN.value() == 0) if BTN_ACTIVE_LOW else (BTN.value() == 1)
    now = time.ticks_ms()
    if not pressed:
        btn_down_since = None
        btn_latched = False
        return
    if btn_down_since is None:
        btn_down_since = now
        return
    if btn_latched or time.ticks_diff(now, btn_down_since) < BTN_DEBOUNCE_MS:
        return
    btn_latched = True                # one END per press, release to arm again
    end_game("table button")


def end_game(source):
    global game_active
    if not game_active:
        print("END (%s): no game in play" % source)
        display.message("NO GAME", "Nothing to end", "", ms=2000)
        return
    try:
        client.publish(CT_STATUS, b"END")
        print("END sent (%s)" % source)
        game_active = False
        display.message("ENDED", "Thanks for", "playing!", ms=3000)
        display.state("IDLE")
    except Exception as e:
        log("W", "END publish failed: %r" % e)
        display.message("OFFLINE", "Could not end", "try again", ms=2500)


def staff_lock():
    global locked
    locked = True
    log("I", "Locked from the touch screen")


def staff_unlock():
    global locked
    locked = False
    log("I", "Unlocked from the touch screen")


if hasattr(display, "on"):            # CYD touch UI events
    display.on("end_game", lambda: end_game("touch"))
    display.on("test_gate", lambda: None if ota.active() else release_balls())   # no ACK / no credit
    display.on("lock", staff_lock)
    display.on("unlock", staff_unlock)

# ---------------- SAFE BOOT ----------------
# 3 s window so mpremote / Thonny can interrupt before Wi-Fi and the main loop start.
# Hold the BOOT button (GPIO0) during this window to skip main.py and stay in the REPL.
print("CueTrack controller starting in 3 s (hold BOOT or press Ctrl-C to stop)...")
_flash = Pin(0, Pin.IN, Pin.PULL_UP)
for _ in range(30):
    if _flash.value() == 0:
        print("BOOT held: main.py skipped, REPL ready")
        import sys
        sys.exit()
    time.sleep_ms(100)

# Everything below runs inside a crash guard: an uncaught error is saved to flash with its traceback,
# then the board restarts; the error reaches the dashboard after the next connect ("[previous boot] ...").
try:
    if board.EARLY_NET:
        # CYD: Wi-Fi driver + TLS-free MQTT need internal RAM, so connect before the display allocates
        gc.collect()
        _w = network.WLAN(network.STA_IF)
        _w.active(True)
        try:
            _w.config(pm=_w.PM_NONE)
        except Exception:
            pass
        try:
            _w.connect(SSID, PASSWORD)
        except OSError:
            pass
        for _ in range(100):
            if _w.isconnected() or 200 <= _w.status() < 1000:
                break
            time.sleep_ms(100)
        if _w.isconnected():
            try:
                connect_mqtt()
            except Exception as e:
                log("E", "Early MQTT connect failed: %r" % e)
                client = None
        _w = None
    display.fw = FIRMWARE
    display.init()
    if hasattr(display, "info"):
        display.info["device"] = CLIENT_ID
    display.boot("Gate...")
    if board.EARLY_NET:
        gc.collect()
        gc.threshold(16384)  # collect early and often: a full heap starves Wi-Fi/MQTT

    # park the gate closed at boot, then release the signal
    set_angle(REST_ANGLE)
    time.sleep_ms(MOVE_MS)
    servo_off()

    # watchdog after the safe-boot window: a hung socket/connect reboots the board instead of staying offline
    try:
        wdt = machine.WDT(timeout=WDT_MS)
    except Exception as e:
        print("WDT unavailable:", e)

    connect_wifi()
    display.boot("MQTT...")
    while client is None:
        try:
            connect_mqtt()
        except Exception as e:
            log("E", "MQTT connect failed at boot: %r" % e)
            feed()
            time.sleep(3)
    if not is_registered():
        display.message("DEVICE ID", CLIENT_ID, "registering...", ms=10000)   # so the installer can find it

    while True:
        if motor_busy():
            run_motor_for(40)    # drive the stepper in bursts; MQTT is polled between bursts
        try:
            client.check_msg()   # non-blocking
            if board.EARLY_NET:
                client.sock.settimeout(5)   # check_msg() resets blocking mode -> restore timeout
            if _hello_pending:
                gc.collect()
                send_hello()

            ota.tick()           # OTA chunk retries / timeout
            now = time.time()
            # CueTrack heartbeat (presence)
            if now - last_hb >= HB_INTERVAL:
                send_heartbeat()

            if _logq and not motor_busy():
                flush_logs(2 if board.EARLY_NET else 10)   # ship queued log lines to the dashboard

        except OSError as e:
            log("W", "Network error in loop: %r" % e)
            reconnect("oserror %s" % e)

        except Exception as e:
            log("E", "Unexpected error in loop: " + exc_text(e))
            reconnect("error %s" % e)

        feed()
        poll_button()            # End-game button on GPIO27
        display.tick()           # redraws only on change / once a second (servo PWM keeps running)
        if not motor_busy():
            time.sleep_ms(5)     # idle: don't spin the CPU

except KeyboardInterrupt:
    print("Stopped (Ctrl-C)")
except Exception as e:
    log("F", "FATAL crash, rebooting: " + exc_text(e))
    try:
        flush_logs(30)
    except Exception:
        pass
    time.sleep(5)
    machine.reset()


# OTA test build 1.0.0.1: no logic change. Comments are stripped by mpy-cross, so this unused
# constant is what makes the .mpy (and its sha256) differ, letting the board download the file.
_OTA_TEST_BUILD = "1.0.0.1"
