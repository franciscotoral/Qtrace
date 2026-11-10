"""QTrace – quality traceability demo (FastAPI + SQLite).

Run locally:  uvicorn app.main:app --reload
"""

import html
import math
import mimetypes
import os
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    UploadFile,
    Query,
)
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from . import db
from .audit import log, now_iso
from .controls import router as controls_router
from .dependencies import get_con
from .files import read_bounded, validate_file, store_evidence, require_evidence
from .migrations import migrate, VERSION
from .middleware import Guard
from .quality import (
    rows,
    next_ncr_code,
    element_state,
    first_time_pass,
    all_element_states,
)
from .rig import import_csv
from .registers import router as registers_router
from .telemetry import router as telemetry_router
from .security import (
    get_user,
    require_role,
    demo_mode,
    validate_config,
    router as auth_router,
)

BASE = os.path.dirname(__file__)
# Browsers expect the web app manifest with its registered media type.
mimetypes.add_type("application/manifest+json", ".webmanifest")
UPLOAD_DIR = os.environ.get("QMS_UPLOADS", os.path.join(BASE, "..", "data", "uploads"))
RESET_TOKEN = os.environ.get("DEMO_RESET_TOKEN", "")
MAX_PHOTO_BYTES = 8 * 1024 * 1024
ALLOWED_PHOTO = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}

os.makedirs(UPLOAD_DIR, exist_ok=True)


@asynccontextmanager
async def lifespan(_app):
    validate_config()
    con = db.connect()
    if os.environ.get("RESET_ON_START") == "1" and demo_mode():
        db.reset(con)
    else:
        db.ensure(con)
    migrate(con, demo=demo_mode())
    con.close()
    yield


app = FastAPI(
    title="QTrace demo", docs_url="/api/docs", redoc_url=None, lifespan=lifespan
)


def _json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


@app.exception_handler(RequestValidationError)
async def validation_error(_request, exc):
    # Rejected NaN/Infinity inputs must produce a 422, not a serialization failure.
    return JSONResponse(
        status_code=422,
        content={"detail": _json_safe(jsonable_encoder(exc.errors()))},
    )


app.add_middleware(Guard)
app.include_router(auth_router)
app.include_router(controls_router)
app.include_router(registers_router)
app.include_router(telemetry_router)


# ---------------------------------------------------------------- API
@app.get("/api/meta")
def meta():
    return {
        "users": db.USERS,
        "today": date.today().isoformat(),
        "mode": "demo" if demo_mode() else "authenticated",
        "reset_enabled": demo_mode() and os.getenv("QMS_ALLOW_RESET") == "1",
        "kc_tolerances": {
            "depth_m": db.KC_DEPTH_TOL_M,
            "binder_ratio": db.KC_BINDER_MIN_RATIO,
        },
    }


