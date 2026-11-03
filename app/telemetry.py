"""Registered field devices and authenticated telemetry (phase 1: device health).

Devices authenticate with a per-device bearer token, never with a user session.
Readings are immutable. Only device lifecycle and session starts enter the audit
chain; individual readings do not.
"""

import hashlib
import hmac
import json
import math
import os
import secrets
import statistics
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import Response as PlainResponse
from pydantic import Field, field_validator, model_validator

from .audit import log, now_iso
from .controls import StrictModel
from .dependencies import get_con
from .quality import rows
from .security import get_user, require_role

router = APIRouter(prefix="/api", tags=["Monitoring"])

INGEST_PATH = "/api/telemetry/ingest"
INGEST_MAX_BODY = 4 * 1024
DEVICE_ID = r"^[a-z0-9][a-z0-9._-]{2,39}$"
# Estimated open-circuit LiPo curve (volts → %). Indicative only; not a fuel gauge.
LIPO_CURVE = [
    (4.20, 100), (4.15, 95), (4.11, 90), (4.08, 85), (4.02, 80), (3.98, 75),
    (3.95, 70), (3.91, 65), (3.87, 60), (3.85, 55), (3.84, 50), (3.82, 45),
    (3.80, 40), (3.79, 35), (3.77, 30), (3.75, 25), (3.73, 20), (3.71, 15),
    (3.69, 10), (3.61, 5), (3.27, 0),
]  # fmt: skip
VALID_MV = (2500, 4500)


def min_interval_s():
    return int(os.getenv("QMS_TELEMETRY_MIN_INTERVAL_S", "30"))


def token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def battery_pct(volts, curve=None):
    """Interpolate charge from a voltage curve [(volts, %), …] ordered high → low."""
    if volts is None:
        return None
    curve = curve or LIPO_CURVE
    if volts >= curve[0][0]:
        return 100.0
    for (v1, p1), (v2, p2) in zip(curve, curve[1:]):
        if volts >= v2:
            if v1 == v2:
                return float(p2)
            return round(p2 + (p1 - p2) * (volts - v2) / (v1 - v2), 1)
    return 0.0


def _field(device, key, default=None):
    """Read a column from a sqlite3.Row or a plain dict, tolerating older shapes."""
    if device is None:
        return default
    return device[key] if key in device.keys() else default


def device_curve(device):
    raw = _field(device, "battery_curve")
    return [tuple(point) for point in json.loads(raw)] if raw else None


def dew_point_c(air_c, rh_pct):
    """Magnus formula (a=17.62, b=243.12 °C); valid for normal site conditions."""
    if air_c is None or rh_pct is None or rh_pct <= 0:
        return None
    gamma = math.log(rh_pct / 100) + 17.62 * air_c / (243.12 + air_c)
    return round(243.12 * gamma / (17.62 - gamma), 2)


def is_external(row, device=None):
    """True when the reading was taken on external (USB) power.

    New firmware reports ``ext_power``. For older readings it is inferred: a device
    known to have a battery ADC that reports no battery voltage is on USB, because
    the T-SIM boards disconnect the battery divider while USB is connected.
    """
    if row.get("ext_power") is not None:
        return bool(row["ext_power"])
    return bool(
        _field(device, "battery_adc")
        and row.get("bat_mv") is None
        and row.get("modem_mv") is not None
    )


def reading_volts(row, device=None):
    """Battery voltage of a reading, or None when it cannot represent the battery."""
    if is_external(row, device):
        return None
    for key in ("bat_mv", "modem_mv"):
        value = row.get(key)
        if value is not None and VALID_MV[0] <= value <= VALID_MV[1]:
            return value / 1000
    return None


def parse_ts(value):
    return datetime.fromisoformat(value)


