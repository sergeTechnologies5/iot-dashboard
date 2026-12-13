import network
import time
from umqtt.simple import MQTTClient
import machine
import math
from machine import Pin, PWM

temp_base = 25          # average temperature
temp_step = 0           # used to simulate wave
last_publish = 0 

SSID = "admin"
PASSWORD = "test@home123"

MQTT_BROKER = "10.76.222.205" # 10.198.202.205  #192.168.100.3
CLIENT_ID = "esp8266-1"

CMD_TOPIC = b"esp8266/cmd"
STATUS_TOPIC = b"esp8266/status"
TEMP_TOPIC = b"esp8266/temp"

# CueTrack per-device topics: link this board to a table with device id = CLIENT_ID
FIRMWARE = "v1.3.0"
CT_STATUS = ("cuetrack/%s/status" % CLIENT_ID).encode()   # ONLINE/OFFLINE (retained), HB, ACK, PONG
CT_CMD = ("cuetrack/%s/cmd" % CLIENT_ID).encode()         # CW, PING:<nonce>, ...
HB_INTERVAL = 15        # seconds; backend marks the table offline after 45 s of silence
last_hb = 0
boot_time = time.time()

LED = machine.Pin(2, machine.Pin.OUT)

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
    wlan.connect(SSID, PASSWORD)
    while not wlan.isconnected():
        time.sleep(1)
    print("WiFi connected:", wlan.ifconfig())


# ---------------- LED ----------------
def set_led(state):
    if state == "ON":
        LED.value(0)
    else:
        LED.value(1)

def read_sensor():
    global temp_step

    # simulate daily variation using sine wave
    temp_wave = math.sin(temp_step / 10) * 3   # ±3°C swing

    # small random noise from ADC
    noise = (machine.ADC(0).read() % 5) / 10   # 0–0.4°C

    temp = temp_base + temp_wave + noise

    temp_step += 1

    return round(temp, 2)
# ---------------- MQTT CALLBACK ----------------
def on_msg(topic, msg):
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
        elif command == "CW":
            release_balls()                   # open the gate, hold, close (non-blocking)
            # CueTrack: acknowledge the release right away (backend fails + refunds after 15 s without ACK)
            client.publish(CT_STATUS, b"ACK")
            print("ACK sent")
        elif command.startswith("CFG:"):
            apply_servo_cfg(raw.split(":", 1)[1])   # calibration from the dashboard
        elif command == "OPEN":
            release_balls()                   # calibration test: full cycle, no ACK / no credit
        elif command == "TEST":
            # sweep 0 -> 90 -> 180 -> 90, to check wiring
            servo_move(0, 1000); servo_move(90, 1000); servo_move(180, 1000); servo_move(REST_ANGLE, 500)
        elif command == "CCW":
            servo_move(0, OPEN_HOLD_MS); servo_move(REST_ANGLE, MOVE_MS)
        elif command.startswith("ANGLE:"):
            servo_move(int(command.split(":", 1)[1]), 800)   # manual positioning, e.g. ANGLE:45
        elif command == "STOP":
            motor_stop()

    except Exception as e:
        print("Callback error:", e)


# ---------------- MQTT CONNECT ----------------
def send_heartbeat():
    global last_hb
    try:
        rssi = network.WLAN(network.STA_IF).status("rssi")
    except Exception:
        rssi = 0
    up = time.time() - boot_time
    client.publish(CT_STATUS, ('HB:{"rssi":%d,"fw":"%s","up":%d}' % (rssi, FIRMWARE, up)).encode())
    last_hb = time.time()


def connect_mqtt():
    global client
    # short keepalive so the broker publishes the Last Will quickly (~30 s) when we vanish
    c = MQTTClient(CLIENT_ID, MQTT_BROKER, keepalive=20)
    c.set_callback(on_msg)
    c.set_last_will(CT_STATUS, b"OFFLINE", retain=True, qos=1)
    c.connect()
    c.subscribe(CMD_TOPIC)
    c.subscribe(CT_CMD)

    print("MQTT connected & subscribed")
    client = c
    client.publish(CT_STATUS, b"ONLINE", retain=True, qos=1)
    send_heartbeat()


# ---------------- RECONNECT LOGIC ----------------
def reconnect():
    print("Reconnecting MQTT...")
    time.sleep(2)
    try:
        connect_mqtt()
    except Exception as e:
        print("Reconnect failed:", e)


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

# park the gate closed at boot, then release the signal
set_angle(REST_ANGLE)
time.sleep_ms(MOVE_MS)
servo_off()

connect_wifi()
connect_mqtt()

while True:
    if motor_busy():
        run_motor_for(40)    # drive the stepper in bursts; MQTT is polled between bursts
    try:
        client.check_msg()   # non-blocking

        now = time.time()
        # publish temperature every 5 seconds (skipped while the motor turns: publishing stalls stepping)
        if not motor_busy() and now - last_publish > 5:
            temp = read_sensor()
            client.publish(TEMP_TOPIC, str(temp))
            print("Temp Sent:", temp)
            last_publish = now

        # CueTrack heartbeat (presence)
        if now - last_hb >= HB_INTERVAL:
            send_heartbeat()

    except OSError as e:
        print("Loop error:", e)
        reconnect()

    except Exception as e:
        print("Unexpected error:", e)
        reconnect()

    if not motor_busy():
        time.sleep_ms(5)     # idle: don't spin the CPU