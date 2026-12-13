# CueTrack touch screen prototype – ESP32-2432S028 (CYD)

Standalone touch UI for the 2.8" 320×240 ILI9341 + XPT2046 board. Does **not** change the
ESP8266 controller (`../cuetrack.py`). [`display.py`](display.py) keeps the OLED module API
(`init, boot, state, set_online, lock, unlock, message, set_info, save_qr, tick`) plus
`on(event, fn)` for touch actions (`end_game`, `test_gate`, `lock`, `unlock`, `lang`).

| File | Purpose |
|---|---|
| `display.py` | screens, widgets, touch handling |
| `touch.py` | XPT2046 reader (CLK 25, MOSI 32, MISO 39, CS 33, IRQ 36) + 3-tap calibration → `touch.json` |
| `lang.py` | English / Kinyarwanda / French strings (have RW/FR reviewed by a native speaker) |
| `demo.py` | interactive demo, no backend needed |
| `deploy_esp32.sh` | compile + upload + run demo |

## Screens & touch
| Screen | Touch |
|---|---|
| Idle | QR + price; **How to pay**, **Help**, language **EN/RW/FR** |
| How to pay / Help | 3 steps / front desk **+254702261679**; **Back** (auto-back 20 s) |
| Releasing | countdown + bar |
| In play | timer; **HOLD TO END GAME** 2 s (bar fills) → **Yes, end / Keep playing** |
| Offline / Locked | read-only |
| Staff | long-press the 8-ball logo 3 s (anywhere on Locked/Offline) → PIN pad |
| Staff menu | Test gate, Lock/Unlock, Brightness, Device info, Touch calibration, Change PIN |

- Staff PIN lives in `staff.json` on the board. Default `1234` must be changed on first use;
  3 wrong PINs → 60 s lockout.
- Language and brightness persist in `settings.json`.
- Backlight dims after 2 min untouched on Idle; first touch only wakes it.
- RGB LED: green idle, amber release, blue play, red offline/locked.

## Run
```bash
cd device
QR_URL=https://PAY.CUETRACK.BRACETECHONOLOGIES.COM ./display/deploy_esp32.sh connect /dev/ttyUSB0
```
First run asks you to tap 3 crosses (calibration). In the demo, staff menu **Test gate**
simulates a paid game. Needs `ili9341.py` on the board (put a copy here to have it uploaded).