# ---------------------------------------------------------------- ingest
class Reading(StrictModel):
    device: str | None = Field(default=None, pattern=DEVICE_ID)
    token: str | None = Field(default=None, min_length=20, max_length=200)
    boot_id: str | None = Field(default=None, pattern=r"^[0-9A-Za-z_-]{4,32}$")
    seq: int = Field(ge=1, le=10**9)
    uptime_s: int = Field(ge=0, le=10**9)
    bat_mv: int | None = Field(default=None, ge=0, le=6000)
    modem_mv: int | None = Field(default=None, ge=0, le=6000)
    csq: int | None = Field(default=None, ge=0, le=99)
    surface_c: float | None = Field(default=None, ge=-40, le=125)
    air_c: float | None = Field(default=None, ge=-40, le=85)
    rh_pct: float | None = Field(default=None, ge=0, le=100)
    ext_power: bool | None = None
    low_battery: bool = False
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    alt_m: float | None = Field(default=None, ge=-500, le=9000)
    speed_kmh: float | None = Field(default=None, ge=0, le=500)
    gnss_sats: int | None = Field(default=None, ge=0, le=99)

    @model_validator(mode="after")
    def position_pair(self):
        if (self.lat is None) != (self.lon is None):
            raise ValueError("lat and lon must be sent together")
        if self.lat == 0 and self.lon == 0:
            raise ValueError("0,0 is not a valid position fix")
        return self

    @field_validator("csq")
    @classmethod
    def valid_csq(cls, value):
        if value is not None and not (value <= 31 or value == 99):
            raise ValueError("CSQ must be 0–31 or 99 (unknown)")
        return value

    @field_validator("bat_mv", "modem_mv")
    @classmethod
    def plausible_mv(cls, value):
        # 0 means "not measured" in the firmware; anything else must be physical.
        if value == 0:
            return None
        if value is not None and not 2000 <= value <= 5000:
            raise ValueError("Battery voltage outside 2000–5000 mV")
        return value


def authenticate_device(con, request, body):
    header = request.headers.get("authorization", "")
    supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if body.token:
        # Fallback for modem firmware without custom headers; both must agree if sent.
        if supplied and not hmac.compare_digest(supplied, body.token):
            raise HTTPException(401, "Conflicting device credentials")
        supplied = body.token
    if not supplied:
        raise HTTPException(401, "Device token required")
    device = con.execute(
        "SELECT * FROM devices WHERE token_sha256=?", (token_digest(supplied),)
    ).fetchone()
    if not device or not hmac.compare_digest(
        device["token_sha256"], token_digest(supplied)
    ):
        raise HTTPException(401, "Unknown device token")
    if device["status"] != "active":
        raise HTTPException(403, "Device is retired")
    if body.device and body.device != device["id"]:
        raise HTTPException(401, "Token does not belong to this device")
    return device


