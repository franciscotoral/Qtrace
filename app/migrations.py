"""Additive, versioned migrations. Existing records never receive invented evidence."""

from datetime import datetime, timezone

VERSION = 4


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
    con.commit()
