"""
CueTrack table controller for the ESP32-2432S028 "CYD" touch board.
ESP32 port of device/cuetrack.py (which stays the ESP8266 firmware) driving the touch UI in display.py.

Same broker, credentials, CLIENT_ID and topics as cuetrack.py -> the backend sees the same table.
Pins differ because the CYD screen uses 2 / 12 / 14:
  gate servo  GPIO22 (CN1)    end button  GPIO27 (CN1, to GND, optional)    status LED  onboard RGB
CLIENT_ID is unique per board ('ct-' + factory MAC, or device_id.txt) and self-registers with the backend.
"""
import network
import time
import math
import gc
import machine
import ujson
from machine import Pin, PWM
from umqtt.simple import MQTTClient
import display

SSID = "admin"
PASSWORD = "test@home123"

MQTT_BROKER = "37.60.252.244"
MQTT_USER = "device"
MQTT_PASS = "f05db63b0d7933af9ba945b0466cc44a"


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

CMD_TOPIC = b"esp8266/cmd"
STATUS_TOPIC = b"esp8266/status"
TEMP_TOPIC = b"esp8266/temp"

FIRMWARE = "v1.5.0-cyd"
CT_STATUS = ("cuetrack/%s/status" % CLIENT_ID).encode()
CT_CMD = ("cuetrack/%s/cmd" % CLIENT_ID).encode()
HB_INTERVAL = 15
PING_INTERVAL = 20
last_hb = 0
last_ping = 0
last_publish = 0
temp_step = 0
boot_time = time.time()
reconnects = 0          # MQTT reconnects since boot (sent in the heartbeat)
wifi_drops = 0          # Wi-Fi losses since boot
last_err = ""           # last disconnect reason, sent once after reconnecting


def reset_reason():
    names = {}
    for n in ("PWRON_RESET", "HARD_RESET", "WDT_RESET", "DEEPSLEEP_RESET", "SOFT_RESET", "BROWNOUT_RESET"):
        if hasattr(machine, n):
            names[getattr(machine, n)] = n.replace("_RESET", "").lower()
    return names.get(machine.reset_cause(), str(machine.reset_cause()))


RESET_REASON = reset_reason()

# ---------------- SELF-REGISTRATION ----------------
# First boot: REGISTER:{fw,ip,mac,rssi} on cuetrack/<id>/status. The backend answers REGISTERED:<id>
# on cuetrack/<id>/cmd; we save registered.json and don't register again on later boots.
# REREGISTER from the dashboard, a hard reset (EN button), deleting the file or reflashing starts over.
REG_FILE = "registered.json"


def is_registered():
    try:
        with open(REG_FILE) as f:
            return ujson.load(f).get("id") == CLIENT_ID
    except Exception:
        return False


def mark_registered():
    with open(REG_FILE, "w") as f:
        ujson.dump({"id": CLIENT_ID, "fw": FIRMWARE, "up": time.time() - boot_time}, f)


def clear_registered():
    try:
        import os
        os.remove(REG_FILE)
    except OSError:
        pass


# ---------------- REMOTE LOGGING ----------------
# log(lv, msg) prints, queues and ships LOG:{"lv","m","t"} on cuetrack/<id>/status (Device logs page).
# E/F are also written to flash and re-sent as "[previous boot] ..." after the next connect.
# Levels: D debug, I info, W warning, E error, F fatal.
LOG_FILE = "errlog.txt"
LOG_FILE_MAX = 4096
LOG_Q_MAX = 12          # small: the CYD display leaves little RAM for the Wi-Fi driver
LOG_REMOTE_MIN = "I"    # change remotely with LOGLEVEL:D/I/W/E
_LV = "DIWEF"
_logq = []
_prev_file = False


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
    try:
        import io, sys
        s = io.StringIO()
        sys.print_exception(e, s)
        return s.getvalue().strip()
    except Exception:
        return repr(e)


