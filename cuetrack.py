import network
import time
from umqtt.simple import MQTTClient
import machine
from machine import Pin, PWM
import gc
gc.collect()
import display          # OLED table screen (optional: no-op if not connected)
gc.collect()


SSID = "admin"
PASSWORD = "test@home123"

MQTT_BROKER = "37.60.252.244"   # production VPS (local dev: "10.76.222.205")
MQTT_USER = "device"     # prod: "device" (see deploy/README.md)
MQTT_PASS = "f05db63b0d7933af9ba945b0466cc44a"     # prod device password (deploy/.env MQTT_DEVICE_PASSWORD)


def _device_id():
    """Unique per board: 'ct-' + the ESP8266 chip id (machine.unique_id), e.g. ct-1a7d9f00.
    Optional override: a custom id in device_id.txt (letters, digits, - and _)."""
    try:
        with open("device_id.txt") as f:
            v = f.read().strip()
        if v and len(v) <= 40 and all(c.isalpha() or c.isdigit() or c in "-_" for c in v):
            return v
    except OSError:
        pass
    import ubinascii
    return "ct-" + ubinascii.hexlify(machine.unique_id()).decode()


CLIENT_ID = _device_id()   # shown on the screen at boot; the board registers itself with the backend
print("CueTrack device id:", CLIENT_ID)

CMD_TOPIC = b"esp8266/cmd"
STATUS_TOPIC = b"esp8266/status"

# CueTrack per-device topics: link this board to a table with device id = CLIENT_ID
FIRMWARE = "v1.5.0-esp8266"
CT_STATUS = ("cuetrack/%s/status" % CLIENT_ID).encode()   # ONLINE/OFFLINE (retained), HB, ACK, PONG
CT_CMD = ("cuetrack/%s/cmd" % CLIENT_ID).encode()         # CW, PING:<nonce>, ...
HB_INTERVAL = 15        # seconds; backend marks the table offline after 45 s of silence
last_hb = 0
boot_time = time.time()
KEEPALIVE = 60          # broker drops us after 1.5x this with no traffic (20 s was too tight on shaky links)
reconnects = 0
wifi_drops = 0
last_err = ""


def reset_reason():
    names = {}
    for n in ("PWRON_RESET", "HARD_RESET", "WDT_RESET", "DEEPSLEEP_RESET", "SOFT_RESET"):
        if hasattr(machine, n):
            names[getattr(machine, n)] = n.replace("_RESET", "").lower()
    return names.get(machine.reset_cause(), str(machine.reset_cause()))


RESET_REASON = reset_reason()   # hard = RST button, pwron = power, wdt = hang/crash

# ---------------- REMOTE LOGGING (lean: ESP8266 has ~10 KB free) ----------------
# log() prints and queues LOG:{"lv","m","t"} for the dashboard; E/F are also kept on flash for the next boot.
import ujson
LOG_FILE = "errlog.txt"
_LV = "DIWEF"
LOG_REMOTE_MIN = "I"
_logq = []
_prev_file = False


def log(lv, msg, persist=None):
    msg = str(msg)[:200]
    print("[%s] %s" % (lv, msg))
    if _LV.find(lv) >= _LV.find(LOG_REMOTE_MIN):
        if len(_logq) >= 10:
            _logq.pop(0)
        _logq.append((lv, msg, time.time() - boot_time))
    if persist or (persist is None and lv in "EF"):
        try:
            import os
            try:
                big = os.stat(LOG_FILE)[6] > 2048
            except OSError:
                big = False
            with open(LOG_FILE, "w" if big else "a") as f:
                f.write("%s|%s\n" % (lv, msg.replace("\n", " / ")))
        except Exception:
            pass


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
            for ln in f.read().split("\n")[-8:]:
                p = ln.split("|", 1)
                if len(p) == 2:
                    _logq.append((p[0], "[previous boot] " + p[1], 0))
        _prev_file = True
    except OSError:
        pass


def flush_logs(n=5):
    global _prev_file
    while _logq and n:
        lv, m, t = _logq[0]
        client.publish(CT_STATUS, ("LOG:" + ujson.dumps({"lv": lv, "m": m, "t": t})).encode())
        _logq.pop(0)
        n -= 1
    if _prev_file and not _logq:
        try:
            import os
            os.remove(LOG_FILE)
        except OSError:
            pass
        _prev_file = False


# ---------------- SELF-REGISTRATION ----------------
# No registered.json -> REGISTER:{fw,ip,mac,rssi} after connecting; backend answers REGISTERED:<id> and the flag is
# saved so later boots skip it. RST button (hard reset) or REREGISTER from the dashboard clears it.
REG_FILE = "registered.json"


def is_registered():
    try:
        with open(REG_FILE) as f:
            return ujson.load(f).get("id") == CLIENT_ID
    except Exception:
        return False


def clear_registered():
    try:
        import os
        os.remove(REG_FILE)
    except OSError:
        pass


