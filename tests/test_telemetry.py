import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from test_api import as_
from app import db, telemetry
from app.audit import verify
from app.migrations import migrate, VERSION

INGEST = "/api/telemetry/ingest"


@pytest.fixture(autouse=True)
def no_rate_limit(monkeypatch):
    monkeypatch.setenv("QMS_TELEMETRY_MIN_INTERVAL_S", "0")


def register(client, did="site-node-01", **extra):
    response = client.post(
        "/api/devices",
        json={"id": did, "name": "Battery test node", **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()["token"]


def send(client, token, seq, uptime=None, auth="header", headers=None, **values):
    body = {"seq": seq, "uptime_s": uptime if uptime is not None else seq * 300}
    body.update(values)
    sent = {} if headers is None else dict(headers)
    if auth == "header":
        sent["Authorization"] = f"Bearer {token}"
    elif auth == "body":
        body["token"] = token
    # A device sends neither the browser marker header nor a demo identity.
    return client.post(
        INGEST,
        json=body,
        headers={"X-QTrace-Request": "", "X-Demo-User": "", **sent},
    )


def test_device_registration_returns_token_once_and_stores_only_a_hash(client):
    token = register(client, element_id=1, hardware="T-SIM7672G-S3")
    listed = client.get("/api/devices").json()
    node = next(d for d in listed if d["id"] == "site-node-01")
    assert "token_sha256" not in node and token not in str(listed)
    assert node["element"]["code"]
    assert node["session"]["status"] == "never"
    con = db.connect()
    stored = con.execute(
        "SELECT token_sha256 FROM devices WHERE id='site-node-01'"
    ).fetchone()[0]
    con.close()
    assert stored == telemetry.token_digest(token) and stored != token
    assert (
        client.post(
            "/api/devices", json={"id": "site-node-01", "name": "Duplicate"}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/devices", json={"id": "x", "name": "Too short identifier"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/devices", json={"id": "node-99", "name": "Node", "element_id": 999}
        ).status_code
        == 404
    )


def test_only_quality_and_engineering_manage_devices(client):
    assert (
        client.post(
            "/api/devices",
            headers=as_("inspector"),
            json={"id": "node-02", "name": "Node two"},
        ).status_code
        == 403
    )
    token = register(client, "node-03")
    assert (
        client.post("/api/devices/node-03/retire", headers=as_("inspector")).status_code
        == 403
    )
    assert send(client, token, 1).status_code == 200


def test_ingest_requires_a_valid_active_device_token(client):
    token = register(client)
    assert send(client, token, 1, auth=None).status_code == 401
    assert send(client, "x" * 43, 1).status_code == 401
    assert send(client, token, 1, device="other-node").status_code == 401
    conflicting = send(
        client, "y" * 43, 1, headers={"Authorization": f"Bearer {token}"}, auth="body"
    )
    assert conflicting.status_code == 401
    assert send(client, token, 1, auth="body", device="site-node-01").json()["ok"]
    assert client.post("/api/devices/site-node-01/retire").status_code == 200
    assert send(client, token, 2).status_code == 403
    assert client.post("/api/devices/site-node-01/retire").status_code == 409
    assert client.post("/api/devices/site-node-01/rotate-token").status_code == 409


def test_rotated_token_replaces_the_previous_one(client):
    old = register(client)
    new = client.post("/api/devices/site-node-01/rotate-token").json()["token"]
    assert new != old
    assert send(client, old, 1).status_code == 401
    assert send(client, new, 1).status_code == 200
    assert client.post("/api/devices/missing-node/rotate-token").status_code == 404


def test_ingest_rejects_malformed_and_implausible_readings(client):
    token = register(client)
    for values in (
        {"bat_mv": 9000},
        {"bat_mv": 1200},
        {"csq": 45},
        {"surface_c": 300},
        {"rh_pct": 140},
        {"unexpected": 1},
    ):
        assert send(client, token, 1, **values).status_code == 422, values
    raw = client.post(
        INGEST,
        content=b'{"seq":1,"uptime_s":5,"bat_mv":NaN}',
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    assert raw.status_code == 422
    oversized = client.post(
        INGEST,
        content=b'{"seq":1,"uptime_s":5,"pad":"' + b"a" * 5000 + b'"}',
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    assert oversized.status_code == 413
    assert send(client, token, 1, bat_mv=0, modem_mv=3990, csq=99).status_code == 200
    reading = client.get("/api/devices/site-node-01/telemetry").json()[0]
    assert reading["bat_mv"] is None and reading["volts"] == 3.99


def test_exemption_does_not_open_other_writes_or_reads(client):
    plain = {"X-QTrace-Request": "", "X-Demo-User": "quality"}
    assert (
        client.post(
            "/api/devices", headers=plain, json={"id": "node-04", "name": "Node"}
        ).status_code
        == 403
    )
    assert client.post("/api/ncrs/1/advance", headers=plain, json={}).status_code == 403
    assert (
        client.post(
            INGEST + "/",
            headers={"X-QTrace-Request": ""},
            json={"seq": 1, "uptime_s": 1},
        ).status_code
        == 403
    )
    assert (
        client.post(
            INGEST,
            headers={"Origin": "https://evil.example"},
            json={"seq": 1, "uptime_s": 1},
        ).status_code
        == 403
    )


def test_exemption_holds_in_authenticated_mode(client, monkeypatch):
    token = register(client)
    monkeypatch.setenv("QMS_MODE", "authenticated")
    monkeypatch.setenv("QMS_SESSION_SECRET", "s" * 40)
    assert send(client, token, 1).status_code == 200
    assert client.get("/api/devices").status_code == 401
    assert (
        client.post(
            "/api/devices", json={"id": "node-05", "name": "Session required"}
        ).status_code
        == 401
    )


def test_sessions_duplicates_and_ordering(client):
    token = register(client)
    first = send(client, token, 1, uptime=10, bat_mv=4150, csq=24, boot_id="a1b2")
    assert first.json() == {"ok": True, "duplicate": False, "boot": 1}
    assert send(client, token, 2, uptime=310, boot_id="a1b2").json()["boot"] == 1
    assert send(client, token, 2, uptime=310, boot_id="a1b2").json()["duplicate"]
    assert send(client, token, 4, uptime=910, boot_id="a1b2").status_code == 200
    # A missing earlier reading that arrives late cannot be inserted out of order.
    assert send(client, token, 3, uptime=600, boot_id="a1b2").status_code == 409
    restarted = send(client, token, 1, uptime=12, bat_mv=4180, boot_id="c3d4")
    assert restarted.json() == {"ok": True, "duplicate": False, "boot": 2}
    # Firmware without a boot identifier: a reset of uptime and sequence starts anew.
    assert send(client, token, 2, uptime=320).json()["boot"] == 2
    assert send(client, token, 1, uptime=15).json()["boot"] == 3
    assert len(client.get("/api/devices/site-node-01/telemetry").json()) == 1
    assert len(client.get("/api/devices/site-node-01/telemetry?boot=1").json()) == 3
    assert len(client.get("/api/devices/site-node-01/telemetry?boot=2").json()) == 2
    events = [
        e
        for e in client.get("/api/events?limit=200").json()
        if e["entity"] == "device" and e["action"] == "session_started"
    ]
    assert len(events) == 3
    con = db.connect()
    assert verify(con)["valid"]
    con.close()


def test_rate_limit_per_device(client, monkeypatch):
    token = register(client)
    monkeypatch.setenv("QMS_TELEMETRY_MIN_INTERVAL_S", "30")
    assert send(client, token, 1).status_code == 200
    assert send(client, token, 2).status_code == 429


def test_telemetry_pagination(client):
    token = register(client)
    for seq in range(1, 8):
        assert send(client, token, seq).status_code == 200
    page = client.get("/api/devices/site-node-01/telemetry?limit=5")
    assert page.headers["X-Next-Offset"] == "5" and len(page.json()) == 5
    rest = client.get("/api/devices/site-node-01/telemetry?limit=5&offset=5")
    assert "X-Next-Offset" not in rest.headers and len(rest.json()) == 2
    assert (
        client.get("/api/devices/site-node-01/telemetry?limit=900").status_code == 422
    )
    assert client.get("/api/devices/nobody/telemetry").status_code == 404


def test_environmental_values_store_server_side_dew_point(client):
    token = register(client)
    assert (
        send(client, token, 1, air_c=20.0, rh_pct=60.0, surface_c=14.5).status_code
        == 200
    )
    reading = client.get("/api/devices/site-node-01/telemetry").json()[0]
    assert reading["dew_point_c"] == pytest.approx(12.0, abs=0.1)
    assert telemetry.dew_point_c(20.0, 0) is None


def test_battery_estimation_and_session_summary():
    assert telemetry.battery_pct(4.25) == 100
    assert telemetry.battery_pct(3.84) == 50
    assert telemetry.battery_pct(3.0) == 0
    assert telemetry.battery_pct(None) is None
    start = datetime(2026, 10, 26, 12, tzinfo=timezone.utc)
    device = {"report_interval_s": 300, "status": "active"}
    readings = []
    for i in range(37):
        if 10 <= i < 13:
            continue  # three missed five-minute reports
        readings.append(
            {
                "boot": 1,
                "received_at": (start + timedelta(minutes=5 * i)).isoformat(),
                "bat_mv": round(4100 - 4 * i),
                "modem_mv": None,
                "csq": 23,
            }
        )
    now = start + timedelta(hours=3, minutes=2)
    summary = telemetry.session_summary(device, readings, now)
    assert summary["duration_h"] == 3.0 and summary["readings"] == 34
    assert summary["missed_reports"] == 3
    assert summary["status"] == "online" and summary["volts"] == 3.956
    assert summary["drain_pct_per_h"] > 0 and summary["remaining_h"] > 0
    later = telemetry.session_summary(device, readings, now + timedelta(hours=1))
    assert later["status"] == "stale"
    retired = telemetry.session_summary({**device, "status": "retired"}, readings, now)
    assert retired["status"] == "retired"
    assert telemetry.session_summary(device, [])["status"] == "never"
    retired_unused = {**device, "status": "retired"}
    assert telemetry.session_summary(retired_unused, [])["status"] == "retired"


def test_demo_dataset_contains_a_finished_fictitious_battery_test(client):
    demo = client.get("/api/devices/demo-tsim-01").json()
    session = demo["session"]
    assert session["readings"] == 27 * 12 and session["status"] == "stale"
    assert 26 <= session["duration_h"] <= 27 and session["volts"] < 3.5
    assert "fictitious" in demo["name"].lower()


def test_migration_from_v4_adds_monitoring_without_touching_records():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript(db.SCHEMA)
    db.seed(con)
    migrate(con)
    con.execute("PRAGMA user_version = 4")
    for table in ("telemetry", "devices", "monitoring_rules"):
        con.execute(f"DROP TABLE {table}")
    before = {
        t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in ("inspections", "ncrs", "events", "elements")
    }
    migrate(con)
    migrate(con)
    assert con.execute("PRAGMA user_version").fetchone()[0] == VERSION == 7
    for table, count in before.items():
        assert con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == count
    assert con.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 0
    con.close()


def test_remaining_time_uses_whole_session_not_the_flat_plateau():
    start = datetime(2026, 10, 26, 21, 45, tzinfo=timezone.utc)
    device = {"report_interval_s": 300, "status": "active"}
    readings = []
    for i in range(117):
        hours = i / 12
        # Fast early drop, then the flat plateau seen in the field test.
        volts = 4.088 - 0.136 * min(hours, 7.7) / 7.7 - 0.004 * max(0, hours - 7.7)
        if i % 17 == 5:
            volts -= 0.02  # transient dip during an LTE transmission
        readings.append(
            {
                "boot": 3,
                "received_at": (start + timedelta(hours=hours)).isoformat(),
                "bat_mv": round(volts * 1000),
                "modem_mv": 3800,
                "csq": 20,
            }
        )
    now = start + timedelta(hours=9.7)
    summary = telemetry.session_summary(device, readings, now)
    expected = (
        telemetry.battery_pct(4.088)
        - telemetry.battery_pct(readings[-1]["bat_mv"] / 1000)
    ) / summary["duration_h"]
    assert summary["drain_pct_per_h"] == pytest.approx(expected, rel=0.1)
    assert 25 < summary["remaining_h"] < 60
    short = telemetry.session_summary(device, readings[:10], start + timedelta(hours=1))
    assert short["remaining_h"] is None  # under one hour of data


class Clock:
    """Deterministic receive times for ingest: advance five minutes per reading."""

    def __init__(
        self, monkeypatch, start=datetime(2026, 10, 26, 21, 45, tzinfo=timezone.utc)
    ):
        self.now = start
        monkeypatch.setattr(telemetry, "now_iso", lambda: self.now.isoformat())

    def tick(self, minutes=5):
        self.now += timedelta(minutes=minutes)


def discharge(
    client, token, clock, boot_id, hours, v_start=4.10, v_end=3.20, seq0=1, **extra
):
    steps = int(hours * 12)
    for i in range(steps):
        volts = v_start - (v_start - v_end) * (i / (steps - 1)) ** 1.6
        if i % 23 == 7:
            volts -= 0.03  # transmission dip
        response = send(
            client,
            token,
            seq0 + i,
            uptime=25 + 300 * (seq0 + i - 1),
            boot_id=boot_id,
            bat_mv=round(volts * 1000),
            modem_mv=4190,
            ext_power=False,
            **extra,
        )
        assert response.status_code == 200, response.text
        clock.tick()
    return seq0 + steps


def test_external_power_is_reported_inferred_and_excluded_from_estimates(
    client, monkeypatch
):
    clock = Clock(monkeypatch)
    token = register(client)
    # Old firmware on USB before the device ever reported a battery ADC value.
    for seq in range(1, 4):
        send(client, token, seq, uptime=seq * 300, boot_id="aa11", modem_mv=3820)
        clock.tick()
    device = client.get("/api/devices/site-node-01").json()
    assert device["session"]["power"] == "battery"  # no ADC known yet: modem voltage
    # Unplugged: battery readings arrive, then USB again with old firmware (bat_mv 0).
    next_seq = discharge(client, token, clock, "aa11", 2, v_end=3.95, seq0=4)
    send(
        client,
        token,
        next_seq,
        uptime=next_seq * 300,
        boot_id="aa11",
        bat_mv=0,
        modem_mv=3820,
    )
    clock.tick()
    device = client.get("/api/devices/site-node-01").json()
    session = device["session"]
    assert device["battery_adc"] == 1
    assert session["power"] == "external" and session["volts"] is None
    assert session["battery_pct"] is None and session["remaining_h"] is None
    readings = client.get("/api/devices/site-node-01/telemetry").json()
    assert readings[-1]["ext_power"] is True and readings[-1]["volts"] is None
    # Explicit flag from new firmware, then back on battery: only that stretch counts.
    send(
        client,
        token,
        next_seq + 1,
        uptime=(next_seq + 1) * 300,
        boot_id="aa11",
        ext_power=True,
        modem_mv=3820,
    )
    clock.tick()
    discharge(
        client, token, clock, "aa11", 1.5, v_start=4.10, v_end=4.00, seq0=next_seq + 2
    )
    session = client.get("/api/devices/site-node-01").json()["session"]
    assert session["power"] == "battery"
    assert 1.3 <= session["on_battery_h"] <= 1.5
    assert session["duration_h"] > 3.5
    assert session["drain_pct_per_h"] and session["remaining_h"]


def test_low_battery_shutdown_is_audited_and_shown(client, monkeypatch):
    clock = Clock(monkeypatch)
    token = register(client)
    discharge(client, token, clock, "bb22", 1, v_start=3.45, v_end=3.30)
    send(
        client,
        token,
        13,
        uptime=13 * 300,
        boot_id="bb22",
        bat_mv=3280,
        low_battery=True,
    )
    clock.tick(60)
    session = client.get("/api/devices/site-node-01").json()["session"]
    assert session["low_battery"] is True and session["status"] == "shutdown"
    events = client.get("/api/events?limit=50").json()
    assert any(e["action"] == "low_battery" for e in events)


def test_sessions_list_battery_runs_and_how_they_ended(client, monkeypatch):
    clock = Clock(monkeypatch)
    token = register(client)
    discharge(client, token, clock, "cc33", 8)  # runs until the device stops
    send(client, token, 1, uptime=20, boot_id="dd44", ext_power=True, modem_mv=3820)
    clock.tick()
    discharge(client, token, clock, "dd44", 1, seq0=2)
    sessions = client.get("/api/devices/site-node-01/sessions").json()
    assert [s["boot"] for s in sessions] == [2, 1]
    assert sessions[1]["battery_runs"][0]["ended_by"] == "session_end"
    assert 7.8 <= sessions[1]["battery_runs"][0]["hours"] <= 8
    assert sessions[0]["battery_runs"][-1]["ended_by"] == "open"
    assert client.get("/api/devices/nobody/sessions").status_code == 404


def test_calibration_from_a_full_discharge(client, monkeypatch):
    clock = Clock(monkeypatch)
    token = register(client)
    discharge(client, token, clock, "ee55", 12, v_start=4.10, v_end=3.00)
    send(client, token, 1, uptime=20, boot_id="ff66", bat_mv=4100, ext_power=False)
    clock.tick()
    assert (
        client.post(
            "/api/devices/site-node-01/calibration",
            headers=as_("inspector"),
            json={"boot": 1},
        ).status_code
        == 403
    )
    result = client.post(
        "/api/devices/site-node-01/calibration", json={"boot": 1}
    ).json()
    curve = result["battery_curve"]
    assert curve[0][1] == 100 and curve[-1][1] == 0 and len(curve) == 21
    assert all(a[0] >= b[0] for a, b in zip(curve, curve[1:]))
    assert 4.0 <= curve[0][0] <= 4.11 and curve[-1][0] <= 3.1
    assert result["battery_curve_source"]["boot"] == 1
    device = client.get("/api/devices/site-node-01").json()
    assert device["session"]["calibrated"] is True and device["battery_curve"]
    # Mid-run voltage now maps by the device's own discharge, not the generic curve.
    mid = curve[10][0]
    assert telemetry.battery_pct(mid, [tuple(p) for p in curve]) == pytest.approx(
        50, abs=1
    )
    readings = client.get("/api/devices/site-node-01/telemetry?boot=1").json()
    assert readings[0]["battery_pct"] >= 95
    events = [e["action"] for e in client.get("/api/events?limit=50").json()]
    assert "battery_calibrated" in events
    assert client.delete("/api/devices/site-node-01/calibration").status_code == 200
    assert client.delete("/api/devices/site-node-01/calibration").status_code == 409
    assert client.get("/api/devices/site-node-01").json()["battery_curve"] is None


def test_calibration_rejects_incomplete_or_short_discharges(client, monkeypatch):
    clock = Clock(monkeypatch)
    token = register(client)
    discharge(client, token, clock, "gg77", 3)
    url = "/api/devices/site-node-01/calibration"
    # Still running: not a complete discharge.
    assert (
        "until the device stopped"
        in client.post(url, json={"boot": 1}).json()["detail"]
    )
    send(
        client,
        token,
        37,
        uptime=37 * 300,
        boot_id="gg77",
        ext_power=True,
        modem_mv=3820,
    )
    clock.tick()
    # Ended because it was plugged in.
    assert client.post(url, json={"boot": 1}).status_code == 409
    send(client, token, 1, uptime=20, boot_id="hh88", bat_mv=4100, ext_power=False)
    clock.tick()
    assert client.post(url, json={"boot": 9}).status_code == 404
    assert (
        client.post(url, json={"boot": 1, "start_seq": 1, "end_seq": 5}).status_code
        == 409
    )
    assert client.post(url, json={"boot": 2}).status_code == 409  # too short


def test_gnss_positions_track_and_gpx(client, monkeypatch):
    clock = Clock(monkeypatch)
    token = register(client)
    # A short walk northwards: ~0.11 km per reading.
    for i in range(10):
        response = send(
            client,
            token,
            i + 1,
            uptime=25 + 45 * i,
            boot_id="gp01",
            bat_mv=4000,
            lat=40.4168 + 0.001 * i,
            lon=-3.7038,
            alt_m=650.5,
            speed_kmh=4.8,
            gnss_sats=9,
        )
        assert response.status_code == 200, response.text
        clock.tick(1)
    # Readings without a fix are stored without a position.
    assert (
        send(client, token, 11, uptime=500, boot_id="gp01", bat_mv=4000).status_code
        == 200
    )
    track = client.get("/api/devices/site-node-01/track").json()
    assert len(track["points"]) == 10
    assert track["distance_km"] == pytest.approx(1.0, abs=0.02)
    assert track["duration_h"] == pytest.approx(9 / 60, abs=0.001)
    assert track["avg_speed_kmh"] == pytest.approx(6.67, abs=0.1)
    gpx = client.get("/api/devices/site-node-01/track.gpx")
    assert gpx.headers["content-type"].startswith("application/gpx+xml")
    assert gpx.text.count("<trkpt") == 10 and 'lat="40.416800"' in gpx.text
    assert "<ele>650.5</ele>" in gpx.text
    empty = client.get("/api/devices/site-node-01/track?boot=99").json()
    assert empty["points"] == [] and empty["distance_km"] == 0


def test_gnss_validation(client):
    token = register(client)
    for values in (
        {"lat": 40.4},
        {"lon": -3.7},
        {"lat": 0, "lon": 0},
        {"lat": 95, "lon": 0.1},
        {"lat": 40.4, "lon": -3.7, "speed_kmh": -1},
    ):
        assert send(client, token, 1, **values).status_code == 422, values
    csp = client.get("/").headers["content-security-policy"]
    assert "img-src 'self' data: blob: https://tile.openstreetmap.org" in csp
    assert "script-src 'self';" in csp
