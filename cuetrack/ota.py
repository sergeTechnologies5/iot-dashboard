# CueTrack OTA (protocol v1, see OTA_PROTOCOL.md). Memory lean: files are streamed in 1 KB blocks.
# API: start(text, client, cid, log, busy) / handle_chunk(msg) / tick() / cancel() / on_connect(client) / active()
import os
import time
import ujson
import ubinascii
try:
    import uhashlib as hashlib
except ImportError:
    import hashlib

RETRY_MS = 5000
MAX_RETRY = 5
STATE_FILE = "ota.json"

_s = None          # active job state (dict) or None
_c = None          # MQTT client
_log = None
_status = b""
_topic = b""


def _now():
    try:
        return time.ticks_ms()
    except AttributeError:
        return int(time.time() * 1000)


def _since(t):
    try:
        return time.ticks_diff(time.ticks_ms(), t)
    except AttributeError:
        return _now() - t


def _exists(n):
    try:
        os.stat(n)
        return True
    except OSError:
        return False


def _rm(n):
    try:
        os.remove(n)
    except OSError:
        pass


def sha_file(n):
    try:
        f = open(n, "rb")
    except OSError:
        return None
    h = hashlib.sha256()
    buf = bytearray(1024)
    mv = memoryview(buf)
    try:
        while True:
            k = f.readinto(buf)
            if not k:
                break
            h.update(mv[:k])
    finally:
        f.close()
    return ubinascii.hexlify(h.digest()).decode()


def _pub(prefix, d):
    _c.publish(_status, (prefix + ujson.dumps(d)).encode())


def _fail(job, err):
    try:
        _pub("OTA:FAIL:", {"job": job, "err": err})
    except Exception:
        pass
    if _log:
        _log("E", "OTA job %s failed: %s" % (job, err))


def active():
    return _s is not None


def _free():
    try:
        st = os.statvfs("/")
        return st[0] * st[3]
    except Exception:
        return 1 << 30


def start(text, client, cid, log=None, busy=False, fw=None):
    """text = JSON after 'OTA:'. Returns True if a download started."""
    global _s, _c, _log, _status, _topic
    _c, _log = client, log
    _status = ("cuetrack/%s/status" % cid).encode()
    _topic = ("cuetrack/%s/ota" % cid).encode()
    job = None
    try:
        a = ujson.loads(text)
        job = a.get("job")
        if _s is not None:
            _fail(job, "busy")
            return False
        if busy:
            _fail(job, "busy")
            return False
        try:
            import board
            used = board.FILES      # other board's display files are treated as not needed
        except Exception:
            used = None
        need, total, files = [], 0, {}
        for f in a["files"]:
            n = f["n"]
            if "/" in n or n.startswith("."):
                _fail(job, "bad name " + n)
                return False
            if used is not None and n not in used:
                continue
            if sha_file(n) != f["sha"].lower():
                need.append(n)
                total += int(f["size"])
                files[n] = (int(f["size"]), f["sha"].lower())
        if need and _free() < total + 4096:
            _fail(job, "no space")
            return False
        _pub("OTA:ACCEPT:", {"job": job, "need": need, "bytes": total})
        if not need:
            _pub("OTA:OK:", {"job": job, "v": a.get("v")})
            if log:
                log("I", "OTA %s: already up to date" % a.get("v"))
            return False
        for n in need:
            _rm(n + ".new")
        _s = {"job": job, "v": a.get("v"), "chunk": int(a.get("chunk", 1024)), "need": need, "files": files,
              "fi": 0, "i": 0, "got": 0, "total": total, "pct": 0, "t": _now(), "retry": 0, "pv": fw}
        client.subscribe(_topic)
        if log:
            log("I", "OTA %s: downloading %s (%d bytes)" % (a.get("v"), ",".join(need), total))
        _request()
        return True
    except Exception as e:
        _s = None
        _fail(job, "error %r" % e)
        return False


def _request():
    _s["t"] = _now()
    _pub("OTAREQ:", {"job": _s["job"], "n": _s["need"][_s["fi"]], "i": _s["i"]})


def on_connect(client):
    """After an MQTT reconnect: new client, resubscribe and re-request the current chunk."""
    global _c
    _c = client
    if _s is not None:
        client.subscribe(_topic)
        _request()


def handle_chunk(msg):
    if _s is None or len(msg) < 4:
        return
    idx = (msg[0] << 24) | (msg[1] << 16) | (msg[2] << 8) | msg[3]
    if idx != _s["i"]:
        return                          # stale / duplicate chunk
    n = _s["need"][_s["fi"]]
    size = _s["files"][n][0]
    data = memoryview(msg)[4:]
    with open(n + ".new", "ab") as f:
        f.write(data)
    _s["got"] += len(data)
    _s["retry"] = 0
    pct = _s["got"] * 100 // max(1, _s["total"])
    if pct >= _s["pct"] + 10 and pct < 100:
        _s["pct"] = pct
        _pub("OTA:PROG:", {"job": _s["job"], "pct": pct})
    written = (_s["i"] + 1) * _s["chunk"]
    if written < size and len(data) == _s["chunk"]:
        _s["i"] += 1
        _request()
        return
    # file done: verify
    if sha_file(n + ".new") != _s["files"][n][1]:
        job = _s["job"]
        cancel(None)
        _fail(job, "sha " + n)
        return
    _s["fi"] += 1
    _s["i"] = 0
    if _s["fi"] < len(_s["need"]):
        _request()
    else:
        _finish()


def _finish():
    global _s
    s = _s
    for n in s["need"]:
        if _exists(n):
            _rm(n + ".bak")
            os.rename(n, n + ".bak")
        os.rename(n + ".new", n)
    with open(STATE_FILE, "w") as f:
        ujson.dump({"v": s["v"], "pv": s["pv"], "job": s["job"], "trial": True, "boots": 0, "files": s["need"]}, f)
    _s = None
    try:
        _c.unsubscribe(_topic)
    except Exception:
        pass
    _pub("OTA:OK:", {"job": s["job"], "v": s["v"]})
    if _log:
        _log("I", "OTA %s installed, rebooting" % s["v"])
    _reboot()


def _reboot():
    try:
        import cuetrack
        cuetrack.flush_logs(30)
    except Exception:
        pass
    time.sleep(1)
    import machine
    machine.reset()


def tick():
    """Main loop: re-request after 5 s silence, fail after 5 retries."""
    if _s is None or _since(_s["t"]) < RETRY_MS:
        return
    _s["retry"] += 1
    if _s["retry"] > MAX_RETRY:
        job = _s["job"]
        cancel(None)
        _fail(job, "timeout")
        return
    _request()


def cancel(err="cancelled"):
    """Drop the job and the partial files; err=None = silent (caller reports)."""
    global _s
    if _s is None:
        return
    job = _s["job"]
    for n in _s["need"]:
        _rm(n + ".new")
    _s = None
    try:
        _c.unsubscribe(_topic)
    except Exception:
        pass
    if err:
        _fail(job, err)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return ujson.load(f)
    except Exception:
        return {}


def save_state(d):
    with open(STATE_FILE, "w") as f:
        ujson.dump(d, f)


# OTA test build 1.0.0.1: no logic change. Comments are stripped by mpy-cross, so this unused
# constant is what makes the .mpy (and its sha256) differ, letting the board download the file.
_OTA_TEST_BUILD = "1.0.0.1"