def load_prev_logs():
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
    """Send queued lines; a failed publish raises so the main loop reconnects and keeps them."""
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
            os.remove(LOG_FILE)
        except OSError:
            pass
        _prev_file = False


def dump_log_file():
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
if RESET_REASON == "hard" and is_registered():
    clear_registered()
    log("I", "Hard reset: registration flag cleared, registering again")

# ---------------- END GAME BUTTON (optional, CN1) ----------------
BTN = Pin(27, Pin.IN, Pin.PULL_UP)
BTN_DEBOUNCE_MS = 80
btn_down_since = None
btn_latched = False
game_active = False
locked = False

client = None

# ---------------- SERVO ----------------
SERVO_PIN = 22
REST_ANGLE = 90
OPEN_ANGLE = 180
OPEN_HOLD_MS = 15000
MOVE_MS = 6000
SERVO_CFG_FILE = "servo.json"
servo = None


def load_servo_cfg():
    global REST_ANGLE, OPEN_ANGLE, OPEN_HOLD_MS, MOVE_MS
    try:
        import ujson
        with open(SERVO_CFG_FILE) as f:
            c = ujson.load(f)
        REST_ANGLE = int(c.get("rest", REST_ANGLE))
        OPEN_ANGLE = int(c.get("open", OPEN_ANGLE))
        OPEN_HOLD_MS = int(c.get("hold", OPEN_HOLD_MS))
        MOVE_MS = int(c.get("move", MOVE_MS))
        print("Servo cfg loaded:", c)
    except Exception:
        pass


def apply_servo_cfg(text):
    global REST_ANGLE, OPEN_ANGLE, OPEN_HOLD_MS, MOVE_MS
    import ujson
    c = ujson.loads(text)
    new = (max(0, min(180, int(c.get("rest", REST_ANGLE)))), max(0, min(180, int(c.get("open", OPEN_ANGLE)))),
           max(200, int(c.get("hold", OPEN_HOLD_MS))), max(100, int(c.get("move", MOVE_MS))))
    if new == (REST_ANGLE, OPEN_ANGLE, OPEN_HOLD_MS, MOVE_MS):
        return
    REST_ANGLE, OPEN_ANGLE, OPEN_HOLD_MS, MOVE_MS = new
    with open(SERVO_CFG_FILE, "w") as f:
        ujson.dump({"rest": REST_ANGLE, "open": OPEN_ANGLE, "hold": OPEN_HOLD_MS, "move": MOVE_MS}, f)
    print("Servo cfg saved:", new)


load_servo_cfg()


# ---------------- WIFI ----------------
def wlan():
    return network.WLAN(network.STA_IF)


def no_power_save(w):
    try:
        w.config(pm=w.PM_NONE)                    # modem sleep drops packets / causes disconnects
    except Exception as e:
        print("pm config:", e)


def connect_wifi():
    w = wlan()
    w.active(True)
    no_power_save(w)
    n = 0
    tried = time.ticks_ms()
    while not w.isconnected():
        st = w.status()
        if n == 0 or (200 <= st < 1000) or time.ticks_diff(time.ticks_ms(), tried) > 15000:
            if n:
                log("W", "Wi-Fi not connected (status %d), retrying" % st)
            try:
                w.disconnect()
            except OSError:
                pass
            try:
                w.connect(SSID, PASSWORD)
            except OSError as e:
                print("connect:", e)
            tried = time.ticks_ms()
        display.boot("WiFi" + "." * (n % 4))
        n += 1
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < 1000:
            display.tick()                        # touch stays responsive (staff menu) while waiting
            time.sleep_ms(20)
    print("WiFi connected:", w.ifconfig())


def read_sensor():
    global temp_step
    temp_step += 1
    return round(25 + math.sin(temp_step / 10) * 3 + (time.ticks_ms() % 5) / 10, 2)