@app.get("/api/dashboard")
def dashboard(con=Depends(get_con, scope="function")):
    today = date.today()
    ncrs = rows(con.execute("SELECT * FROM ncrs"))
    open_n = [n for n in ncrs if n["status"] != "closed"]
    overdue = [n for n in open_n if n["due_date"] < today.isoformat()]
    closed = [n for n in ncrs if n["closed_at"]]
    days = [
        (
            datetime.fromisoformat(n["closed_at"]).replace(tzinfo=None)
            - datetime.fromisoformat(n["created_at"]).replace(tzinfo=None)
        ).total_seconds()
        / 86400
        for n in closed
    ]

    elements = all_element_states(con)
    hold_waiting = []
    for e in elements:
        for it in e["items"]:
            if it["point_type"] == "H" and it["state"] in (
                "pending",
                "reinspect",
                "awaiting_disposition",
                "awaiting_action",
            ):
                hold_waiting.append(
                    {
                        "element": e["code"],
                        "element_id": e["id"],
                        "activity": it["activity"],
                        "state": it["state"],
                    }
                )

    since30 = (today - timedelta(days=30)).isoformat()
    insp7 = con.execute(
        "SELECT COUNT(*) FROM inspections WHERE inspected_at >= ?",
        ((today - timedelta(days=7)).isoformat(),),
    ).fetchone()[0]
    ftp = first_time_pass(con, since30)

    kc = con.execute("SELECT COUNT(*) AS n, SUM(ok) AS ok FROM kc_columns").fetchone()

    weeks = []
    monday = today - timedelta(days=today.weekday())
    for w in range(7, -1, -1):
        start = monday - timedelta(weeks=w)
        end = start + timedelta(days=7)
        s, e = start.isoformat(), end.isoformat()
        weeks.append(
            {
                "week": f"W{start.isocalendar()[1]:02d}",
                "raised": sum(1 for n in ncrs if s <= n["created_at"][:10] < e),
                "closed": sum(
                    1 for n in ncrs if n["closed_at"] and s <= n["closed_at"][:10] < e
                ),
            }
        )

    events = rows(con.execute("SELECT * FROM events ORDER BY ts DESC, id DESC LIMIT 8"))
    return {
        "kpi": {
            "open_ncrs": len(open_n),
            "major_open": sum(1 for n in open_n if n["severity"] == "major"),
            "overdue": len(overdue),
            "avg_close_days": round(sum(days) / len(days), 1) if days else None,
            "hold_waiting": len(hold_waiting),
            "inspections_7d": insp7,
            "first_time_pass_pct": ftp,
            "handover_ready": sum(1 for e in elements if e["handover_ready"]),
            "elements": len(elements),
            "avg_completeness": round(
                sum(e["completeness"] for e in elements) / len(elements)
            )
            if elements
            else 0,
            "kc_total": kc["n"] or 0,
            "kc_ok_pct": round(100 * (kc["ok"] or 0) / kc["n"], 1) if kc["n"] else None,
        },
        "by_status": dict(Counter(n["status"] for n in ncrs)),
        "by_source": dict(Counter(n["source"] for n in ncrs)),
        "by_cause": dict(
            Counter(n["root_cause_cat"] for n in ncrs if n["root_cause_cat"])
        ),
        "weeks": weeks,
        "overdue": [
            {
                "id": n["id"],
                "code": n["code"],
                "title": n["title"],
                "due_date": n["due_date"],
                "status": n["status"],
            }
            for n in overdue
        ],
        "hold_waiting": hold_waiting,
        "elements": [
            {
                k: e[k]
                for k in (
                    "id",
                    "code",
                    "name",
                    "package",
                    "completeness",
                    "open_ncrs",
                    "handover_ready",
                )
            }
            for e in elements
        ],
        "events": events,
    }


@app.get("/api/requirements")
def requirements(
    response: Response,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    con=Depends(get_con, scope="function"),
):
    reqs = rows(
        con.execute(
            "SELECT * FROM requirements ORDER BY code LIMIT ? OFFSET ?",
            (limit + 1, offset),
        )
    )
    if len(reqs) > limit:
        response.headers["X-Next-Offset"] = str(offset + limit)
        reqs = reqs[:limit]
    for r in reqs:
        r["itp_items"] = con.execute(
            "SELECT COUNT(*) FROM itp_items WHERE requirement_id = ?", (r["id"],)
        ).fetchone()[0]
        r["open_ncrs"] = con.execute(
            "SELECT COUNT(*) FROM ncrs WHERE requirement_id = ? AND status != 'closed'",
            (r["id"],),
        ).fetchone()[0]
        r["ncrs"] = con.execute(
            "SELECT COUNT(*) FROM ncrs WHERE requirement_id = ?", (r["id"],)
        ).fetchone()[0]
    return reqs


