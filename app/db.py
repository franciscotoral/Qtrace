"""SQLite schema and demo seed for the civil infrastructure quality traceability demo.

All project data here is FICTITIOUS demo data. Element codes, drawing
references and permit values are invented for demonstration purposes.
"""

import os
import sqlite3
from datetime import date, datetime, timedelta

DB_PATH = os.environ.get(
    "QMS_DB", os.path.join(os.path.dirname(__file__), "..", "data", "qms.sqlite")
)

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS requirements (
  id INTEGER PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('Contract','Design','Permit','Standard')),
  reference TEXT NOT NULL,
  title TEXT NOT NULL,
  text TEXT NOT NULL,
  owner TEXT NOT NULL,
  verification TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS itps (
  id INTEGER PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  title TEXT NOT NULL,
  title_sv TEXT NOT NULL,
  revision TEXT NOT NULL,
  applies_to TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS itp_items (
  id INTEGER PRIMARY KEY,
  itp_id INTEGER NOT NULL REFERENCES itps(id),
  seq INTEGER NOT NULL,
  activity TEXT NOT NULL,
  activity_sv TEXT NOT NULL,
  check_text TEXT NOT NULL,
  criteria TEXT NOT NULL,
  point_type TEXT NOT NULL CHECK (point_type IN ('H','W','R')),
  requirement_id INTEGER REFERENCES requirements(id),
  evidence TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS elements (
  id INTEGER PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  type TEXT NOT NULL,
  package TEXT NOT NULL,
  chainage TEXT NOT NULL,
  itp_id INTEGER NOT NULL REFERENCES itps(id)
);

CREATE TABLE IF NOT EXISTS inspections (
  id INTEGER PRIMARY KEY,
  element_id INTEGER NOT NULL REFERENCES elements(id),
  itp_item_id INTEGER NOT NULL REFERENCES itp_items(id),
  inspected_at TEXT NOT NULL,
  inspector TEXT NOT NULL,
  result TEXT NOT NULL CHECK (result IN ('pass','fail')),
  notes TEXT NOT NULL DEFAULT '',
  photo TEXT
);

CREATE TABLE IF NOT EXISTS ncrs (
  id INTEGER PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  element_id INTEGER REFERENCES elements(id),
  inspection_id INTEGER REFERENCES inspections(id),
  itp_item_id INTEGER REFERENCES itp_items(id),
  requirement_id INTEGER REFERENCES requirements(id),
  source TEXT NOT NULL CHECK (source IN ('inspection','rig_data','audit')),
  severity TEXT NOT NULL CHECK (severity IN ('minor','major')),
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('open','contained','dispositioned','action','closed')),
  containment TEXT,
  disposition TEXT,
  disposition_note TEXT,
  disposition_by TEXT,
  root_cause_cat TEXT,
  root_cause TEXT,
  correction TEXT,
  corrective_action TEXT,
  verification TEXT,
  raised_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  due_date TEXT NOT NULL,
  closed_at TEXT
);

CREATE TABLE IF NOT EXISTS kc_columns (
  id INTEGER PRIMARY KEY,
  element_id INTEGER NOT NULL REFERENCES elements(id),
  column_no TEXT NOT NULL,
  installed_on TEXT NOT NULL,
  design_depth REAL NOT NULL,
  depth REAL NOT NULL,
  design_binder REAL NOT NULL,
  binder REAL NOT NULL,
  ok INTEGER NOT NULL,
  ncr_id INTEGER REFERENCES ncrs(id),
  UNIQUE (element_id, column_no)
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  actor TEXT NOT NULL,
  entity TEXT NOT NULL,
  entity_id INTEGER,
  action TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT ''
);
"""

# Synthetic role identities; none represent real people or approvals.
USERS = {
    "inspector": {
        "name": "Demo Inspector",
        "role": "Site inspector",
        "role_sv": "Kontrollant",
    },
    "quality": {
        "name": "Demo Quality Reviewer",
        "role": "Quality Officer",
        "role_sv": "Kvalitetsansvarig",
    },
    "engineer": {
        "name": "Demo Design Reviewer",
        "role": "Design engineer",
        "role_sv": "Konstruktör",
    },
}

DISPOSITION_LABELS = {
    "rework": "Rework to drawing",
    "repair": "Repair per approved method",
    "use_as_is": "Use as is (justified)",
    "reject": "Reject / replace",
    "other": "Other",
}

# Tolerances used by the rig-data check (demo values, normally from the approved design)
KC_DEPTH_TOL_M = 0.20  # column may be at most 0.20 m shorter than design depth
KC_BINDER_MIN_RATIO = 0.95  # binder content at least 95 % of design


def connect():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 5000")
    return con


def reset(con):
    cur = con.cursor()
    for t in [
        "telemetry",
        "devices",
        "monitoring_rules",
        "handovers",
        "evidence",
        "imports",
        "design_columns",
        "design_revisions",
        "events",
        "kc_columns",
        "ncrs",
        "inspections",
        "elements",
        "itp_items",
        "itps",
        "requirements",
    ]:
        cur.execute(f"DROP TABLE IF EXISTS {t}")
    cur.executescript(SCHEMA)
    seed(con)
    con.execute("PRAGMA user_version = 0")
    con.commit()


def ensure(con):
    con.executescript(SCHEMA)
    n = con.execute("SELECT COUNT(*) FROM requirements").fetchone()[0]
    if n == 0 and os.getenv("QMS_MODE") == "demo":
        seed(con)
        con.commit()


def _dt(d: date, hour=9, minute=0):
    return datetime(d.year, d.month, d.day, hour, minute).isoformat(timespec="minutes")


def seed(con):
    today = date.today()
    D = lambda days: today - timedelta(days=days)  # noqa: E731
    cur = con.cursor()

    reqs = [
        (
            "R-001",
            "Contract",
            "Contract annex – Quality management",
            "Project quality plan",
            "A project quality plan shall be approved by the client before construction starts and kept up to date.",
            "Quality",
            "Document review",
        ),
        (
            "R-002",
            "Design",
            "Drawing DEMO-BR07-K-1201 rev C (demo)",
            "Concrete cover, foundations",
            "Nominal cover to reinforcement 50 mm, permitted deviation −10/+15 mm (EN 13670), in bridge 07 pier foundations.",
            "Design",
            "Inspection before pour",
        ),
        (
            "R-003",
            "Design",
            "Technical specification DEMO-TS-05 (demo)",
            "Concrete class and exposure",
            "Concrete C35/45, exposure XC4/XF4, air-entrained, max w/c 0.45.",
            "Design",
            "Delivery notes + fresh/hardened tests",
        ),
        (
            "R-004",
            "Standard",
            "EN 13670",
            "Curing of concrete",
            "Curing class and duration per EN 13670 and the specification; temperature records in cold weather.",
            "Construction",
            "Curing records",
        ),
        (
            "R-005",
            "Design",
            "Piling specification DEMO-PS-02 (demo)",
            "Pile toe level and inclination",
            "Pile toe at or below design level; inclination deviation ≤ 1:50.",
            "Geotechnical",
            "Piling logs",
        ),
        (
            "R-006",
            "Design",
            "Ground improvement design DEMO-GI-11 (demo)",
            "Lime-cement columns",
            "Column depth ≥ design depth − 0.20 m; binder ≥ 95 % of design content (28 kg/m); strength verified by penetration tests.",
            "Geotechnical",
            "Rig data review + field tests",
        ),
        (
            "R-007",
            "Permit",
            "Illustrative water permit – Tunnel Alpha (synthetic example)",
            "Groundwater inflow",
            "Measured inflow per 100 m tunnel shall not exceed the permit limit; monitoring per control programme.",
            "Environment",
            "Inflow measurement",
        ),
        (
            "R-008",
            "Standard",
            "EN 1090-2",
            "Steel execution class",
            "Steel components for bridges executed to EXC3 with certified factory production control.",
            "Supply chain",
            "Certificate + workshop audit",
        ),
        (
            "R-009",
            "Contract",
            "Contract annex – Documentation",
            "As-built documentation",
            "Each element handed over with a complete quality file.",
            "Quality",
            "Dossier completeness check",
        ),
        (
            "R-010",
            "Design",
            "Tunnel design DEMO-TU-08 (demo)",
            "Waterproofing and drainage",
            "Membrane and drainage inspected and accepted before covering with shotcrete or lining.",
            "Design",
            "Hold point inspection",
        ),
        (
            "R-011",
            "Design",
            "Reinforcement drawing DEMO-BR07-K-1202 rev B (demo)",
            "Reinforcement layout and bar sizes",
            "Bar diameters, positions and laps per reinforcement drawing and bar schedule; position deviations within EN 13670 limits.",
            "Design",
            "Inspection before pour",
        ),
    ]
    cur.executemany(
        "INSERT INTO requirements (code,source,reference,title,text,owner,verification) VALUES (?,?,?,?,?,?,?)",
        reqs,
    )
    rid = {r["code"]: r["id"] for r in con.execute("SELECT id, code FROM requirements")}

    itps = [
        ("ITP-FND-01", "Foundation works", "Grundläggning", "B", "foundation"),
        ("ITP-KC-01", "Lime-cement columns", "Kalkcementpelare", "A", "kc_area"),
        (
            "ITP-TUN-01",
            "Rock tunnel section",
            "Bergtunnel, sektion",
            "A",
            "tunnel_section",
        ),
    ]
    cur.executemany(
        "INSERT INTO itps (code,title,title_sv,revision,applies_to) VALUES (?,?,?,?,?)",
        itps,
    )
    iid = {r["code"]: r["id"] for r in con.execute("SELECT id, code FROM itps")}

    items = {
        "ITP-FND-01": [
            (
                "Material approval",
                "Materialgodkännande",
                "Concrete mix, reinforcement and certificates approved",
                "Approved per spec",
                "R",
                "R-003",
                "Material approval record",
            ),
            (
                "Setting out",
                "Utsättning",
                "Position and levels vs approved drawings",
                "±10 mm",
                "W",
                None,
                "Survey report",
            ),
            (
                "Piling records",
                "Pålningsprotokoll",
                "Toe level, inclination, integrity",
                "Per piling spec",
                "H",
                "R-005",
                "Piling logs",
            ),
            (
                "Reinforcement inspection",
                "Armeringskontroll",
                "Bar sizes, spacing, cover",
                "Cover 50 −10/+15 mm",
                "H",
                "R-002",
                "Reinforcement checklist + photos",
            ),
            (
                "Pre-pour check",
                "Kontroll före gjutning",
                "Formwork, embedded items, cleanliness",
                "Checklist complete",
                "H",
                "R-002",
                "Signed pre-pour checklist",
            ),
            (
                "Concreting",
                "Gjutning",
                "Delivery notes, consistence, air content, samples",
                "Per spec",
                "W",
                "R-003",
                "Delivery notes + test results",
            ),
            (
                "Curing and stripping",
                "Härdning och formrivning",
                "Curing duration, temperature, strength before stripping",
                "EN 13670",
                "R",
                "R-004",
                "Curing / temperature records",
            ),
            (
                "Release and as-built",
                "Frisläppning och relationshandling",
                "Quality file complete and accepted",
                "All records present",
                "H",
                "R-009",
                "Element dossier",
            ),
        ],
        "ITP-KC-01": [
            (
                "Trial columns and mix",
                "Provpelare och recept",
                "Mix and strength verified on trial columns",
                "Per design",
                "H",
                "R-006",
                "Trial column report",
            ),
            (
                "Rig calibration",
                "Kalibrering av maskin",
                "Binder feed and depth sensors calibrated",
                "Calibration certificate",
                "W",
                None,
                "Calibration record",
            ),
            (
                "Production data review",
                "Granskning av produktionsdata",
                "Depth and binder per column vs tolerance",
                "Depth ≥ design −0.20 m; binder ≥ 95 %",
                "R",
                "R-006",
                "Rig data + review log",
            ),
            (
                "Column penetration tests",
                "Pelarsondering",
                "Strength in field at design frequency",
                "Per design",
                "H",
                "R-006",
                "Test report",
            ),
            (
                "Settlement monitoring baseline",
                "Sättningsmätning, nollmätning",
                "Baseline readings before loading",
                "Readings recorded",
                "R",
                None,
                "Monitoring report",
            ),
            (
                "Release for embankment",
                "Frisläppning för bank",
                "Quality file complete and accepted",
                "All records present",
                "H",
                "R-009",
                "Area dossier",
            ),
        ],
        "ITP-TUN-01": [
            (
                "Pre-grouting records",
                "Förinjektering, protokoll",
                "Holes, grout mix, pressures, volumes, stop criteria per round",
                "Per grouting design",
                "R",
                "R-007",
                "Grouting logs",
            ),
            (
                "Inflow measurement",
                "Inläckagemätning",
                "Inflow per 100 m vs permit limit",
                "≤ permit limit",
                "H",
                "R-007",
                "Inflow measurement report",
            ),
            (
                "Rock bolts",
                "Bergbultar",
                "Installation and pull-out tests",
                "Per design",
                "W",
                None,
                "Pull-out test records",
            ),
            (
                "Shotcrete",
                "Sprutbetong",
                "Thickness and strength (cores)",
                "Per design",
                "W",
                None,
                "Thickness + core results",
            ),
            (
                "Waterproofing and drainage",
                "Tätning och dränering",
                "Membrane and drains before covering",
                "Accepted before cover",
                "H",
                "R-010",
                "Inspection record + photos",
            ),
            (
                "Release",
                "Frisläppning",
                "Quality file complete and accepted",
                "All records present",
                "H",
                "R-009",
                "Section dossier",
            ),
        ],
    }
    item_ids = {}
    for code, rows in items.items():
        for seq, (a, asv, chk, crit, pt, rq, ev) in enumerate(rows, start=1):
            cur.execute(
                "INSERT INTO itp_items (itp_id,seq,activity,activity_sv,check_text,criteria,point_type,requirement_id,evidence) VALUES (?,?,?,?,?,?,?,?,?)",
                (iid[code], seq, a, asv, chk, crit, pt, rid[rq] if rq else None, ev),
            )
            item_ids[(code, seq)] = cur.lastrowid

    elements = [
        (
            "DEMO-BR07-P3",
            "Bridge 07 River Crossing – pier P3 foundation",
            "foundation",
            "Bridges",
            "km 18+420",
            "ITP-FND-01",
        ),
        (
            "DEMO-BR07-P4",
            "Bridge 07 River Crossing – pier P4 foundation",
            "foundation",
            "Bridges",
            "km 18+455",
            "ITP-FND-01",
        ),
        (
            "DEMO-BR03-A1",
            "Bridge 03 – abutment A1 foundation",
            "foundation",
            "Bridges",
            "km 6+110",
            "ITP-FND-01",
        ),
        (
            "KC-H2",
            "Sector H – embankment area H2, lime-cement columns",
            "kc_area",
            "Earthworks & ground improvement",
            "km 4+200 – 4+380",
            "ITP-KC-01",
        ),
        (
            "DEMO-TUN-S04",
            "Tunnel Alpha – section 04",
            "tunnel_section",
            "Tunnels",
            "km 11+300 – 11+400",
            "ITP-TUN-01",
        ),
    ]
    for c, n, t, p, ch, itp in elements:
        cur.execute(
            "INSERT INTO elements (code,name,type,package,chainage,itp_id) VALUES (?,?,?,?,?,?)",
            (c, n, t, p, ch, iid[itp]),
        )
    eid = {r["code"]: r["id"] for r in con.execute("SELECT id, code FROM elements")}

    INSP = USERS["inspector"]["name"]
    QUAL = USERS["quality"]["name"]
    ENG = USERS["engineer"]["name"]

    def insp(el, itp, seq, days, result="pass", notes="", who=INSP, hour=9):
        cur.execute(
            "INSERT INTO inspections (element_id,itp_item_id,inspected_at,inspector,result,notes) VALUES (?,?,?,?,?,?)",
            (eid[el], item_ids[(itp, seq)], _dt(D(days), hour), who, result, notes),
        )
        return cur.lastrowid

    ncr_no = [0]

    def ncr(
        el,
        source,
        severity,
        title,
        desc,
        req,
        created_days,
        due_days,
        status,
        raised=QUAL,
        inspection_id=None,
        item=None,
        closed_days=None,
        **f,
    ):
        ncr_no[0] += 1
        code = f"NCR-{ncr_no[0]:04d}"
        cur.execute(
            """INSERT INTO ncrs (code,element_id,inspection_id,itp_item_id,requirement_id,source,severity,title,description,status,
               containment,disposition,disposition_note,disposition_by,root_cause_cat,root_cause,correction,corrective_action,verification,
               raised_by,created_at,due_date,closed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                code,
                eid[el] if el else None,
                inspection_id,
                item_ids[item] if item else None,
                rid[req] if req else None,
                source,
                severity,
                title,
                desc,
                status,
                f.get("containment"),
                f.get("disposition"),
                f.get("disposition_note"),
                f.get("disposition_by"),
                f.get("root_cause_cat"),
                f.get("root_cause"),
                f.get("correction"),
                f.get("corrective_action"),
                f.get("verification"),
                raised,
                _dt(D(created_days), 14),
                (
                    today - timedelta(days=created_days) + timedelta(days=due_days)
                ).isoformat(),
                _dt(D(closed_days), 16) if closed_days is not None else None,
            ),
        )
        nid = cur.lastrowid
        _seed_ncr_history(cur, nid, code, status, raised, created_days, closed_days, f)
        return nid

    def _seed_ncr_history(cur, nid, code, status, raised, created_days, closed_days, f):
        """Synthetic lifecycle events so each seeded NCR shows a traceable history."""
        steps = ["open", "contained", "dispositioned", "action", "closed"]
        reached = steps[: steps.index(status) + 1]
        start = datetime.combine(D(created_days), datetime.min.time()).replace(hour=14)
        if closed_days is not None:
            end = datetime.combine(D(closed_days), datetime.min.time()).replace(hour=16)
        else:
            # open items: spread the steps taken so far over the elapsed time
            end = start + (datetime.now() - start) * 0.7
        span = end - start
        disp = DISPOSITION_LABELS.get(f.get("disposition") or "", f.get("disposition") or "")
        who = {
            "open": raised,
            "contained": raised,
            "dispositioned": f.get("disposition_by") or ENG,
            "action": QUAL,
            "closed": QUAL,
        }
        text = {
            "open": "NCR raised",
            "contained": "Containment recorded",
            "dispositioned": f"Disposition approved: {disp}",
            "action": "Correction, root cause and corrective action recorded",
            "closed": "Effectiveness verified and NCR closed",
        }
        last = max(len(reached) - 1, 1)
        for i, s in enumerate(reached):
            ts = start + span * (i / last) if i else start
            # keep synthetic steps within site working hours
            if i and i < len(reached) - 1 or (i and closed_days is None):
                ts = ts.replace(hour=min(max(ts.hour, 8), 17), minute=0 if ts.minute < 30 else 30)
            cur.execute(
                "INSERT INTO events (ts,actor,entity,entity_id,action,detail) VALUES (?,?,?,?,?,?)",
                (
                    ts.isoformat(timespec="minutes"),
                    who[s],
                    "ncr",
                    nid,
                    "raised" if s == "open" else s,
                    f"{code}: {text[s]}",
                ),
            )

    closed_kw = dict(
        containment="Work stopped and area marked; no further activity until disposition.",
        disposition="rework",
        disposition_note="Rework per approved method.",
        disposition_by=ENG,
        correction="Corrected and re-inspected.",
        verification="Re-inspection passed; records filed.",
    )

    # Closure details specific to each historical NCR (overrides closed_kw)
    hist_detail = {
        "Subcontractor ITP not approved before start": dict(
            containment="Formwork activity stopped until the ITP was reviewed.",
            disposition="use_as_is",
            disposition_note="Work already done inspected against the ITP once approved; no defects found.",
            correction="ITP rev A approved; completed formwork inspected and accepted.",
            verification="Next 2 subcontractor start-ups checked: ITP approved before start.",
        ),
        "Survey control point not verified": dict(
            containment="Setting-out paused; control point re-surveyed.",
            disposition="use_as_is",
            disposition_note="Control point verified within ±3 mm; setting-out remains valid.",
            correction="Control point verified and recorded in survey log.",
            verification="Weekly control-point checks recorded for 4 consecutive weeks.",
        ),
        "Superseded drawing in use on site": dict(
            containment="Rev B copies removed from site; work done since rev C issue identified.",
            disposition="use_as_is",
            disposition_note="Rev B and rev C compared: no change affecting work already built.",
            correction="All paper copies withdrawn; site teams informed of rev C.",
            verification="3 weekly cabin checks with no superseded drawings found.",
        ),
        "Grouting log incomplete for round 37": dict(
            containment="Round 38 held until log format confirmed with operator.",
            disposition="use_as_is",
            disposition_note="Stop pressures recovered from rig data; grouting met design criteria.",
            correction="Log for round 37 completed from rig data and signed.",
            verification="Logs for rounds 38–45 complete on first review.",
        ),
        "Binder sensor drift on rig 2": dict(
            containment="Rig 2 stopped; columns since last calibration flagged for review.",
            disposition="use_as_is",
            disposition_note="Corrected binder values ≥ 95 % of design; penetration tests confirm strength.",
            correction="Rig 2 recalibrated; affected column records corrected.",
            verification="Weekly calibration checks within ±2 % for 3 weeks.",
        ),
        "Concrete supplier certificate expired": dict(
            containment="Deliveries from supplier suspended; concrete already placed identified and quarantined pending assessment.",
            disposition="use_as_is",
            disposition_note="Certification body confirmed continuous certification; delivered batches assessed against R-003 using delivery notes and strength test results.",
            correction="Renewed certificate obtained and filed; affected deliveries linked to test results.",
            verification="Next 3 deliveries checked against a valid certificate; no recurrence.",
        ),
    }

    # Historical NCRs (closed) to give the dashboard a realistic history
    hist = [
        (
            None,
            "audit",
            "minor",
            "Subcontractor ITP not approved before start",
            "Formwork subcontractor started without approved ITP rev.",
            "R-001",
            54,
            14,
            47,
            "Procedure",
            "ITP approval step not in subcontract start-up checklist",
            "Added ITP approval to start-up checklist",
        ),
        (
            "DEMO-BR03-A1",
            "inspection",
            "minor",
            "Survey control point not verified",
            "Setting-out started from unverified control point.",
            None,
            49,
            7,
            45,
            "Procedure",
            "Control point verification not scheduled",
            "Weekly control-point check added to survey plan",
        ),
        (
            None,
            "audit",
            "major",
            "Superseded drawing in use on site",
            "Rev B of DEMO-BR07-K-1201 found in site cabin; rev C current.",
            "R-002",
            42,
            7,
            38,
            "Document control",
            "Paper copies not withdrawn on revision",
            "Site drawings only via document system; weekly cabin check",
        ),
        (
            "DEMO-TUN-S04",
            "inspection",
            "minor",
            "Grouting log incomplete for round 37",
            "Stop pressure not recorded for 4 holes.",
            "R-007",
            35,
            10,
            29,
            "Competence",
            "New rig operator not briefed on log format",
            "Briefing added to operator onboarding",
        ),
        (
            "KC-H2",
            "rig_data",
            "minor",
            "Binder sensor drift on rig 2",
            "Binder readings 6 % low vs calibration check.",
            "R-006",
            28,
            7,
            24,
            "Equipment",
            "Sensor drift between calibrations",
            "Calibration interval reduced to weekly",
        ),
        (
            None,
            "audit",
            "minor",
            "Concrete supplier certificate expired",
            "Production control certificate expired 3 days before delivery.",
            "R-003",
            21,
            10,
            16,
            "Supplier",
            "No expiry tracking for supplier certificates",
            "Certificate expiry alerts in supplier register, 30 days before expiry",
        ),
    ]
    for el, src, sev, t, d, rq, cd, due, cl, cat, rc, ca in hist:
        ncr(
            el,
            src,
            sev,
            t,
            d,
            rq,
            cd,
            due,
            "closed",
            closed_days=cl,
            root_cause_cat=cat,
            root_cause=rc,
            corrective_action=ca,
            **{**closed_kw, **hist_detail.get(t, {})},
        )

    # ---- Element P3: almost ready for handover; cover NCR found and closed ----
    insp(
        "DEMO-BR07-P3",
        "ITP-FND-01",
        1,
        40,
        notes="C35/45 XC4/XF4 mix approved; rebar 3.1 certificates OK.",
        who=QUAL,
    )
    insp("DEMO-BR07-P3", "ITP-FND-01", 2, 38, notes="Within ±6 mm.")
    insp(
        "DEMO-BR07-P3",
        "ITP-FND-01",
        3,
        33,
        notes="12 piles, toe levels OK, max inclination 1:85.",
    )
    f = insp(
        "DEMO-BR07-P3",
        "ITP-FND-01",
        4,
        26,
        "fail",
        "Cover 33–38 mm along north edge, 6 locations. Spacers 35 mm used instead of 50 mm.",
    )
    ncr(
        "DEMO-BR07-P3",
        "inspection",
        "major",
        "Insufficient concrete cover – P3 north edge",
        "Measured cover 33–38 mm at 6 locations vs required 50 mm −10/+15 mm. Wrong spacer size (35 mm).",
        "R-002",
        26,
        5,
        "closed",
        inspection_id=f,
        item=("ITP-FND-01", 4),
        closed_days=22,
        containment="Pour stopped; hold point kept closed.",
        disposition="rework",
        disposition_note="Replace spacers with 50 mm; re-inspect full perimeter.",
        disposition_by=ENG,
        root_cause_cat="Materials",
        root_cause="Spacer size not specified on bar schedule; 35 mm spacers delivered for slabs used here.",
        correction="Spacers replaced; cover re-measured 50–56 mm.",
        corrective_action="Spacer size added to bar schedules and pre-pour checklist.",
        verification="Re-inspection passed at 100 % of perimeter.",
    )
    insp(
        "DEMO-BR07-P3",
        "ITP-FND-01",
        4,
        23,
        notes="Re-inspection after NCR-0007: cover 50–56 mm.",
    )
    insp(
        "DEMO-BR07-P3",
        "ITP-FND-01",
        5,
        22,
        notes="Formwork, earthing plate and drainage sleeves in place.",
    )
    insp("DEMO-BR07-P3", "ITP-FND-01", 6, 21, notes="38 m³, air 5.2 %, 6 cubes taken.")
    insp(
        "DEMO-BR07-P3",
        "ITP-FND-01",
        7,
        14,
        notes="7-day curing; maturity 72 % fck before stripping.",
        who=QUAL,
    )

    # ---- Element P4: reinforcement failed 2 days ago; NCR waiting for engineer disposition ----
    insp("DEMO-BR07-P4", "ITP-FND-01", 1, 30, notes="Same mix as P3.", who=QUAL)
    insp("DEMO-BR07-P4", "ITP-FND-01", 2, 20, notes="Within ±8 mm.")
    insp(
        "DEMO-BR07-P4",
        "ITP-FND-01",
        3,
        9,
        notes="12 piles; pile 7 toe 0.3 m below design (accepted, deeper).",
    )
    f = insp(
        "DEMO-BR07-P4",
        "ITP-FND-01",
        4,
        2,
        "fail",
        "Starter bars for column displaced ~35 mm towards south; two bars Ø25 instead of Ø32 at corner.",
    )
    ncr(
        "DEMO-BR07-P4",
        "inspection",
        "major",
        "Starter bars displaced and wrong diameter – P4",
        "Column starter bars displaced ~35 mm; 2 bars Ø25 installed where drawing DEMO-BR07-K-1202 rev B shows Ø32.",
        "R-011",
        2,
        5,
        "contained",
        inspection_id=f,
        item=("ITP-FND-01", 4),
        raised=INSP,
        containment="Hold point remains closed; pour postponed; area tagged.",
    )

    # ---- Element A1 ----
    insp("DEMO-BR03-A1", "ITP-FND-01", 1, 12, who=QUAL)
    insp("DEMO-BR03-A1", "ITP-FND-01", 2, 5, notes="Within ±5 mm.")

    # ---- KC-H2 lime-cement columns ----
    insp(
        "KC-H2",
        "ITP-KC-01",
        1,
        31,
        notes="Trial columns TC1–TC4: mix 50/50 lime-cement, 28 kg/m OK.",
        who=QUAL,
    )
    insp("KC-H2", "ITP-KC-01", 2, 29, notes="Rig 1 and rig 2 calibrated.")
    import random

    rnd = random.Random(31)
    for n in range(1, 41):
        dd = 9.0 if n <= 20 else 10.5
        depth = round(dd + rnd.uniform(-0.05, 0.25), 2)
        binder = round(28 * rnd.uniform(0.97, 1.06), 1)
        cur.execute(
            "INSERT INTO kc_columns (element_id,column_no,installed_on,design_depth,depth,design_binder,binder,ok) VALUES (?,?,?,?,?,?,?,1)",
            (
                eid["KC-H2"],
                f"H2-{n:03d}",
                D(6 - n // 10).isoformat(),
                dd,
                depth,
                28.0,
                binder,
            ),
        )

    # ---- Tunnel section ----
    insp("DEMO-TUN-S04", "ITP-TUN-01", 1, 18, notes="Rounds 41–52 logs complete.")
    insp(
        "DEMO-TUN-S04",
        "ITP-TUN-01",
        2,
        10,
        notes="Inflow 2.1 l/min per 100 m, below limit.",
    )
    insp("DEMO-TUN-S04", "ITP-TUN-01", 3, 6, notes="Pull-out tests 12/12 OK.")

    # Open NCRs: one overdue from an audit, one recent minor
    ncr(
        None,
        "audit",
        "minor",
        "Welding coordinator not named for steel railings supplier",
        "Supplier audit: no welding coordinator (EN ISO 14731) appointed for the railing contract, as required by EN 1090-2 for EXC3.",
        "R-008",
        15,
        10,
        "action",
        containment="No deliveries accepted until resolved.",
        disposition="other",
        disposition_note="Supplier to appoint coordinator; existing items to be reviewed.",
        disposition_by=ENG,
        root_cause_cat="Supplier",
        root_cause="Prequalification did not check welding coordination per EN 1090-2 / EN ISO 14731.",
        correction="Coordinator appointment requested from supplier.",
    )
    ncr(
        "DEMO-TUN-S04",
        "inspection",
        "minor",
        "Shotcrete test panel missing for batch 14",
        "No test panel produced for shotcrete batch 14 (section 04, round 55).",
        None,
        3,
        10,
        "open",
        raised=INSP,
    )

    # Events log
    ev = [
        (
            D(2),
            INSP,
            "inspection",
            "Failed hold point 'Reinforcement inspection' on DEMO-BR07-P4 → NCR raised",
        ),
        (D(5), INSP, "inspection", "Setting out passed on DEMO-BR03-A1"),
        (D(6), INSP, "inspection", "Rock bolts passed on DEMO-TUN-S04"),
    ]
    for d0, actor, ent, txt in ev:
        cur.execute(
            "INSERT INTO events (ts,actor,entity,action,detail) VALUES (?,?,?,?,?)",
            (_dt(d0, 15), actor, ent, "seed", txt),
        )