# ---------------- MQTT CALLBACK ----------------
def on_msg(topic, msg):
    global game_active, locked, LOG_REMOTE_MIN
    try:
        raw = msg.decode().strip()
        command = raw.upper()
        print("CMD:", command)
        if command.startswith("PING"):
            nonce = raw.split(":", 1)[1] if ":" in raw else ""
            client.publish(CT_STATUS, ("PONG:" + nonce).encode())
        elif command in ("ON", "OFF"):
            client.publish(STATUS_TOPIC, command)
        elif command == "CW" and locked:
            print("CW ignored: table locked")
            display.message("LOCKED", "Release refused", "", ms=2000)
        elif command.startswith("LOCK"):
            locked = True
            display.lock(raw.split(":", 1)[1].strip() if ":" in raw else "")
        elif command == "UNLOCK":
            locked = False
            display.unlock()
        elif command == "CW":
            game_active = True
            release_balls()
            client.publish(CT_STATUS, b"ACK")
            print("ACK sent")
            display.state("RELEASE", OPEN_HOLD_MS + MOVE_MS)
        elif command.startswith("CFG:"):
            apply_servo_cfg(raw.split(":", 1)[1])
            display.message("SAVED", "Gate calibration", "updated")
        elif command.startswith("DISP:"):
            display.set_info(raw.split(":", 1)[1])
        elif command.startswith("MSG:"):
            parts = raw.split(":", 1)[1].split("|")
            display.message(*(parts + ["", ""])[:3], ms=5000)
        elif command in ("END", "GAME:END"):
            game_active = False
            display.state("IDLE")
        elif command == "OPEN":
            release_balls()
            display.message("TEST", "Gate test", "no credit used")
        elif command == "TEST":
            servo_move(0, 1000); servo_move(90, 1000); servo_move(180, 1000); servo_move(REST_ANGLE, 500)
        elif command == "CCW":
            servo_move(0, OPEN_HOLD_MS); servo_move(REST_ANGLE, MOVE_MS)
        elif command.startswith("ANGLE:"):
            servo_move(int(command.split(":", 1)[1]), 800)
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
            dump_log_file()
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
def rssi():
    try:
        return wlan().status("rssi")
    except Exception:
        return 0


last_low_mem = 0


def send_heartbeat():
    global last_hb, last_low_mem
    gc.collect()                                  # heap reported after collection = real free RAM
    r = rssi()
    free = gc.mem_free()
    client.publish(CT_STATUS, ('HB:{"rssi":%d,"fw":"%s","up":%d,"heap":%d,"rc":%d,"wd":%d,"rst":"%s"}'
                               % (r, FIRMWARE, time.time() - boot_time, free, reconnects, wifi_drops,
                                  RESET_REASON)).encode())
    last_hb = time.time()
    if free < 20000 and time.time() - last_low_mem > 600:
        last_low_mem = time.time()
        log("W", "Low memory: %d bytes free after gc" % free)
    if r and r < -80:
        log("D", "Weak Wi-Fi signal: %d dBm" % r)
    return r


def send_register():
    w = wlan()
    try:
        import ubinascii
        mac = ubinascii.hexlify(w.config("mac"), ":").decode()
    except Exception:
        mac = ""
    client.publish(CT_STATUS, ("REGISTER:" + ujson.dumps({"fw": FIRMWARE, "ip": w.ifconfig()[0], "mac": mac,
                                                          "rssi": rssi()})).encode())
    log("I", "Registration sent as " + CLIENT_ID)


def show_online(r):
    try:
        display.set_online(True, r)               # display errors must not tear down MQTT
    except Exception as e:
        print("display online err:", e)


def connect_mqtt():
    global client, _hello_pending
    gc.collect()
    c = MQTTClient(CLIENT_ID, MQTT_BROKER, user=MQTT_USER, password=MQTT_PASS, keepalive=60)
    c.set_callback(on_msg)
    c.set_last_will(CT_STATUS, b"OFFLINE", retain=True, qos=1)
    c.connect()
    c.sock.settimeout(5)                          # fail fast instead of hanging on a dead link
    c.subscribe(CMD_TOPIC)
    c.subscribe(CT_CMD)
    print("MQTT connected & subscribed")
    client = c
    client.publish(CT_STATUS, b"ONLINE", retain=True, qos=1)
    _hello_pending = True     # DIAG + REGISTER are sent from the main loop (after the display has its RAM)
    show_online(send_heartbeat())