@app.get("/api/requirements/{rid}/trace")
def trace(rid: int, con=Depends(get_con, scope="function")):
    r = con.execute("SELECT * FROM requirements WHERE id = ?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "Requirement not found")
    items = rows(
        con.execute(
            "SELECT it.id, it.seq, it.activity, it.point_type, it.itp_id, i.code AS itp_code FROM itp_items it "
            "JOIN itps i ON i.id = it.itp_id WHERE it.requirement_id = ? ORDER BY i.code, it.seq",
            (rid,),
        )
    )
    checks = []
    for it in items:
        for e in con.execute(
            "SELECT id FROM elements WHERE itp_id = ?", (it["itp_id"],)
        ):
            st = element_state(con, e["id"])
            row = next(x for x in st["items"] if x["id"] == it["id"])
            last = row["inspections"][-1] if row["inspections"] else None
            checks.append(
                {
                    "element_id": st["id"],
                    "element": st["code"],
                    "itp_code": it["itp_code"],
                    "seq": it["seq"],
                    "activity": it["activity"],
                    "point_type": it["point_type"],
                    "state": row["state"],
                    "last": last,
                }
            )
    ncrs = rows(
        con.execute(
            "SELECT n.id, n.code, n.title, n.status, n.severity, e.code AS element FROM ncrs n "
            "LEFT JOIN elements e ON e.id = n.element_id WHERE n.requirement_id = ? ORDER BY n.id",
            (rid,),
        )
    )
    return {"requirement": dict(r), "checks": checks, "ncrs": ncrs}


@app.get("/api/elements")
def elements(
    response: Response,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    con=Depends(get_con, scope="function"),
):
    out = []
    records = con.execute(
        "SELECT id FROM elements ORDER BY id LIMIT ? OFFSET ?", (limit + 1, offset)
    ).fetchall()
    if len(records) > limit:
        response.headers["X-Next-Offset"] = str(offset + limit)
    for r in records[:limit]:
        e = element_state(con, r["id"])
        e.pop("items")
        out.append(e)
    return out


@app.get("/api/elements/{eid}")
def element(eid: int, con=Depends(get_con, scope="function")):
    e = element_state(con, eid)
    if e["type"] == "kc_area":
        e["kc"] = rows(
            con.execute(
                "SELECT * FROM kc_columns WHERE element_id = ? ORDER BY column_no",
                (eid,),
            )
        )
    return e


@app.post("/api/inspections")
def create_inspection(
    element_id: int = Form(...),
    itp_item_id: int = Form(...),
    result: str = Form(...),
    notes: str = Form(""),
    evidence_id: str = Form(""),
    photo: UploadFile | None = File(None),
    con=Depends(get_con, scope="function"),
    user=Depends(get_user),
):
    require_role(user, "inspector", "quality")
    if result not in ("pass", "fail") or not notes.strip() or len(notes) > 10000:
        raise HTTPException(
            400, "Select pass/fail and enter notes (1–10,000 characters)"
        )
    st = element_state(con, element_id)
    item = next((i for i in st["items"] if i["id"] == itp_item_id), None)
    if not item:
        raise HTTPException(400, "This activity does not belong to the element")
    if item["state"] not in ("pending", "reinspect"):
        raise HTTPException(
            409, "Inspection unavailable: " + item["state"].replace("_", " ")
        )
    # The final release is a decision based on all preceding records, not another checkbox.
    if result == "pass" and item["seq"] == max(i["seq"] for i in st["items"]):
        if st["open_ncrs"] or any(
            i["state"] != "passed" or not i["evidence_complete"]
            for i in st["items"]
            if i["id"] != itp_item_id
        ):
            raise HTTPException(
                409, "Final release requires all preceding evidence and no open NCRs"
            )
    photo_name = None
    if photo is not None and photo.filename:
        data, mime, name = validate_file(
            read_bounded(photo), photo.filename, photo_only=True
        )
        evidence_id = store_evidence(
            con, data, mime, name, user, element_id, itp_item_id
        )
        photo_name = evidence_id
    if result == "pass" or evidence_id:
        require_evidence(con, evidence_id, element_id, item_id=itp_item_id)
    cur = con.execute(
        "INSERT INTO inspections(element_id,itp_item_id,inspected_at,inspector,result,notes,photo,evidence_id,itp_revision) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            element_id,
            itp_item_id,
            now_iso(),
            user["name"],
            result,
            notes.strip(),
            photo_name,
            evidence_id or None,
            st["itp_rev"],
        ),
    )
    insp_id = cur.lastrowid
    ncr_out = None
    if result == "fail":
        major = item["point_type"] == "H"
        code = next_ncr_code(con)
        cur = con.execute(
            "INSERT INTO ncrs(code,element_id,inspection_id,itp_item_id,requirement_id,source,severity,title,description,status,raised_by,created_at,due_date) VALUES (?,?,?,?,?,'inspection',?,?,?,'open',?,?,?)",
            (
                code,
                element_id,
                insp_id,
                itp_item_id,
                item["requirement_id"],
                "major" if major else "minor",
                f"{item['activity']} failed — {st['code']}",
                notes.strip(),
                user["name"],
                now_iso(),
                (date.today() + timedelta(days=5 if major else 10)).isoformat(),
            ),
        )
        ncr_out = {"id": cur.lastrowid, "code": code}
        log(con, user, "ncr", ncr_out["id"], "raised", code, {"inspection_id": insp_id})
    else:
        con.execute(
            "UPDATE ncrs SET acceptance_inspection_id=?,version=version+1 WHERE element_id=? AND itp_item_id=? AND status='action' AND acceptance_inspection_id IS NULL",
            (insp_id, element_id, itp_item_id),
        )
    log(
        con,
        user,
        "inspection",
        insp_id,
        result,
        f"{item['activity']} on {st['code']}",
        {
            "notes": notes.strip(),
            "evidence_id": evidence_id,
            "itp_revision": st["itp_rev"],
        },
    )
    return {"id": insp_id, "ncr": ncr_out, "element": element_state(con, element_id)}