@router.post(INGEST_PATH.removeprefix("/api"))
def ingest(body: Reading, request: Request, con=Depends(get_con, scope="function")):
    device = authenticate_device(con, request, body)
    boot = device["boot_count"]
    if body.boot_id is not None and device["last_boot_id"] is not None:
        # Firmware that sends a random per-start identifier: unambiguous sessions.
        new_session = body.boot_id != device["last_boot_id"]
    else:
        # Fallback: a restart resets both uptime and sequence. A repeated send keeps
        # its uptime; a device whose uptime counter wraps keeps increasing seq.
        new_session = not boot or (
            body.uptime_s < device["last_uptime_s"] and body.seq <= device["last_seq"]
        )
    if (
        not new_session
        and con.execute(
            "SELECT 1 FROM telemetry WHERE device_id=? AND boot=? AND seq=?",
            (device["id"], boot, body.seq),
        ).fetchone()
    ):
        return {"ok": True, "duplicate": True, "boot": boot}
    received = now_iso()
    if not new_session:
        if body.seq < device["last_seq"]:
            raise HTTPException(409, "Out-of-order reading for the current session")
        elapsed = (
            parse_ts(received) - parse_ts(device["last_seen_at"])
        ).total_seconds()
        if elapsed < min_interval_s():
            raise HTTPException(429, "Reading interval too short")
    if new_session:
        boot += 1
    values = body.model_dump(exclude={"device", "token", "boot_id"})
    values["dew_point_c"] = dew_point_c(body.air_c, body.rh_pct)
    if body.bat_mv is not None and not _field(device, "battery_adc"):
        con.execute("UPDATE devices SET battery_adc=1 WHERE id=?", (device["id"],))
        device = {**dict(device), "battery_adc": 1}
    values["ext_power"] = int(is_external(values, device))
    values["low_battery"] = int(body.low_battery)
    con.execute(
        "INSERT INTO telemetry(device_id,boot,received_at,seq,uptime_s,bat_mv,modem_mv,csq,surface_c,air_c,rh_pct,dew_point_c,ext_power,low_battery,lat,lon,alt_m,speed_kmh,gnss_sats) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            device["id"],
            boot,
            received,
            *(
                values[k]
                for k in (
                    "seq",
                    "uptime_s",
                    "bat_mv",
                    "modem_mv",
                    "csq",
                    "surface_c",
                    "air_c",
                    "rh_pct",
                    "dew_point_c",
                    "ext_power",
                    "low_battery",
                    "lat",
                    "lon",
                    "alt_m",
                    "speed_kmh",
                    "gnss_sats",
                )
            ),
        ),
    )
    con.execute(
        "UPDATE devices SET last_seen_at=?, last_seq=?, last_uptime_s=?, boot_count=?, last_boot_id=? WHERE id=?",
        (received, body.seq, body.uptime_s, boot, body.boot_id, device["id"]),
    )
    actor = {
        "name": f"device:{device['id']}",
        "username": f"device:{device['id']}",
        "key": "device",
    }
    if body.low_battery:
        log(
            con,
            actor,
            "device",
            None,
            "low_battery",
            f"{device['id']} reported low battery and is shutting down",
            {
                "device": device["id"],
                "boot": boot,
                "seq": body.seq,
                "bat_mv": body.bat_mv,
            },
        )
    if new_session:
        log(
            con,
            actor,
            "device",
            None,
            "session_started",
            f"{device['id']} started reporting session {boot}",
            {"device": device["id"], "boot": boot, "seq": body.seq},
        )
    return {"ok": True, "duplicate": False, "boot": boot}


# ---------------------------------------------------------------- registry
class NewDevice(StrictModel):
    id: str = Field(pattern=DEVICE_ID)
    name: str = Field(min_length=3, max_length=120)
    element_id: int | None = None
    report_interval_s: int = Field(default=300, ge=60, le=86400)
    hardware: str = Field(default="", max_length=200)


def device_or_404(con, did):
    device = con.execute("SELECT * FROM devices WHERE id=?", (did,)).fetchone()
    if not device:
        raise HTTPException(404, "Device not found")
    return device


def issue_token():
    token = secrets.token_urlsafe(32)
    return token, token_digest(token)


@router.post("/devices")
def create_device(
    body: NewDevice, con=Depends(get_con, scope="function"), user=Depends(get_user)
):
    require_role(user, "quality", "engineer")
    if (
        body.element_id is not None
        and not con.execute(
            "SELECT 1 FROM elements WHERE id=?", (body.element_id,)
        ).fetchone()
    ):
        raise HTTPException(404, "Element not found")
    if con.execute("SELECT 1 FROM devices WHERE id=?", (body.id,)).fetchone():
        raise HTTPException(409, "A device with this identifier already exists")
    token, digest = issue_token()
    con.execute(
        "INSERT INTO devices(id,name,element_id,hardware,report_interval_s,token_sha256,status,created_by,created_at) VALUES (?,?,?,?,?,?,'active',?,?)",
        (
            body.id,
            body.name,
            body.element_id,
            body.hardware,
            body.report_interval_s,
            digest,
            user.get("username", user["key"]),
            now_iso(),
        ),
    )
    log(
        con,
        user,
        "device",
        None,
        "registered",
        f"Device {body.id} registered",
        body.model_dump(),
    )
    return {"id": body.id, "token": token}