load_prev_logs()
log("I", "Boot %s id %s reset %s mem %d" % (FIRMWARE, CLIENT_ID, RESET_REASON, gc.mem_free()))
if RESET_REASON == "wdt":
    log("E", "Abnormal reset: watchdog/crash")
if RESET_REASON == "hard" and is_registered():
    clear_registered()
    log("I", "Hard reset: registering again")

LED = machine.Pin(2, machine.Pin.OUT)

# ---------------- END GAME BUTTON ----------------
# Push button on IO12 (D6) to GND; the internal pull-up is used, so no resistor needed.
# (IO16 is avoided: on many boards it is tied to RST for deep-sleep wake and resets the chip.)
BTN_PIN = 12
BTN_ACTIVE_LOW = True
BTN_DEBOUNCE_MS = 80
BTN = Pin(BTN_PIN, Pin.IN, Pin.PULL_UP)
btn_down_since = None
btn_latched = False
game_active = False     # set on CW, cleared on END: stops a floating pin ending games at random
locked = False          # set by LOCK from the dashboard; re-sent by the backend on reconnect

client = None

# ---------------- SERVO (ball release gate) ----------------
# Servo signal on IO14 (D5), 50 Hz. Power the servo from 5 V (not the 3.3 V pin) with a common GND.
SERVO_PIN = 14
REST_ANGLE = 90         # gate closed / idle position
OPEN_ANGLE = 180        # gate open: balls released
OPEN_HOLD_MS = 15000     # how long the gate stays open
MOVE_MS = 6000           # time allowed for the servo to reach a position

servo = None

# Calibration set by a Super Admin in the dashboard (CFG:{...}); persisted so it survives reboots
SERVO_CFG_FILE = "servo.json"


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
        pass  # no saved calibration yet: keep defaults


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
def connect_wifi():
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    try:
        network.sleep_type(network.SLEEP_NONE)   # ESP8266: no modem sleep (it makes the radio miss MQTT traffic)
    except Exception:
        pass
    if wlan.isconnected():
        return
    wlan.connect(SSID, PASSWORD)
    n = 0
    while not wlan.isconnected():
        display.boot("WiFi" + "." * (n % 4))
        n += 1
        if n % 20 == 0:
            log("W", "WiFi not connected after %ds (status %s)" % (n, wlan.status()))
            try:
                wlan.disconnect()
                wlan.connect(SSID, PASSWORD)
            except Exception:
                pass
        time.sleep(1)
    print("WiFi connected:", wlan.ifconfig())


# ---------------- LED ----------------
def set_led(state):
    if state == "ON":
        LED.value(0)
    else:
        LED.value(1)

# ---------------- MQTT CALLBACK ----------------
def on_msg(topic, msg):
    global game_active, locked, LOG_REMOTE_MIN
    try:
        raw = msg.decode().strip()
        command = raw.upper()
        print("CMD:", command)
        if command.startswith("PING"):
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
            display.state("RELEASE", OPEN_HOLD_MS + MOVE_MS)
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
        elif command.startswith("REGISTERED"):
            rid = raw.split(":", 1)[1].strip() if ":" in raw else CLIENT_ID
            if rid == CLIENT_ID and not is_registered():
                with open(REG_FILE, "w") as f:
                    ujson.dump({"id": CLIENT_ID}, f)
                log("I", "Registered with the backend as " + CLIENT_ID)
                display.message("REGISTERED", CLIENT_ID, "assign in dashboard", ms=8000)
        elif command == "REREGISTER":
            clear_registered()
            send_register()
        elif command.startswith("LOGLEVEL:"):
            lv = command.split(":", 1)[1].strip()[:1]
            if lv and lv in _LV:
                LOG_REMOTE_MIN = lv
                log("I", "Log level " + lv)
        elif command == "DUMPLOG":
            try:
                with open(LOG_FILE) as f:
                    for ln in f.read().split("\n")[-8:]:
                        if ln:
                            _logq.append(("I", "[flash] " + ln, 0))
            except OSError:
                log("I", "DUMPLOG: flash log is empty")
        elif command == "REBOOT":
            log("W", "Reboot requested from the dashboard", persist=True)
            time.sleep_ms(300)
            machine.reset()

    except Exception as e:
        log("E", "Command %s failed: %s" % (str(msg)[:30], exc_text(e)))


# ---------------- MQTT CONNECT ----------------
def send_heartbeat():
    global last_hb
    try:
        rssi = network.WLAN(network.STA_IF).status("rssi")
    except Exception:
        rssi = 0
    up = time.time() - boot_time
    client.publish(CT_STATUS, ('HB:{"rssi":%d,"fw":"%s","up":%d,"heap":%d,"rc":%d,"wd":%d,"rst":"%s"}'
                               % (rssi, FIRMWARE, up, gc.mem_free(), reconnects, wifi_drops, RESET_REASON)).encode())
    last_hb = time.time()
    display.set_online(True, rssi)


def send_register():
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
    client.publish(CT_STATUS, ("REGISTER:" + ujson.dumps({"fw": FIRMWARE, "ip": wlan.ifconfig()[0], "mac": mac, "rssi": rssi})).encode())
    log("I", "Registration sent as " + CLIENT_ID)