@app.get("/api/ncrs")
def ncrs(
    response: Response,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    con=Depends(get_con, scope="function"),
):
    records = rows(
        con.execute(
            "SELECT n.*, e.code AS element, r.code AS req_code FROM ncrs n LEFT JOIN elements e ON e.id = n.element_id "
            "LEFT JOIN requirements r ON r.id = n.requirement_id ORDER BY n.id DESC LIMIT ? OFFSET ?",
            (limit + 1, offset),
        )
    )
    if len(records) > limit:
        response.headers["X-Next-Offset"] = str(offset + limit)
    return records[:limit]


@app.get("/api/ncrs/{nid}")
def ncr(nid: int, con=Depends(get_con, scope="function")):
    n = con.execute(
        "SELECT n.*, e.code AS element, e.name AS element_name, r.code AS req_code, r.title AS req_title, r.text AS req_text, "
        "it.activity AS activity FROM ncrs n LEFT JOIN elements e ON e.id = n.element_id "
        "LEFT JOIN requirements r ON r.id = n.requirement_id LEFT JOIN itp_items it ON it.id = n.itp_item_id WHERE n.id = ?",
        (nid,),
    ).fetchone()
    if not n:
        raise HTTPException(404, "NCR not found")
    n = dict(n)
    n["columns"] = rows(
        con.execute(
            "SELECT column_no, depth, design_depth, binder, design_binder FROM kc_columns WHERE ncr_id = ?",
            (nid,),
        )
    )
    n["evidence"] = rows(
        con.execute(
            "SELECT id,name,sha256,created_at FROM evidence WHERE ncr_id=?", (nid,)
        )
    )
    n["history"] = rows(
        con.execute(
            "SELECT * FROM events WHERE entity='ncr' AND entity_id = ? ORDER BY ts, id",
            (nid,),
        )
    )
    return n