_hello_pending = False


def send_hello():
    global _hello_pending, last_err
    _hello_pending = False
    client.publish(CT_STATUS, ('DIAG:{"rst":"%s","rc":%d,"wd":%d,"err":"%s"}'
                               % (RESET_REASON, reconnects, wifi_drops, last_err.replace('"', "'"))).encode())
    last_err = ""
    if not is_registered():
        send_register()       # repeated on every (re)connect until the backend confirms
    # logs are flushed from the main loop a few at a time: a burst here starves the Wi-Fi driver of RAM


def reconnect(reason=""):
    global client, reconnects, wifi_drops, last_err
    reconnects += 1
    last_err = str(reason)[:40]
    log("W", "Connection lost, reconnecting (%s)" % last_err)
    display.set_online(False)
    try:
        if client:
            client.sock.close()
    except Exception:
        pass
    client = None
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < 2000:
        display.tick()
        motor_update()
        time.sleep_ms(20)
    try:
        if not wlan().isconnected():
            wifi_drops += 1
            last_err = "wifi lost; " + last_err
            log("W", "Wi-Fi lost (drop #%d), reconnecting" % wifi_drops)
            connect_wifi()
        connect_mqtt()
    except Exception as e:
        log("E", "MQTT reconnect failed: %r" % e)


# ---------------- NON-BLOCKING SERVO ----------------
motor_queue = []
motor_job = None
motor_last = 0


def servo_on():
    global servo
    if servo is None:
        servo = PWM(Pin(SERVO_PIN), freq=50)
    return servo


def servo_off():
    global servo
    if servo is not None:
        servo.deinit()
        servo = None


def set_angle(angle):
    angle = max(0, min(180, angle))
    servo_on().duty(int(26 + (angle / 180) * (128 - 26)))     # 0.5-2.5 ms at 50 Hz (10-bit duty)


def servo_move(angle, hold_ms=None):
    motor_queue.append((angle, MOVE_MS if hold_ms is None else hold_ms))


def release_balls():
    servo_move(OPEN_ANGLE, OPEN_HOLD_MS)
    servo_move(REST_ANGLE, MOVE_MS)


def motor_stop():
    global motor_job
    del motor_queue[:]
    motor_job = None
    set_angle(REST_ANGLE)
    servo_move(REST_ANGLE, MOVE_MS)              # let it settle, then release the signal (non-blocking)


def motor_busy():
    return motor_job is not None or len(motor_queue) > 0


def motor_update():
    global motor_job, motor_last
    now = time.ticks_ms()
    if motor_job is None:
        if not motor_queue:
            return
        motor_job = motor_queue.pop(0)
        motor_last = now
        set_angle(motor_job[0])
        return
    if time.ticks_diff(now, motor_last) >= motor_job[1]:
        motor_job = None
        if not motor_queue:
            servo_off()
            print("Servo: done")


# ---------------- END GAME (button + touch) ----------------
def end_game(source):
    global game_active
    if not game_active:
        display.message("NO GAME", "Nothing to end", "", ms=2000)
        display.state("IDLE")
        return
    try:
        client.publish(CT_STATUS, b"END")
        print("END sent (%s)" % source)
        game_active = False
        display.state("IDLE")
    except Exception as e:
        log("W", "END publish failed: %r" % e)
        display.message("OFFLINE", "Could not end", "try again", ms=2500)


def poll_button():
    global btn_down_since, btn_latched
    now = time.ticks_ms()
    if BTN.value():
        btn_down_since = None
        btn_latched = False
        return
    if btn_down_since is None:
        btn_down_since = now
        return
    if btn_latched or time.ticks_diff(now, btn_down_since) < BTN_DEBOUNCE_MS:
        return
    btn_latched = True
    end_game("table button")
    if not game_active:
        display.message("ENDED", "Thanks for", "playing!", ms=3000)


