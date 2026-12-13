# CueTrack OTA protocol (v1) — shared contract for device, backend, dashboard

Scope: only device/cuetrack (ESP32 + ST7789). Files are a bundle (e.g. cuetrack.mpy, display.mpy, st7789.mpy, ota.mpy).
Board downloads ONLY files whose sha256 differs from its local copy.

## Topics
- backend -> board commands: `cuetrack/<id>/cmd` (text)
- board -> backend status:  `cuetrack/<id>/status` (text)
- backend -> board chunks:  `cuetrack/<id>/ota` (binary payload; board subscribes only while updating)

## Flow
1. Backend -> cmd: `OTA:{"v":"2.5.1","job":42,"chunk":1024,"files":[{"n":"cuetrack.mpy","size":23000,"sha":"<hex64>"},...]}`
2. Board checks: not game_active, not locked, enough free flash. Else status `OTA:FAIL:{"job":42,"err":"busy"}`.
   Board hashes local files; files with equal sha are skipped.
   Status: `OTA:ACCEPT:{"job":42,"need":["cuetrack.mpy"],"bytes":23000}` (need may be empty -> board sends OTA:OK immediately, no reboot unless need non-empty; backend marks DONE).
3. Board requests chunks one at a time, status: `OTAREQ:{"job":42,"n":"cuetrack.mpy","i":0}` (i = chunk index, offset = i*chunk)
4. Backend -> ota topic: binary = 4-byte big-endian chunk index + raw bytes (<= chunk). Last chunk may be shorter.
   Board ignores chunks with wrong index; re-requests after 5 s silence (max 5 retries per chunk, then FAIL "timeout").
5. Progress every ~10%: `OTA:PROG:{"job":42,"pct":37}`
6. When all needed files written as `<n>.new` and sha matches: rename `<n>` -> `<n>.bak` (if exists), `<n>.new` -> `<n>`,
   write `ota.json` = {"v":"2.5.1","job":42,"trial":true,"boots":0,"files":[names swapped]}, status `OTA:OK:{"job":42,"v":"2.5.1"}`, reboot.
   sha mismatch -> delete .new, `OTA:FAIL:{"job":42,"err":"sha cuetrack.mpy"}`.
7. Rollback guard (main.py): if ota.json trial and boots>=2 -> restore .bak files, ota.json trial=false + rolled=true,
   on next connect board sends `OTA:FAIL:{"job":42,"err":"rolled back"}`. Otherwise boots+=1 then import firmware.
   Firmware clears trial after first successful MQTT connect (keeps v in ota.json).
8. FIRMWARE string reported in HB `fw`: from ota.json "v" if present else built-in constant. Backend marks job DONE
   when HB fw == job version after OTA:OK.
9. Cancel: backend -> cmd `OTA:CANCEL` -> board deletes .new files, unsubscribes, status `OTA:FAIL:{"job":..,"err":"cancelled"}`.

## Backend REST (base /api/v1/cuetrack, Super Admin only)
- POST /firmware (multipart: version, notes, files[]) -> release
- GET /firmware -> [{version, notes, createdAt, files:[{name,size,sha256}]}]
- DELETE /firmware/{version}
- POST /billiards/{id}/ota {version} -> job
- POST /ota/rollout {version, billiardIds?: number[]}  (omit/empty = all tables with a deviceId) -> [job]
- POST /ota/jobs/{jobId}/cancel
- GET /ota/jobs?active=true -> [{id, billiardId, billiardName, deviceId, version, fromVersion, state, pct, error, createdAt, updatedAt}]
States: PENDING, DOWNLOADING, INSTALLING, DONE, FAILED, CANCELLED. Watchdog: no OTAREQ/PROG for 90 s while DOWNLOADING -> FAILED "timeout"; INSTALLING without fw match within 120 s -> FAILED.