class Advance(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=10000)
    expected_version: int = Field(ge=1)
    evidence_id: str | None = None
    release_conditions: str | None = None
    replacement_confirmed: bool = False
    containment: str | None = None
    disposition: str | None = None
    disposition_note: str | None = None
    root_cause_cat: str | None = None
    root_cause: str | None = None
    correction: str | None = None
    corrective_action: str | None = None
    verification: str | None = None


FLOW = {
    "open": ("contained", {"inspector", "quality"}, ["containment"]),
    "contained": (
        "dispositioned",
        {"engineer"},
        ["disposition", "disposition_note", "release_conditions"],
    ),
    "dispositioned": (
        "action",
        {"quality"},
        ["correction", "root_cause_cat", "root_cause", "corrective_action"],
    ),
    "action": ("closed", {"quality"}, ["verification"]),
}
ROLE_LABEL = {
    "inspector": "a site inspector",
    "quality": "the Quality Officer",
    "engineer": "the design engineer",
}
DISPOSITIONS = {"rework", "repair", "use_as_is", "reject", "other"}


@app.post("/api/ncrs/{nid}/advance")
def advance(
    nid: int,
    body: Advance,
    con=Depends(get_con, scope="function"),
    user=Depends(get_user),
):
    n = con.execute("SELECT * FROM ncrs WHERE id = ?", (nid,)).fetchone()
    if not n:
        raise HTTPException(404, "NCR not found")
    if n["version"] != body.expected_version:
        raise HTTPException(409, "This NCR changed; refresh before submitting")
    if n["status"] not in FLOW:
        raise HTTPException(409, "NCR is already closed")
    target, roles, fields = FLOW[n["status"]]
    if user["key"] not in roles:
        who = " or ".join(ROLE_LABEL[r] for r in sorted(roles))
        raise HTTPException(
            403, f"This step must be done by {who}. Switch user in the top bar."
        )
    data = body.model_dump()
    missing = [f for f in fields if not (data.get(f) or "").strip()]
    if missing:
        raise HTTPException(
            400, "Required: " + ", ".join(m.replace("_", " ") for m in missing)
        )
    if target == "dispositioned" and data["disposition"] not in DISPOSITIONS:
        raise HTTPException(400, "Unknown disposition")
    if target in ("action", "closed"):
        require_evidence(con, body.evidence_id, n["element_id"], ncr_id=nid)
    if target == "closed" and n["itp_item_id"]:
        accepted = con.execute(
            "SELECT * FROM inspections WHERE id=? AND element_id=? AND itp_item_id=? AND result='pass'",
            (n["acceptance_inspection_id"], n["element_id"], n["itp_item_id"]),
        ).fetchone()
        latest = con.execute(
            "SELECT id FROM inspections WHERE element_id=? AND itp_item_id=? ORDER BY id DESC LIMIT 1",
            (n["element_id"], n["itp_item_id"]),
        ).fetchone()
        if not accepted or not latest or latest["id"] != accepted["id"]:
            raise HTTPException(
                409,
                "A current successful acceptance inspection is required before closure",
            )
    sets = {f: data[f].strip() for f in fields}
    if (
        target == "action"
        and n["disposition"] == "reject"
        and not body.replacement_confirmed
    ):
        raise HTTPException(
            400, "Rejected work requires a recorded replacement before acceptance"
        )
    if target in ("action", "closed"):
        sets["evidence_id"] = body.evidence_id
    sets["version"] = n["version"] + 1
    if target == "dispositioned":
        sets["disposition_by"] = user["name"]
    if target == "closed":
        sets["closed_at"] = now_iso()
    sets["status"] = target
    con.execute(
        f"UPDATE ncrs SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?",
        (*sets.values(), nid),
    )
    label = {
        "contained": "Containment recorded",
        "dispositioned": f"Disposition approved: {db.DISPOSITION_LABELS.get(data.get('disposition') or '', (data.get('disposition') or '').replace('_', ' '))}",
        "action": "Correction, root cause and corrective action recorded",
        "closed": "Effectiveness verified and NCR closed",
    }[target]
    log(
        con,
        user,
        "ncr",
        nid,
        target,
        f"{n['code']}: {label}",
        {
            "before": dict(n),
            "changes": sets,
            "replacement_confirmed": body.replacement_confirmed,
        },
    )
    return ncr(nid, con)


