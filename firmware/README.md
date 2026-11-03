# Device firmware

`t-sim7672g-s3/BatteryTest/` reports battery health from a LilyGO **T-SIM7672G-S3**
(ESP32-S3 + SIMCom SIM7672G LTE Cat-1) to QTrace every five minutes. It drives the
modem's own HTTP(S) stack with AT commands; no TinyGSM client is needed.

## Build

1. Clone [LilyGo-Modem-Series](https://github.com/Xinyuan-LilyGO/LilyGo-Modem-Series)
   and open it in VS Code with PlatformIO.
2. Create `examples/BatteryTest/`, copy `BatteryTest.ino` into it and copy
   `examples/ATdebug/utilities.h` next to it (board pins come from there).
3. In `platformio.ini` select `default_envs = T-SIM7670G` (the SIM7672G uses the same
   target; do not use the *Standard* or *PCIE* environments) and
   `src_dir = examples/BatteryTest`.
4. Register the device in QTrace → **Monitoring**, then set `DEVICE_ID`, `TOKEN`,
   `SERVER_URL` and the operator `APN` at the top of the sketch.
5. Build, upload over the ESP32's USB-C port and open the serial monitor (115200).
   `Resultado HTTP: 200` confirms the first reading.

## Field notes (verified 2026-10-26)

| Check | Command | Expected |
|---|---|---|
| Modem alive | `AT` | `OK` |
| SIM unlocked | `AT+CPIN?` | `+CPIN: READY` (remove a SIM PIN with `AT+CLCK="SC",0,"<pin>"`) |
| Signal | `AT+CSQ` | 10–31 (99 = none) |
| Registered | `AT+CEREG?` | `0,1` or `0,5` |
| Data | `AT+CGPADDR=1` | an IP address |

Registration may stay at `+CEREG: 0,2` until the operator APN is set
(`AT+CGDCONT=1,"IP","<apn>"`, then `AT+CFUN=0` / `AT+CFUN=1`). Digi Spain uses
`internet.digimobil.es`.

## Battery test procedure

Charge fully over USB, connect the cell to the JST connector, **unplug USB** (it would
otherwise charge the cell) and press RST. When the device page in QTrace changes to
*No recent data*, the session duration is the endurance result.

## GNSS (route recording)

With `GPS_ENABLED = true` the sketch powers the modem's GNSS receiver and adds
`lat`, `lon`, `alt_m`, `speed_kmh` and `gnss_sats` to each reading once there is a
2D/3D fix, sending every `GPS_INTERVAL_MS` (45 s). Connect the ceramic patch antenna to
the IPEX connector marked **GPS** (not the LTE one), metal face up, under open sky. A
first fix usually takes 1–5 minutes. GNSS adds roughly 25–30 mA. Set
`GPS_ENABLED = false` to return to the 5-minute battery test.

## Power handling

- **USB detection.** With USB connected the board disconnects the battery divider, so
  GPIO4 reads about 0 V. The firmware then sends `"ext_power": true` and `bat_mv: 0`,
  and QTrace shows *External power* and excludes those readings from the battery
  estimate.
- **Low-battery cut-off.** Two readings below `LOW_BATTERY_MV` (3.3 V) send a final
  reading with `"low_battery": true`, switch the modem off (`AT+CPOF`) and put the
  ESP32 into deep sleep. Every `LOW_SLEEP_MIN` (30 min) it wakes for a moment to read
  the battery and only resumes when USB is connected or the cell is above
  `RESUME_MV` (3.7 V). A restart below 3.3 V (for example after a brown-out) goes
  straight back to sleep instead of starting the LTE radio again.
- QTrace shows *Low-battery shutdown* once the last reading carried the flag and no
  newer reading has arrived.

## Protocol

`POST /api/telemetry/ingest` with `Authorization: Bearer <token>` and a JSON body of at
most 4 KB:

```json
{"device":"tsim7672-01","boot_id":"9f2c41aa","seq":12,"uptime_s":3305,
 "bat_mv":3987,"modem_mv":3990,"csq":24}
```

`boot_id` is random per start, `seq` restarts at 1. Optional fields: `ext_power` (true on
USB), `low_battery` (true on the final reading before the cut-off) and, for later
phases, `surface_c`, `air_c`, `rh_pct`. If the modem firmware cannot send custom
headers, set `TOKEN_IN_BODY = true` to send `"token"` in the JSON instead. If HTTPS
returns SIMCom 7xx codes in `+HTTPACTION`, configure an SSL context (`AT+CSSLCFG`,
`AT+HTTPPARA="SSLCFG",<ctx>`).