@router.post("/devices/{did}/rotate-token")
def rotate_token(
    did: str, con=Depends(get_con, scope="function"), user=Depends(get_user)
):
    require_role(user, "quality", "engineer")
    device = device_or_404(con, did)
    if device["status"] != "active":
        raise HTTPException(409, "Retired devices cannot receive a new token")
    token, digest = issue_token()
    con.execute("UPDATE devices SET token_sha256=? WHERE id=?", (digest, did))
    log(
        con,
        user,
        "device",
        None,
        "token_rotated",
        f"Device {did} token rotated",
        {"device": did},
    )
    return {"id": did, "token": token}


@router.post("/devices/{did}/retire")
def retire_device(
    did: str, con=Depends(get_con, scope="function"), user=Depends(get_user)
):
    require_role(user, "quality", "engineer")
    device = device_or_404(con, did)
    if device["status"] == "retired":
        raise HTTPException(409, "Device is already retired")
    con.execute(
        "UPDATE devices SET status='retired', retired_at=? WHERE id=?",
        (now_iso(), did),
    )
    log(con, user, "device", None, "retired", f"Device {did} retired", {"device": did})
    return {"id": did, "status": "retired"}


# ---------------------------------------------------------------- read models
def battery_runs(device, readings):
    """Split one session into stretches on battery, separated by external power."""
    runs, current = [], []
    for r in readings:
        if reading_volts(r, device) is None:
            if current:
                runs.append(
                    (current, "external_power" if is_external(r, device) else None)
                )
                current = []
            continue
        current.append(r)
    if current:
        runs.append((current, None))
    result = []
    for run, ended_by in runs:
        first, last = run[0], run[-1]
        if ended_by is None:
            ended_by = "low_battery" if last.get("low_battery") else "open"
        result.append(
            {
                "start_seq": first["seq"],
                "end_seq": last["seq"],
                "started_at": first["received_at"],
                "ended_at": last["received_at"],
                "hours": round(
                    (
                        parse_ts(last["received_at"]) - parse_ts(first["received_at"])
                    ).total_seconds()
                    / 3600,
                    2,
                ),
                "readings": len(run),
                "v_start": reading_volts(first, device),
                "v_end": reading_volts(last, device),
                "ended_by": ended_by,
            }
        )
    return result