@app.post("/api/kc/import")
def kc_import(
    element_id: int = Form(...),
    file: UploadFile = File(...),
    con=Depends(get_con, scope="function"),
    user=Depends(get_user),
):
    require_role(user, "quality")
    return import_csv(
        con,
        read_bounded(file, 2 * 1024 * 1024),
        file.filename or "rig.csv",
        element_id,
        user,
    )


@app.get("/api/events")
def events(
    limit: int = 50, before: int | None = None, con=Depends(get_con, scope="function")
):
    if not 1 <= limit <= 200:
        raise HTTPException(400, "Limit must be between 1 and 200")
    return rows(
        con.execute(
            "SELECT * FROM events WHERE (? IS NULL OR id < ?) ORDER BY id DESC LIMIT ?",
            (before, before, limit),
        )
    )


@app.post("/api/demo/reset")
def demo_reset(
    x_reset_token: str = Header(default=""),
    con=Depends(get_con, scope="function"),
    user=Depends(get_user),
):
    require_role(user, "quality")
    if not demo_mode() or os.getenv("QMS_ALLOW_RESET") != "1":
        raise HTTPException(403, "Demo reset is disabled")
    if RESET_TOKEN and x_reset_token != RESET_TOKEN:
        raise HTTPException(403, "Reset token required")
    db.reset(con)
    migrate(con, demo=True)
    log(con, user, "demo", None, "reset", "Demo dataset reset")
    return {"ok": True}


@app.get("/sample/kc_rig_export.csv")
def sample_csv():
    return FileResponse(
        os.path.join(BASE, "..", "sample_data", "kc_rig_export.csv"),
        media_type="text/csv",
        filename="kc_rig_export.csv",
    )


