"""Registered field devices and authenticated telemetry (phase 1: device health).

Devices authenticate with a per-device bearer token, never with a user session.
Readings are immutable. Only device lifecycle and session starts enter the audit
chain; individual readings do not.
"""

import hashlib
import hmac
import math
import os
import secrets
import statistics
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field, field_validator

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


def battery_pct(volts):
    if volts is None:
        return None
    if volts >= LIPO_CURVE[0][0]:
        return 100.0
    for (v1, p1), (v2, p2) in zip(LIPO_CURVE, LIPO_CURVE[1:]):
        if volts >= v2:
            return round(p2 + (p1 - p2) * (volts - v2) / (v1 - v2), 1)
    return 0.0


def dew_point_c(air_c, rh_pct):
    """Magnus formula (a=17.62, b=243.12 °C); valid for normal site conditions."""
    if air_c is None or rh_pct is None or rh_pct <= 0:
        return None
    gamma = math.log(rh_pct / 100) + 17.62 * air_c / (243.12 + air_c)
    return round(243.12 * gamma / (17.62 - gamma), 2)


def reading_volts(row):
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
    con.execute(
        "INSERT INTO telemetry(device_id,boot,received_at,seq,uptime_s,bat_mv,modem_mv,csq,surface_c,air_c,rh_pct,dew_point_c) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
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
                )
            ),
        ),
    )
    con.execute(
        "UPDATE devices SET last_seen_at=?, last_seq=?, last_uptime_s=?, boot_count=?, last_boot_id=? WHERE id=?",
        (received, body.seq, body.uptime_s, boot, body.boot_id, device["id"]),
    )
    if new_session:
        actor = {
            "name": f"device:{device['id']}",
            "username": f"device:{device['id']}",
            "key": "device",
        }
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
def session_summary(device, readings, now=None):
    """Battery-test view of one reporting session (oldest → newest readings)."""
    now = now or datetime.now(timezone.utc)
    interval = device["report_interval_s"]
    summary = {
        "boot": readings[-1]["boot"] if readings else None,
        "readings": len(readings),
        "started_at": readings[0]["received_at"] if readings else None,
        "last_at": readings[-1]["received_at"] if readings else None,
        "duration_h": None,
        "volts": None,
        "battery_pct": None,
        "drain_pct_per_h": None,
        "remaining_h": None,
        "csq": None,
        "missed_reports": 0,
        "minutes_since_last": None,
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
    summary["volts"] = reading_volts(last)
    summary["battery_pct"] = battery_pct(summary["volts"])
    summary["csq"] = last["csq"]
    since = (now - times[-1]).total_seconds()
    summary["minutes_since_last"] = round(since / 60, 1)
    summary["status"] = (
        "retired"
        if device["status"] == "retired"
        else "online"
        if since <= 2.4 * interval
        else "stale"
    )
    summary["missed_reports"] = sum(
        max(0, round((b - a).total_seconds() / interval) - 1)
        for a, b in zip(times, times[1:])
        if (b - a).total_seconds() > 2 * interval
    )
    # Drain rate over the whole session. A LiPo spends most of its charge on a flat
    # voltage plateau, so a short recent window understates the drain and inflates the
    # remaining time. Each end uses the median of up to five readings to absorb the
    # few-millivolt dips caused by radio transmissions.
    charge = [
        (t, battery_pct(reading_volts(r)))
        for t, r in zip(times, readings)
        if reading_volts(r) is not None
    ]
    if len(charge) >= 2:
        span_h = (charge[-1][0] - charge[0][0]).total_seconds() / 3600
        k = min(5, len(charge) // 2)
        start = statistics.median(p for _, p in charge[:k])
        end = statistics.median(p for _, p in charge[-k:])
        if span_h >= 1 and start - end > 0:
            rate = (start - end) / span_h
            summary["drain_pct_per_h"] = round(rate, 2)
            summary["remaining_h"] = round(end / rate, 1)
    return summary


def latest_session(con, device):
    if not device["boot_count"]:
        return []
    return rows(
        con.execute(
            "SELECT * FROM telemetry WHERE device_id=? AND boot=? ORDER BY seq",
            (device["id"], device["boot_count"]),
        )
    )


def device_view(con, device):
    result = dict(device)
    result.pop("token_sha256")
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
        r["volts"] = reading_volts(r)
        r["battery_pct"] = battery_pct(r["volts"])
    return result