def connect_mqtt():
    global client, last_err
    if client is not None:
        try:
            client.sock.close()   # free the dead socket before opening a new one
        except Exception:
            pass
    gc.collect()
    c = MQTTClient(CLIENT_ID, MQTT_BROKER, user=MQTT_USER, password=MQTT_PASS, keepalive=KEEPALIVE)
    c.set_callback(on_msg)
    c.set_last_will(CT_STATUS, b"OFFLINE", retain=True, qos=1)
    c.connect()
    c.subscribe(CMD_TOPIC)
    c.subscribe(CT_CMD)

    print("MQTT connected & subscribed")
    client = c
    client.publish(CT_STATUS, b"ONLINE", retain=True, qos=1)
    client.publish(CT_STATUS, ('DIAG:{"rst":"%s","rc":%d,"wd":%d,"err":"%s"}'
                               % (RESET_REASON, reconnects, wifi_drops, last_err.replace('"', "'"))).encode())
    last_err = ""
    if not is_registered():
        send_register()       # repeated on every connect until the backend confirms
    send_heartbeat()
    flush_logs(10)


# ---------------- RECONNECT LOGIC ----------------
def reconnect(reason=""):
    global reconnects, wifi_drops, last_err
    reconnects += 1
    last_err = str(reason)[:40]
    log("W", "Reconnecting (%s)" % last_err)
    display.set_online(False)
    display.tick()
    if not network.WLAN(network.STA_IF).isconnected():
        wifi_drops += 1
        last_err = "wifi lost; " + last_err
        connect_wifi()
    time.sleep(2)
    try:
        connect_mqtt()
    except Exception as e:
        log("E", "MQTT reconnect failed: %r" % e)


# ---------------- NON-BLOCKING SERVO ----------------
# Moves are queued as (angle, hold_ms) and run by motor_update() from the main loop,
# so MQTT, heartbeats and PING keep working while the gate moves.
motor_queue = []        # items: (angle, hold_ms)
motor_job = None        # current (angle, hold_ms)
motor_last = 0          # ticks_ms when the current move started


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
    """
    Moves the servo to an angle between 0 and 180 degrees.
    Maps 0-180 deg to duty values 26-128 (0.5ms to 2.5ms pulse width).
    """
    angle = max(0, min(180, angle))
    duty = int(26 + (angle / 180) * (128 - 26))
    servo_on().duty(duty)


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
    if not game_active:
        print("END button: no game in play")
        display.message("NO GAME", "Nothing to end", "", ms=2000)
        return
    try:
        client.publish(CT_STATUS, b"END")
        print("END sent (table button)")
        game_active = False
        display.message("ENDED", "Thanks for", "playing!", ms=3000)
        display.state("IDLE")
    except Exception as e:
        print("END publish failed:", e)

# ---------------- SAFE BOOT ----------------
# 3 s window so mpremote / Thonny can interrupt before Wi-Fi and the main loop start.
# Hold the FLASH button (GPIO0) during this window to skip main.py and stay in the REPL.
print("CueTrack controller starting in 3 s (hold FLASH or press Ctrl-C to stop)...")
_flash = Pin(0, Pin.IN, Pin.PULL_UP)
for _ in range(30):
    if _flash.value() == 0:
        print("FLASH held: main.py skipped, REPL ready")
        import sys
        sys.exit()
    time.sleep_ms(100)

display.init()
display.boot("Gate...")

# park the gate closed at boot, then release the signal
set_angle(REST_ANGLE)
time.sleep_ms(MOVE_MS)
servo_off()

try:
  connect_wifi()
  display.boot("MQTT...")
  while client is None:
      try:
          connect_mqtt()
      except Exception as e:
          log("E", "MQTT connect failed at boot: %r" % e)
          time.sleep(3)
  if not is_registered():
      display.message("DEVICE ID", CLIENT_ID, "registering...", ms=10000)

  while True:
      if motor_busy():
          run_motor_for(40)    # drive the stepper in bursts; MQTT is polled between bursts
      try:
          client.check_msg()   # non-blocking

          now = time.time()
          # CueTrack heartbeat (presence)
          if now - last_hb >= HB_INTERVAL:
              send_heartbeat()
          if _logq and not motor_busy():
              flush_logs()

      except OSError as e:
          log("W", "Network error: %r" % e)
          reconnect("oserror %s" % e)

      except Exception as e:
          log("E", "Loop error: " + exc_text(e))
          reconnect("error %s" % e)

      poll_button()            # End-game button on IO12 (D6)
      display.tick()           # redraws only on change / once a second (I2C write ~100 ms; servo PWM keeps running)
      if not motor_busy():
          time.sleep_ms(5)     # idle: don't spin the CPU

except KeyboardInterrupt:
    print("Stopped (Ctrl-C)")
except Exception as e:
    log("F", "FATAL crash, rebooting: " + exc_text(e))
    time.sleep(5)
    machine.reset()