# ---------------------------------------------------------------- dossier (printable)
@app.get("/dossier/{eid}", response_class=HTMLResponse)
def dossier(eid: int, con=Depends(get_con, scope="function")):
    e = element_state(con, eid)
    h = html.escape
    pt = {"H": "Hold", "W": "Witness", "R": "Review"}
    rows_html = []
    for it in e["items"]:
        last = it["inspections"][-1] if it["inspections"] else None
        hist = (
            "<br>".join(
                f'{h(i["inspected_at"].replace("T", " "))} · {h(i["inspector"])} · <b class="{i["result"]}">{i["result"].upper()}</b>'
                + (f" – {h(i['notes'])}" if i["notes"] else "")
                + (
                    f' · <a href="/uploads/{h(i["photo"])}">photo</a>'
                    if i["photo"]
                    else ""
                )
                for i in it["inspections"]
            )
            or '<span class="missing">No record</span>'
        )
        rows_html.append(
            f"<tr><td>{it['seq']}</td><td><b>{h(it['activity'])}</b></td><td>{pt[it['point_type']]}</td>"
            f"<td>{h(it['req_code'] or '–')}</td><td>{h(it['evidence'])}</td><td>{hist}</td>"
            f'<td class="st {"ok" if last and last["result"] == "pass" else "no"}">{"✔" if last and last["result"] == "pass" else "✗"}</td></tr>'
        )
    ncr_rows = (
        "".join(
            f"<tr><td>{h(n['code'])}</td><td>{h(n['title'])}</td><td>{h(n['severity'])}</td><td>{h(n['status'])}</td>"
            f"<td>{h((n['closed_at'] or '').replace('T', ' '))}</td></tr>"
            for n in e["ncrs"]
        )
        or '<tr><td colspan="5">No NCRs</td></tr>'
    )
    status = (
        "Ready for approval"
        if e["handover_ready"]
        else f"Incomplete – {e['passed']}/{e['total']} ITP items released, {e['open_ncrs']} open NCR(s)"
    )
    evidence_rows = "".join(
        f"<li>{h(m['activity'])}: {h(m['required'])}</li>"
        for m in e["missing_evidence"]
    )
    files_html = "".join(
        f'<li><a href="/api/evidence/{h(f["id"])}/file">{h(f["name"])}</a> · SHA-256 {h(f["sha256"])}</li>'
        for f in e["evidence_files"]
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dossier {h(e["code"])}</title>
<style>
body{{font:14px/1.5 system-ui,sans-serif;color:#15201e;margin:32px auto;max-width:1000px;padding:0 16px}}
h1{{font-size:22px;margin:0}} .demo{{background:#fbead6;padding:6px 10px;border-radius:4px;font-size:12px;display:inline-block}}
table{{border-collapse:collapse;width:100%;margin:12px 0 24px}} th,td{{border:1px solid #cfd8d5;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#eef3f1;font-size:12px;text-transform:uppercase;letter-spacing:.04em}} .pass{{color:#1f7a4d}} .fail{{color:#b3261e}}
.st.ok{{color:#1f7a4d;font-weight:700}} .st.no{{color:#b3261e;font-weight:700}} .missing{{color:#8a8a8a}} i{{color:#566562}}
.status{{font-size:16px;font-weight:700;margin:12px 0}} @media print{{.noprint{{display:none}} body{{margin:0}}}}
</style></head><body>
<p class="demo">{("Independent demo · Synthetic seed data · Simulated approvals · No project or company affiliation" if demo_mode() else "QTrace · Controlled quality records")}</p>
<h1>Element quality file</h1>
<p><b>{h(e["code"])}</b> – {h(e["name"])}<br>{h(e["package"])} · {h(e["chainage"])} · {h(e["itp_code"])} rev {h(e["itp_rev"])} ({h(e["itp_title"])})</p>
<p class="status">{h(status)} · {e["completeness"]} %</p>
<p class="noprint"><button id="print">Print / save as PDF</button><script src="/print.js"></script></p>
<h2>Inspection and test records</h2>
<table><tr><th>#</th><th>Activity</th><th>Point</th><th>Req.</th><th>Evidence</th><th>Records</th><th></th></tr>{"".join(rows_html)}</table>
<h2>Evidence register</h2><ul>{files_html or "<li>No evidence uploaded</li>"}</ul><h2>Missing evidence</h2><ul>{evidence_rows or "<li>Complete</li>"}</ul>
<h2>Non-conformities</h2>
<table><tr><th>Code</th><th>Title</th><th>Severity</th><th>Status</th><th>Closed</th></tr>{ncr_rows}</table>
<p style="color:#566562;font-size:12px">Generated {h(now_iso().replace("T", " "))}</p>
</body></html>"""


@app.get("/api/health")
def health(con=Depends(get_con, scope="function")):
    con.execute("SELECT COUNT(*) FROM requirements").fetchone()
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version != VERSION:
        raise HTTPException(503, "Schema migration required")
    return {"status": "ok", "schema_version": version}


@app.get("/uploads/{identifier}")
def photo(identifier: str, con=Depends(get_con, scope="function")):
    record = con.execute(
        "SELECT content,mime FROM evidence WHERE id=?", (identifier,)
    ).fetchone()
    if record:
        return Response(record["content"], media_type=record["mime"])
    # Legacy images remain readable only if referenced by an inspection.
    if (
        not con.execute(
            "SELECT 1 FROM inspections WHERE photo=?", (identifier,)
        ).fetchone()
        or os.path.basename(identifier) != identifier
    ):
        raise HTTPException(404, "Photo not found")
    path = os.path.join(UPLOAD_DIR, identifier)
    if not os.path.isfile(path):
        raise HTTPException(404, "Photo not found")
    return FileResponse(path)


app.mount(
    "/", StaticFiles(directory=os.path.join(BASE, "static"), html=True), name="static"
)