def drain_estimate(device, run, curve):
    """Average drain over a battery run; ends use medians to absorb radio dips."""
    charge = [
        (parse_ts(r["received_at"]), battery_pct(reading_volts(r, device), curve))
        for r in run
    ]
    if len(charge) < 2:
        return None, None
    span_h = (charge[-1][0] - charge[0][0]).total_seconds() / 3600
    k = min(5, len(charge) // 2)
    start = statistics.median(p for _, p in charge[:k])
    end = statistics.median(p for _, p in charge[-k:])
    if span_h < 1 or start - end <= 0:
        return None, None
    rate = (start - end) / span_h
    return round(rate, 2), round(end / rate, 1)


def session_summary(device, readings, now=None):
    """Battery view of one reporting session (oldest → newest readings)."""
    now = now or datetime.now(timezone.utc)
    interval = device["report_interval_s"]
    curve = device_curve(device)
    summary = {
        "boot": readings[-1]["boot"] if readings else None,
        "readings": len(readings),
        "started_at": readings[0]["received_at"] if readings else None,
        "last_at": readings[-1]["received_at"] if readings else None,
        "duration_h": None,
        "power": None,
        "on_battery_h": None,
        "volts": None,
        "battery_pct": None,
        "drain_pct_per_h": None,
        "remaining_h": None,
        "csq": None,
        "missed_reports": 0,
        "minutes_since_last": None,
        "low_battery": False,
        "calibrated": bool(curve),
        "status": "retired"
        if device["status"] == "retired"
        else "never"
        if not readings
        else "stale",
    }
    if not readings:
        return summary
    times = [parse_ts(r["received_at"]) for r in readings]
    last = readings[-1]
    summary["duration_h"] = round((times[-1] - times[0]).total_seconds() / 3600, 2)
    summary["csq"] = last["csq"]
    summary["low_battery"] = bool(last.get("low_battery"))
    since = (now - times[-1]).total_seconds()
    summary["minutes_since_last"] = round(since / 60, 1)
    if device["status"] == "retired":
        summary["status"] = "retired"
    elif since <= 2.4 * interval:
        summary["status"] = "online"
    else:
        summary["status"] = "shutdown" if summary["low_battery"] else "stale"
    summary["missed_reports"] = sum(
        max(0, round((b - a).total_seconds() / interval) - 1)
        for a, b in zip(times, times[1:])
        if (b - a).total_seconds() > 2 * interval
    )
    if is_external(last, device):
        summary["power"] = "external"
        return summary
    summary["volts"] = reading_volts(last, device)
    if summary["volts"] is None:
        return summary
    summary["power"] = "battery"
    summary["battery_pct"] = battery_pct(summary["volts"], curve)
    # Only the current stretch on battery: charging periods would distort the rate.
    run = []
    for r in reversed(readings):
        if reading_volts(r, device) is None:
            break
        run.append(r)
    run.reverse()
    summary["on_battery_h"] = round(
        (
            parse_ts(run[-1]["received_at"]) - parse_ts(run[0]["received_at"])
        ).total_seconds()
        / 3600,
        2,
    )
    summary["drain_pct_per_h"], summary["remaining_h"] = drain_estimate(
        device, run, curve
    )
    return summary


def session_rows(con, did, boot):
    return rows(
        con.execute(
            "SELECT * FROM telemetry WHERE device_id=? AND boot=? ORDER BY seq",
            (did, boot),
        )
    )


def latest_session(con, device):
    if not device["boot_count"]:
        return []
    return session_rows(con, device["id"], device["boot_count"])


def device_view(con, device):
    result = dict(device)
    result.pop("token_sha256")
    result["battery_curve"] = device_curve(device)
    result["battery_curve_source"] = (
        json.loads(device["battery_curve_source"])
        if device["battery_curve_source"]
        else None
    )
    element = (
        con.execute(
            "SELECT code,name FROM elements WHERE id=?", (device["element_id"],)
        ).fetchone()
        if device["element_id"]
        else None
    )
    result["element"] = dict(element) if element else None
    result["session"] = session_summary(device, latest_session(con, device))
    return result


@router.get("/devices")
def devices(con=Depends(get_con, scope="function")):
    return [
        device_view(con, d)
        for d in con.execute("SELECT * FROM devices ORDER BY status, id").fetchall()
    ]


@router.get("/devices/{did}")
def device(did: str, con=Depends(get_con, scope="function")):
    return device_view(con, device_or_404(con, did))


@router.get("/devices/{did}/sessions")
def sessions(
    did: str,
    limit: int = Query(20, ge=1, le=100),
    con=Depends(get_con, scope="function"),
):
    """Most recent reporting sessions with their stretches on battery."""
    device = device_or_404(con, did)
    boots = [
        r[0]
        for r in con.execute(
            "SELECT DISTINCT boot FROM telemetry WHERE device_id=? ORDER BY boot DESC LIMIT ?",
            (did, limit),
        )
    ]
    result = []
    for boot in boots:
        readings = session_rows(con, did, boot)
        runs = battery_runs(device, readings)
        if boot != device["boot_count"] and runs and runs[-1]["ended_by"] == "open":
            runs[-1]["ended_by"] = "session_end"
        result.append(
            {
                "boot": boot,
                "readings": len(readings),
                "started_at": readings[0]["received_at"],
                "last_at": readings[-1]["received_at"],
                "duration_h": round(
                    (
                        parse_ts(readings[-1]["received_at"])
                        - parse_ts(readings[0]["received_at"])
                    ).total_seconds()
                    / 3600,
                    2,
                ),
                "battery_runs": runs,
            }
        )
    return result


@router.get("/devices/{did}/telemetry")
def telemetry(
    did: str,
    response: Response,
    boot: int | None = None,
    limit: int = Query(500, ge=1, le=500),
    offset: int = Query(0, ge=0),
    con=Depends(get_con, scope="function"),
):
    device = device_or_404(con, did)
    curve = device_curve(device)
    boot = boot if boot is not None else device["boot_count"]
    result = rows(
        con.execute(
            "SELECT * FROM telemetry WHERE device_id=? AND boot=? ORDER BY seq LIMIT ? OFFSET ?",
            (did, boot, limit + 1, offset),
        )
    )
    if len(result) > limit:
        response.headers["X-Next-Offset"] = str(offset + limit)
        result = result[:limit]
    for r in result:
        r["ext_power"] = is_external(r, device)
        r["low_battery"] = bool(r.get("low_battery"))
        r["volts"] = reading_volts(r, device)
        r["battery_pct"] = battery_pct(r["volts"], curve)
    return result


# ---------------------------------------------------------------- calibration
CURVE_STEPS = list(range(100, -1, -5))


class Calibration(StrictModel):
    boot: int = Field(ge=1)
    start_seq: int | None = Field(default=None, ge=1)
    end_seq: int | None = Field(default=None, ge=1)


def curve_from_run(device, run):
    """Device curve from a full discharge at roughly constant load.

    Charge remaining is taken as the fraction of the run's time still to go, which
    holds for an always-on device with a steady report interval. Voltage is smoothed
    with a seven-reading median so radio-transmission dips do not shape the curve.
    """
    times = [parse_ts(r["received_at"]) for r in run]
    volts = [reading_volts(r, device) for r in run]
    smooth = [
        statistics.median(volts[max(0, i - 3) : i + 4]) for i in range(len(volts))
    ]
    total = (times[-1] - times[0]).total_seconds()
    curve, floor = [], None
    for pct in CURVE_STEPS:
        target = (1 - pct / 100) * total
        index = min(
            range(len(times)),
            key=lambda i: abs((times[i] - times[0]).total_seconds() - target),
        )
        value = round(smooth[index], 3)
        floor = value if floor is None else min(floor, value)
        curve.append((floor, pct))
    return curve


@router.post("/devices/{did}/calibration")
def calibrate(
    did: str,
    body: Calibration,
    con=Depends(get_con, scope="function"),
    user=Depends(get_user),
):
    require_role(user, "quality", "engineer")
    device = device_or_404(con, did)
    readings = session_rows(con, did, body.boot)
    if not readings:
        raise HTTPException(404, "Session not found for this device")
    runs = battery_runs(device, readings)
    if body.boot != device["boot_count"] and runs and runs[-1]["ended_by"] == "open":
        runs[-1]["ended_by"] = "session_end"
    if body.start_seq is not None or body.end_seq is not None:
        lo, hi = body.start_seq or 1, body.end_seq or 10**9
        chosen = [r for r in runs if r["start_seq"] <= hi and r["end_seq"] >= lo]
        if len(chosen) != 1:
            raise HTTPException(
                409, "The range must fall inside one stretch on battery"
            )
        chosen = chosen[0]
        lo, hi = max(lo, chosen["start_seq"]), min(hi, chosen["end_seq"])
    else:
        if not runs:
            raise HTTPException(409, "This session has no readings on battery")
        chosen = max(runs, key=lambda r: r["hours"])
        lo, hi = chosen["start_seq"], chosen["end_seq"]
    if chosen["ended_by"] not in {"session_end", "low_battery"}:
        raise HTTPException(
            409,
            "Calibrate only with a discharge that ran until the device stopped "
            "(it ended on: " + chosen["ended_by"].replace("_", " ") + ")",
        )
    run = [r for r in readings if lo <= r["seq"] <= hi and reading_volts(r, device)]
    hours = (
        parse_ts(run[-1]["received_at"]) - parse_ts(run[0]["received_at"])
    ).total_seconds() / 3600
    drop = reading_volts(run[0], device) - reading_volts(run[-1], device)
    if len(run) < 30 or hours < 6 or drop < 0.3:
        raise HTTPException(
            409,
            "A calibration needs at least 30 readings, 6 hours and a 0.3 V drop",
        )
    curve = curve_from_run(device, run)
    source = {
        "boot": body.boot,
        "start_seq": lo,
        "end_seq": hi,
        "hours": round(hours, 2),
        "readings": len(run),
        "v_start": reading_volts(run[0], device),
        "v_end": reading_volts(run[-1], device),
        "calibrated_by": user.get("username", user["key"]),
        "calibrated_at": now_iso(),
    }
    con.execute(
        "UPDATE devices SET battery_curve=?, battery_curve_source=? WHERE id=?",
        (json.dumps(curve), json.dumps(source), did),
    )
    log(
        con,
        user,
        "device",
        None,
        "battery_calibrated",
        f"Device {did} battery curve calibrated from session {body.boot} ({source['hours']} h)",
        {"device": did, **source, "curve": curve},
    )
    return {"id": did, "battery_curve": curve, "battery_curve_source": source}


@router.delete("/devices/{did}/calibration")
def reset_calibration(
    did: str, con=Depends(get_con, scope="function"), user=Depends(get_user)
):
    require_role(user, "quality", "engineer")
    device = device_or_404(con, did)
    if not device["battery_curve"]:
        raise HTTPException(409, "Device uses the generic curve already")
    con.execute(
        "UPDATE devices SET battery_curve=NULL, battery_curve_source=NULL WHERE id=?",
        (did,),
    )
    log(
        con,
        user,
        "device",
        None,
        "battery_calibration_reset",
        f"Device {did} battery curve reset to the generic LiPo curve",
        {"device": did},
    )
    return {"id": did, "battery_curve": None}


# ---------------------------------------------------------------- GNSS track
def haversine_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


def track_points(con, did, boot):
    return rows(
        con.execute(
            "SELECT seq,received_at,lat,lon,alt_m,speed_kmh,gnss_sats FROM telemetry WHERE device_id=? AND boot=? AND lat IS NOT NULL ORDER BY seq",
            (did, boot),
        )
    )


@router.get("/devices/{did}/track")
def track(did: str, boot: int | None = None, con=Depends(get_con, scope="function")):
    """Positions reported in one session, with distance and duration."""
    device = device_or_404(con, did)
    boot = boot if boot is not None else device["boot_count"]
    points = track_points(con, did, boot)
    distance = sum(
        haversine_km((a["lat"], a["lon"]), (b["lat"], b["lon"]))
        for a, b in zip(points, points[1:])
    )
    hours = (
        (
            parse_ts(points[-1]["received_at"]) - parse_ts(points[0]["received_at"])
        ).total_seconds()
        / 3600
        if len(points) > 1
        else 0
    )
    return {
        "boot": boot,
        "points": points,
        "distance_km": round(distance, 3),
        "duration_h": round(hours, 3),
        "avg_speed_kmh": round(distance / hours, 2) if hours >= 0.01 else None,
    }


@router.get("/devices/{did}/track.gpx")
def track_gpx(
    did: str, boot: int | None = None, con=Depends(get_con, scope="function")
):
    """GPX 1.1 export of one session's positions (opens in any map application)."""
    device = device_or_404(con, did)
    boot = boot if boot is not None else device["boot_count"]
    points = track_points(con, did, boot)
    from xml.sax.saxutils import escape

    segments = "".join(
        f'<trkpt lat="{p["lat"]:.6f}" lon="{p["lon"]:.6f}">'
        + (f"<ele>{p['alt_m']:.1f}</ele>" if p["alt_m"] is not None else "")
        + f"<time>{escape(parse_ts(p['received_at']).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))}</time></trkpt>"
        for p in points
    )
    name = escape(f"{device['id']} session {boot}")
    gpx = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1" creator="QTrace" xmlns="http://www.topografix.com/GPX/1/1">'
        f"<trk><name>{name}</name><trkseg>{segments}</trkseg></trk></gpx>"
    )
    return PlainResponse(
        gpx,
        media_type="application/gpx+xml",
        headers={
            "Content-Disposition": f'attachment; filename="{device["id"]}-session-{boot}.gpx"'
        },
    )