def staff_lock():
    global locked
    locked = True
    print("Locked from the touch screen")


def staff_unlock():
    global locked
    locked = False
    print("Unlocked from the touch screen")


display.on("end_game", lambda: end_game("touch"))
display.on("test_gate", lambda: release_balls())          # gate test, no ACK / no credit
display.on("lock", staff_lock)
display.on("unlock", staff_unlock)


# ---------------- BOOT ----------------
print("CueTrack CYD controller starting in 3 s (hold BOOT or press Ctrl-C to stop)...")
_boot_btn = Pin(0, Pin.IN, Pin.PULL_UP)
for _ in range(30):
    if _boot_btn.value() == 0:
        print("BOOT held: controller skipped, REPL ready")
        import sys
        sys.exit()
    time.sleep_ms(100)

# Crash guard: an uncaught error is saved to flash with its traceback, then the board restarts;
# it reaches the dashboard after the next connect ("[previous boot] ...").
try:
    gc.collect()
    _w = wlan()
    _w.active(True)                               # WiFi first: driver + WPA3 handshake need internal RAM
    no_power_save(_w)
    for _try in range(3):
        try:
            _w.disconnect()
        except OSError:
            pass
        _w.connect(SSID, PASSWORD)
        for _ in range(70):
            if _w.isconnected() or 200 <= _w.status() < 1000:
                break
            time.sleep_ms(100)
        if _w.isconnected():
            print("WiFi connected:", _w.ifconfig())
            break
        log("W", "WiFi try %d failed (status %d)" % (_try + 1, _w.status()))
    if _w.isconnected():
        try:
            connect_mqtt()                        # MQTT before the display takes RAM
        except Exception as e:
            log("E", "Early MQTT connect failed: %r" % e)
            client = None
    display.init()
    display.info["device"] = CLIENT_ID
    display.boot("Gate...")
    set_angle(REST_ANGLE)
    servo_move(REST_ANGLE, MOVE_MS)               # park closed, then release the signal from the loop
    gc.collect()
    gc.threshold(16384)                           # collect early and often: a full heap starves Wi-Fi/MQTT

    connect_wifi()
    display.boot("MQTT...")
    while client is None:
        try:
            connect_mqtt()
        except Exception as e:
            log("E", "MQTT connect failed at boot: %r" % e)
            display.set_online(False)
            reconnect("boot %r" % e)
    if not is_registered():
        display.message("DEVICE ID", CLIENT_ID, "registering...", ms=10000)   # so the installer can find it

    while True:
        motor_update()
        try:
            if client is None:
                raise OSError("no client")
            client.check_msg()
            client.sock.settimeout(5)             # check_msg() resets blocking mode -> restore timeout
            if _hello_pending:
                gc.collect()
                send_hello()
            now = time.time()
            if not motor_busy() and now - last_publish > 5:
                client.publish(TEMP_TOPIC, str(read_sensor()))
                last_publish = now
            hb = None
            if now - last_hb >= HB_INTERVAL:
                hb = send_heartbeat()
                last_ping = now                   # any packet counts as keepalive
            elif now - last_ping >= PING_INTERVAL:
                gc.collect()                      # give lwIP/Wi-Fi buffers room before sending
                client.ping()
                last_ping = now
            if _logq and not motor_busy():
                flush_logs(2)                      # ship queued log lines to the dashboard
        except Exception as e:
            log("W" if isinstance(e, OSError) else "E",
                "Loop error (wifi %s/%s, rssi %s, free %d): %s" % (wlan().isconnected(), wlan().status(), rssi(),
                                                                  gc.mem_free(), exc_text(e)))
            reconnect("%r" % e)
            hb = None
        if hb is not None:
            show_online(hb)
        poll_button()
        display.tick()
        time.sleep_ms(5)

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
