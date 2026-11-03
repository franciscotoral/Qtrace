"""Additive, versioned migrations. Existing records never receive invented evidence."""

from datetime import datetime, timedelta, timezone

VERSION = 7


def migrate(con, demo=False):
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version > VERSION:
        raise RuntimeError(
            "Database is newer than this application; restore matching application version"
        )
    if version < 2:
        for table, column, declaration in [
            ("ncrs", "version", "INTEGER NOT NULL DEFAULT 1"),
            ("ncrs", "blocks_work", "INTEGER NOT NULL DEFAULT 1"),
            ("ncrs", "release_conditions", "TEXT"),
            ("ncrs", "evidence_id", "TEXT"),
            ("ncrs", "acceptance_inspection_id", "INTEGER REFERENCES inspections(id)"),
            ("inspections", "evidence_id", "TEXT"),
            ("inspections", "itp_revision", "TEXT"),
            ("requirements", "revision", "TEXT NOT NULL DEFAULT 'A'"),
            ("events", "actor_id", "TEXT"),
            ("events", "payload", "TEXT NOT NULL DEFAULT '{}'"),
            ("events", "previous_hash", "TEXT NOT NULL DEFAULT ''"),
            ("events", "hash", "TEXT NOT NULL DEFAULT ''"),
            ("kc_columns", "design_revision_id", "INTEGER"),
            ("kc_columns", "import_id", "TEXT"),
        ]:
            existing = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
        con.executescript("""
        CREATE TABLE IF NOT EXISTS evidence (
          id TEXT PRIMARY KEY, element_id INTEGER REFERENCES elements(id),
          itp_item_id INTEGER REFERENCES itp_items(id), ncr_id INTEGER REFERENCES ncrs(id),
          name TEXT NOT NULL, mime TEXT NOT NULL, sha256 TEXT NOT NULL,
          content BLOB NOT NULL, uploaded_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS design_revisions (
          id INTEGER PRIMARY KEY, element_id INTEGER NOT NULL REFERENCES elements(id),
          revision TEXT NOT NULL, reference TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
          created_by TEXT NOT NULL, approved_by TEXT, approved_at TEXT,
          depth_tolerance REAL NOT NULL DEFAULT 0.2, binder_ratio REAL NOT NULL DEFAULT 0.95,
          UNIQUE(element_id, revision)
        );
        CREATE TABLE IF NOT EXISTS design_columns (
          revision_id INTEGER NOT NULL REFERENCES design_revisions(id), column_no TEXT NOT NULL,
          depth REAL NOT NULL CHECK(depth > 0), binder REAL NOT NULL CHECK(binder > 0),
          PRIMARY KEY(revision_id, column_no)
        );
        CREATE TABLE IF NOT EXISTS imports (
          id TEXT PRIMARY KEY, element_id INTEGER NOT NULL REFERENCES elements(id),
          name TEXT NOT NULL, sha256 TEXT NOT NULL, content BLOB NOT NULL,
          design_revision_id INTEGER NOT NULL REFERENCES design_revisions(id),
          imported_by TEXT NOT NULL, created_at TEXT NOT NULL, rules_version TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS handovers (
          id TEXT PRIMARY KEY, element_id INTEGER NOT NULL REFERENCES elements(id),
          revision INTEGER NOT NULL, approved_by TEXT NOT NULL, approved_at TEXT NOT NULL,
          manifest TEXT NOT NULL, sha256 TEXT NOT NULL, package BLOB NOT NULL,
          UNIQUE(element_id, revision)
        );
        CREATE INDEX IF NOT EXISTS idx_inspections_element_item ON inspections(element_id,itp_item_id,id);
        CREATE INDEX IF NOT EXISTS idx_ncrs_element_status ON ncrs(element_id,status);
        CREATE INDEX IF NOT EXISTS idx_ncrs_requirement ON ncrs(requirement_id);
        CREATE INDEX IF NOT EXISTS idx_items_itp ON itp_items(itp_id,seq);
        CREATE INDEX IF NOT EXISTS idx_events_entity ON events(entity,entity_id,id);
        CREATE INDEX IF NOT EXISTS idx_evidence_element ON evidence(element_id,itp_item_id);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_design_approved ON design_revisions(element_id) WHERE status='approved';
        PRAGMA user_version = 2;
        """)
        # An immutable snapshot of the ITP revision, without manufacturing past evidence.
        con.execute(
            "UPDATE inspections SET itp_revision=(SELECT i.revision FROM itps i JOIN itp_items it ON it.itp_id=i.id WHERE it.id=inspections.itp_item_id) WHERE itp_revision IS NULL"
        )
        if demo:
            for element in con.execute(
                "SELECT id FROM elements WHERE type='kc_area'"
            ).fetchall():
                cur = con.execute(
                    "INSERT INTO design_revisions(element_id,revision,reference,status,created_by,approved_by,approved_at) VALUES (?,'DEMO-A','Fictitious approved design DEMO-GI-11','approved','demo:engineer','demo:engineer',?)",
                    (element[0], datetime.now(timezone.utc).isoformat()),
                )
                con.executemany(
                    "INSERT INTO design_columns VALUES (?,?,?,?)",
                    [
                        (cur.lastrowid, f"H2-{i:03}", 9.0 if i <= 20 else 10.5, 28.0)
                        for i in range(1, 71)
                    ],
                )
    if version < 3:
        for table in ("requirements", "itps"):
            for column, declaration in [
                ("status", "TEXT NOT NULL DEFAULT 'approved'"),
                ("created_by", "TEXT"),
                ("approved_by", "TEXT"),
                ("approved_at", "TEXT"),
                ("supersedes_id", f"INTEGER REFERENCES {table}(id)"),
            ]:
                if column not in {
                    r[1] for r in con.execute(f"PRAGMA table_info({table})")
                }:
                    con.execute(
                        f"ALTER TABLE {table} ADD COLUMN {column} {declaration}"
                    )
        con.execute("PRAGMA user_version = 3")
    if version < 4:
        if "check_kind" not in {
            r[1] for r in con.execute("PRAGMA table_info(itp_items)")
        }:
            con.execute(
                "ALTER TABLE itp_items ADD COLUMN check_kind TEXT NOT NULL DEFAULT 'inspection'"
            )
        con.execute(
            "UPDATE itp_items SET check_kind='production_review' WHERE seq=3 AND itp_id IN (SELECT id FROM itps WHERE applies_to='kc_area')"
        )
        con.execute("PRAGMA user_version = 4")
    if version < 5:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS devices (
          id TEXT PRIMARY KEY, name TEXT NOT NULL,
          element_id INTEGER REFERENCES elements(id), hardware TEXT NOT NULL DEFAULT '',
          report_interval_s INTEGER NOT NULL DEFAULT 300 CHECK(report_interval_s >= 60),
          token_sha256 TEXT NOT NULL UNIQUE,
          status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','retired')),
          created_by TEXT NOT NULL, created_at TEXT NOT NULL, retired_at TEXT,
          last_seen_at TEXT, last_seq INTEGER NOT NULL DEFAULT 0,
          last_uptime_s INTEGER NOT NULL DEFAULT 0, boot_count INTEGER NOT NULL DEFAULT 0,
          last_boot_id TEXT
        );
        CREATE TABLE IF NOT EXISTS telemetry (
          id INTEGER PRIMARY KEY, device_id TEXT NOT NULL REFERENCES devices(id),
          boot INTEGER NOT NULL, received_at TEXT NOT NULL,
          seq INTEGER NOT NULL, uptime_s INTEGER NOT NULL,
          bat_mv INTEGER, modem_mv INTEGER, csq INTEGER,
          surface_c REAL, air_c REAL, rh_pct REAL, dew_point_c REAL,
          UNIQUE(device_id, boot, seq)
        );
        CREATE TABLE IF NOT EXISTS monitoring_rules (
          id INTEGER PRIMARY KEY, element_id INTEGER NOT NULL REFERENCES elements(id),
          revision TEXT NOT NULL, metric TEXT NOT NULL, min_value REAL, max_value REAL,
          sustain_minutes INTEGER NOT NULL DEFAULT 15, reference TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'draft', created_by TEXT NOT NULL,
          approved_by TEXT, approved_at TEXT, UNIQUE(element_id, metric, revision)
        );
        CREATE INDEX IF NOT EXISTS idx_telemetry_device_time ON telemetry(device_id, received_at);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_rule_approved ON monitoring_rules(element_id, metric) WHERE status='approved';
        """)
        if demo and not con.execute("SELECT 1 FROM devices").fetchone():
            seed_demo_device(con)
        con.execute("PRAGMA user_version = 5")
    if version < 6:
        for table, column, declaration in [
            ("telemetry", "ext_power", "INTEGER"),
            ("telemetry", "low_battery", "INTEGER NOT NULL DEFAULT 0"),
            ("devices", "battery_adc", "INTEGER NOT NULL DEFAULT 0"),
            ("devices", "battery_curve", "TEXT"),
            ("devices", "battery_curve_source", "TEXT"),
        ]:
            existing = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
        # Devices that already reported a battery ADC value keep that capability.
        con.execute(
            "UPDATE devices SET battery_adc=1 WHERE id IN (SELECT DISTINCT device_id FROM telemetry WHERE bat_mv IS NOT NULL)"
        )
        con.execute("PRAGMA user_version = 6")
    if version < 7:
        for column, declaration in [
            ("lat", "REAL"),
            ("lon", "REAL"),
            ("alt_m", "REAL"),
            ("speed_kmh", "REAL"),
            ("gnss_sats", "INTEGER"),
        ]:
            existing = {r[1] for r in con.execute("PRAGMA table_info(telemetry)")}
            if column not in existing:
                con.execute(f"ALTER TABLE telemetry ADD COLUMN {column} {declaration}")
        con.execute("PRAGMA user_version = 7")
    con.commit()


def seed_demo_device(con):
    """A fictitious, already finished battery test: synthetic readings only."""
    import secrets

    from .telemetry import token_digest

    end = datetime.now(timezone.utc) - timedelta(hours=3)
    count = 27 * 12  # 27 h at five-minute intervals
    start = end - timedelta(minutes=5 * (count - 1))
    con.execute(
        "INSERT INTO devices(id,name,hardware,report_interval_s,token_sha256,status,created_by,created_at,last_seen_at,last_seq,last_uptime_s,boot_count) VALUES (?,?,?,?,?,'active','demo:quality',?,?,?,?,1)",
        (
            "demo-tsim-01",
            "Demo battery test (fictitious)",
            "T-SIM7672G-S3 · LiPo 2600 mAh",
            300,
            token_digest(secrets.token_urlsafe(32)),
            (start - timedelta(minutes=10)).isoformat(timespec="microseconds"),
            end.isoformat(timespec="microseconds"),
            count,
            (count - 1) * 300 + 25,
        ),
    )
    rows = []
    for i in range(count):
        f = i / (count - 1)
        # Plateau followed by the usual LiPo knee near the end of discharge.
        volts = 4.17 - 0.38 * f - 0.42 * max(0.0, f - 0.85) / 0.15
        ts = start + timedelta(minutes=5 * i)
        rows.append(
            (
                "demo-tsim-01",
                1,
                ts.isoformat(timespec="microseconds"),
                i + 1,
                i * 300 + 25,
                round(volts * 1000),
                round(volts * 1000) + 4,
                22 + (i % 4),
            )
        )
    con.executemany(
        "INSERT INTO telemetry(device_id,boot,received_at,seq,uptime_s,bat_mv,modem_mv,csq) VALUES (?,?,?,?,?,?,?,?)",
        rows,
    )
