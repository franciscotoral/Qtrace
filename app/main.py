"""QTrace – quality traceability demo (FastAPI + SQLite).

Run locally:  uvicorn app.main:app --reload
"""
import csv
import html
import io
import os
import uuid
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db

BASE = os.path.dirname(__file__)
UPLOAD_DIR = os.environ.get("QMS_UPLOADS", os.path.join(BASE, "..", "data", "uploads"))
RESET_TOKEN = os.environ.get("DEMO_RESET_TOKEN", "")
MAX_PHOTO_BYTES = 8 * 1024 * 1024
ALLOWED_PHOTO = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}

os.makedirs(UPLOAD_DIR, exist_ok=True)

@asynccontextmanager
async def lifespan(_app):
    con = db.connect()
    if os.environ.get("RESET_ON_START") == "1":
        db.reset(con)
    else:
        db.ensure(con)
    con.close()
    yield


app = FastAPI(title="QTrace demo", docs_url="/api/docs", redoc_url=None, lifespan=lifespan)


def get_con():
    con = db.connect()
    try:
        yield con
    finally:
        con.close()


def get_user(x_demo_user: str = Header(default="quality")):
    key = x_demo_user if x_demo_user in db.USERS else "quality"
    return {"key": key, **db.USERS[key]}


def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def now_iso():
    return datetime.now().isoformat(timespec="minutes")


def log(con, user, entity, entity_id, action, detail):
    con.execute("INSERT INTO events (ts,actor,entity,entity_id,action,detail) VALUES (?,?,?,?,?,?)",
                (now_iso(), user["name"], entity, entity_id, action, detail))


def next_ncr_code(con):
    n = con.execute("SELECT COUNT(*) FROM ncrs").fetchone()[0]
    return f"NCR-{n + 1:04d}"


# ---------------------------------------------------------------- element state
def element_state(con, element_id):
    el = con.execute("SELECT e.*, i.code AS itp_code, i.title AS itp_title, i.title_sv AS itp_title_sv, i.revision AS itp_rev "
                     "FROM elements e JOIN itps i ON i.id = e.itp_id WHERE e.id = ?", (element_id,)).fetchone()
    if not el:
        raise HTTPException(404, "Element not found")
    el = dict(el)
    items = rows(con.execute(
        "SELECT it.*, r.code AS req_code, r.title AS req_title FROM itp_items it "
        "LEFT JOIN requirements r ON r.id = it.requirement_id WHERE it.itp_id = ? ORDER BY it.seq", (el["itp_id"],)))
    insps = rows(con.execute("SELECT * FROM inspections WHERE element_id = ? ORDER BY inspected_at, id", (element_id,)))
    ncrs = rows(con.execute("SELECT id, code, title, status, severity, itp_item_id, inspection_id, due_date, created_at, closed_at "
                            "FROM ncrs WHERE element_id = ? ORDER BY id", (element_id,)))
    ncr_by_insp = {n["inspection_id"]: n for n in ncrs if n["inspection_id"]}

    blocked_by = None
    passed = 0
    next_item = None
    for it in items:
        hist = [i for i in insps if i["itp_item_id"] == it["id"]]
        it["inspections"] = hist
        last = hist[-1] if hist else None
        it["ncr"] = None
        if last and last["result"] == "pass":
            it["state"] = "passed"
            passed += 1
        elif blocked_by is not None:
            it["state"] = "blocked"
            it["blocked_by"] = blocked_by
        elif last and last["result"] == "fail":
            n = ncr_by_insp.get(last["id"])
            it["ncr"] = n
            if n and n["status"] in ("open", "contained"):
                it["state"] = "awaiting_disposition"
            else:
                it["state"] = "reinspect"
        else:
            it["state"] = "pending"
        if it["state"] in ("pending", "reinspect") and next_item is None:
            next_item = it["id"]
        if it["point_type"] == "H" and it["state"] != "passed" and blocked_by is None:
            blocked_by = f'{it["seq"]}. {it["activity"]}'
    open_ncrs = [n for n in ncrs if n["status"] != "closed"]
    el.update(items=items, ncrs=ncrs, next_item=next_item,
              completeness=round(100 * passed / len(items)) if items else 0,
              passed=passed, total=len(items),
              open_ncrs=len(open_ncrs),
              handover_ready=passed == len(items) and not open_ncrs)
    return el


# ---------------------------------------------------------------- API
@app.get("/api/meta")
def meta():
    return {"users": db.USERS, "today": date.today().isoformat(),
            "kc_tolerances": {"depth_m": db.KC_DEPTH_TOL_M, "binder_ratio": db.KC_BINDER_MIN_RATIO}}


@app.get("/api/dashboard")
def dashboard(con=Depends(get_con)):
    today = date.today()
    ncrs = rows(con.execute("SELECT * FROM ncrs"))
    open_n = [n for n in ncrs if n["status"] != "closed"]
    overdue = [n for n in open_n if n["due_date"] < today.isoformat()]
    closed = [n for n in ncrs if n["closed_at"]]
    days = [(datetime.fromisoformat(n["closed_at"]) - datetime.fromisoformat(n["created_at"])).days for n in closed]

    elements = [element_state(con, r["id"]) for r in con.execute("SELECT id FROM elements ORDER BY id")]
    hold_waiting = []
    for e in elements:
        for it in e["items"]:
            if it["point_type"] == "H" and it["state"] in ("pending", "reinspect", "awaiting_disposition"):
                hold_waiting.append({"element": e["code"], "element_id": e["id"], "activity": it["activity"], "state": it["state"]})

    since30 = (today - timedelta(days=30)).isoformat()
    insp30 = rows(con.execute("SELECT result FROM inspections WHERE inspected_at >= ?", (since30,)))
    insp7 = con.execute("SELECT COUNT(*) FROM inspections WHERE inspected_at >= ?", ((today - timedelta(days=7)).isoformat(),)).fetchone()[0]
    ftp = round(100 * sum(1 for i in insp30 if i["result"] == "pass") / len(insp30)) if insp30 else None

    kc = con.execute("SELECT COUNT(*) AS n, SUM(ok) AS ok FROM kc_columns").fetchone()

    weeks = []
    monday = today - timedelta(days=today.weekday())
    for w in range(7, -1, -1):
        start = monday - timedelta(weeks=w)
        end = start + timedelta(days=7)
        s, e = start.isoformat(), end.isoformat()
        weeks.append({
            "week": f"W{start.isocalendar()[1]:02d}",
            "raised": sum(1 for n in ncrs if s <= n["created_at"][:10] < e),
            "closed": sum(1 for n in ncrs if n["closed_at"] and s <= n["closed_at"][:10] < e),
        })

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
            "avg_completeness": round(sum(e["completeness"] for e in elements) / len(elements)) if elements else 0,
            "kc_total": kc["n"] or 0,
            "kc_ok_pct": round(100 * (kc["ok"] or 0) / kc["n"], 1) if kc["n"] else None,
        },
        "by_status": dict(Counter(n["status"] for n in ncrs)),
        "by_source": dict(Counter(n["source"] for n in ncrs)),
        "by_cause": dict(Counter(n["root_cause_cat"] for n in ncrs if n["root_cause_cat"])),
        "weeks": weeks,
        "overdue": [{"id": n["id"], "code": n["code"], "title": n["title"], "due_date": n["due_date"], "status": n["status"]} for n in overdue],
        "hold_waiting": hold_waiting,
        "elements": [{k: e[k] for k in ("id", "code", "name", "package", "completeness", "open_ncrs", "handover_ready")} for e in elements],
        "events": events,
    }


@app.get("/api/requirements")
def requirements(con=Depends(get_con)):
    reqs = rows(con.execute("SELECT * FROM requirements ORDER BY code"))
    for r in reqs:
        r["itp_items"] = con.execute("SELECT COUNT(*) FROM itp_items WHERE requirement_id = ?", (r["id"],)).fetchone()[0]
        r["open_ncrs"] = con.execute("SELECT COUNT(*) FROM ncrs WHERE requirement_id = ? AND status != 'closed'", (r["id"],)).fetchone()[0]
        r["ncrs"] = con.execute("SELECT COUNT(*) FROM ncrs WHERE requirement_id = ?", (r["id"],)).fetchone()[0]
    return reqs


@app.get("/api/requirements/{rid}/trace")
def trace(rid: int, con=Depends(get_con)):
    r = con.execute("SELECT * FROM requirements WHERE id = ?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "Requirement not found")
    items = rows(con.execute("SELECT it.id, it.seq, it.activity, it.point_type, it.itp_id, i.code AS itp_code FROM itp_items it "
                             "JOIN itps i ON i.id = it.itp_id WHERE it.requirement_id = ? ORDER BY i.code, it.seq", (rid,)))
    checks = []
    for it in items:
        for e in con.execute("SELECT id FROM elements WHERE itp_id = ?", (it["itp_id"],)):
            st = element_state(con, e["id"])
            row = next(x for x in st["items"] if x["id"] == it["id"])
            last = row["inspections"][-1] if row["inspections"] else None
            checks.append({"element_id": st["id"], "element": st["code"], "itp_code": it["itp_code"], "seq": it["seq"],
                           "activity": it["activity"], "point_type": it["point_type"], "state": row["state"],
                           "last": last})
    ncrs = rows(con.execute("SELECT n.id, n.code, n.title, n.status, n.severity, e.code AS element FROM ncrs n "
                            "LEFT JOIN elements e ON e.id = n.element_id WHERE n.requirement_id = ? ORDER BY n.id", (rid,)))
    return {"requirement": dict(r), "checks": checks, "ncrs": ncrs}


@app.get("/api/elements")
def elements(con=Depends(get_con)):
    out = []
    for r in con.execute("SELECT id FROM elements ORDER BY id"):
        e = element_state(con, r["id"])
        e.pop("items")
        out.append(e)
    return out


@app.get("/api/elements/{eid}")
def element(eid: int, con=Depends(get_con)):
    e = element_state(con, eid)
    if e["type"] == "kc_area":
        e["kc"] = rows(con.execute("SELECT * FROM kc_columns WHERE element_id = ? ORDER BY column_no", (eid,)))
    return e


@app.post("/api/inspections")
async def create_inspection(element_id: int = Form(...), itp_item_id: int = Form(...), result: str = Form(...),
                            notes: str = Form(""), photo: UploadFile | None = File(None),
                            con=Depends(get_con), user=Depends(get_user)):
    if result not in ("pass", "fail"):
        raise HTTPException(400, "Result must be pass or fail")
    if result == "fail" and not notes.strip():
        raise HTTPException(400, "Describe what failed: the note becomes the NCR description.")
    st = element_state(con, element_id)
    item = next((i for i in st["items"] if i["id"] == itp_item_id), None)
    if not item:
        raise HTTPException(400, "This ITP item does not belong to the element's ITP")
    if item["state"] == "passed":
        raise HTTPException(409, "Already released")
    if item["state"] == "blocked":
        raise HTTPException(409, f"Blocked by hold point: {item['blocked_by']}")
    if item["state"] == "awaiting_disposition":
        raise HTTPException(409, f"Re-inspection not allowed until the design engineer has approved a disposition for {item['ncr']['code']}")

    photo_name = None
    if photo is not None and photo.filename:
        ext = ALLOWED_PHOTO.get(photo.content_type or "")
        if not ext:
            raise HTTPException(400, "Photo must be JPEG, PNG or WebP")
        data = await photo.read()
        if len(data) > MAX_PHOTO_BYTES:
            raise HTTPException(400, "Photo larger than 8 MB")
        photo_name = uuid.uuid4().hex + ext
        with open(os.path.join(UPLOAD_DIR, photo_name), "wb") as fh:
            fh.write(data)

    cur = con.execute("INSERT INTO inspections (element_id,itp_item_id,inspected_at,inspector,result,notes,photo) VALUES (?,?,?,?,?,?,?)",
                      (element_id, itp_item_id, now_iso(), user["name"], result, notes.strip(), photo_name))
    insp_id = cur.lastrowid
    ncr = None
    if result == "fail":
        major = item["point_type"] == "H"
        code = next_ncr_code(con)
        cur = con.execute(
            "INSERT INTO ncrs (code,element_id,inspection_id,itp_item_id,requirement_id,source,severity,title,description,status,raised_by,created_at,due_date) "
            "VALUES (?,?,?,?,?,'inspection',?,?,?,'open',?,?,?)",
            (code, element_id, insp_id, itp_item_id, item["requirement_id"], "major" if major else "minor",
             f"{item['activity']} failed – {st['code']}", notes.strip(), user["name"], now_iso(),
             (date.today() + timedelta(days=5 if major else 10)).isoformat()))
        ncr = {"id": cur.lastrowid, "code": code}
        log(con, user, "ncr", ncr["id"], "raised", f"{code} raised automatically from failed '{item['activity']}' on {st['code']}")
    log(con, user, "inspection", insp_id, result,
        f"{'Released' if result == 'pass' else 'Failed'} {'hold point ' if item['point_type'] == 'H' else ''}'{item['activity']}' on {st['code']}")
    con.commit()
    return {"id": insp_id, "ncr": ncr, "element": element_state(con, element_id)}


@app.get("/api/ncrs")
def ncrs(con=Depends(get_con)):
    return rows(con.execute("SELECT n.*, e.code AS element, r.code AS req_code FROM ncrs n LEFT JOIN elements e ON e.id = n.element_id "
                            "LEFT JOIN requirements r ON r.id = n.requirement_id ORDER BY n.id DESC"))


@app.get("/api/ncrs/{nid}")
def ncr(nid: int, con=Depends(get_con)):
    n = con.execute("SELECT n.*, e.code AS element, e.name AS element_name, r.code AS req_code, r.title AS req_title, r.text AS req_text, "
                    "it.activity AS activity FROM ncrs n LEFT JOIN elements e ON e.id = n.element_id "
                    "LEFT JOIN requirements r ON r.id = n.requirement_id LEFT JOIN itp_items it ON it.id = n.itp_item_id WHERE n.id = ?", (nid,)).fetchone()
    if not n:
        raise HTTPException(404, "NCR not found")
    n = dict(n)
    n["columns"] = rows(con.execute("SELECT column_no, depth, design_depth, binder, design_binder FROM kc_columns WHERE ncr_id = ?", (nid,)))
    n["history"] = rows(con.execute("SELECT * FROM events WHERE entity='ncr' AND entity_id = ? ORDER BY ts, id", (nid,)))
    return n


class Advance(BaseModel):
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
    "contained": ("dispositioned", {"engineer"}, ["disposition", "disposition_note"]),
    "dispositioned": ("action", {"quality"}, ["correction", "root_cause_cat", "root_cause", "corrective_action"]),
    "action": ("closed", {"quality"}, ["verification"]),
}
ROLE_LABEL = {"inspector": "a site inspector", "quality": "the Quality Officer", "engineer": "the design engineer"}
DISPOSITIONS = {"rework", "repair", "use_as_is", "reject", "other"}


@app.post("/api/ncrs/{nid}/advance")
def advance(nid: int, body: Advance, con=Depends(get_con), user=Depends(get_user)):
    n = con.execute("SELECT * FROM ncrs WHERE id = ?", (nid,)).fetchone()
    if not n:
        raise HTTPException(404, "NCR not found")
    if n["status"] not in FLOW:
        raise HTTPException(409, "NCR is already closed")
    target, roles, fields = FLOW[n["status"]]
    if user["key"] not in roles:
        who = " or ".join(ROLE_LABEL[r] for r in sorted(roles))
        raise HTTPException(403, f"This step must be done by {who}. Switch user in the top bar.")
    data = body.model_dump()
    missing = [f for f in fields if not (data.get(f) or "").strip()]
    if missing:
        raise HTTPException(400, "Required: " + ", ".join(m.replace("_", " ") for m in missing))
    if target == "dispositioned" and data["disposition"] not in DISPOSITIONS:
        raise HTTPException(400, "Unknown disposition")
    sets = {f: data[f].strip() for f in fields}
    if target == "dispositioned":
        sets["disposition_by"] = user["name"]
    if target == "closed":
        sets["closed_at"] = now_iso()
    sets["status"] = target
    con.execute(f"UPDATE ncrs SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?", (*sets.values(), nid))
    label = {"contained": "Containment recorded", "dispositioned": f"Disposition approved: {data.get('disposition', '').replace('_', ' ')}",
             "action": "Correction, root cause and corrective action recorded", "closed": "Effectiveness verified and NCR closed"}[target]
    log(con, user, "ncr", nid, target, f"{n['code']}: {label}")
    con.commit()
    return ncr(nid, con)


@app.post("/api/kc/import")
async def kc_import(element_id: int = Form(...), file: UploadFile = File(...), con=Depends(get_con), user=Depends(get_user)):
    el = con.execute("SELECT * FROM elements WHERE id = ? AND type = 'kc_area'", (element_id,)).fetchone()
    if not el:
        raise HTTPException(400, "Element is not a lime-cement column area")
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    need = {"column_no", "installed_on", "design_depth_m", "depth_m", "design_binder_kg_m", "binder_kg_m"}
    if not reader.fieldnames or not need.issubset({f.strip() for f in reader.fieldnames}):
        raise HTTPException(400, "CSV columns required: " + ", ".join(sorted(need)))
    added, skipped, bad, errors = 0, 0, [], []
    new_ids = []
    for i, row in enumerate(reader, start=2):
        try:
            col = row["column_no"].strip()
            dd, d = float(row["design_depth_m"]), float(row["depth_m"])
            db_, b = float(row["design_binder_kg_m"]), float(row["binder_kg_m"])
            day = date.fromisoformat(row["installed_on"].strip()).isoformat()
        except (ValueError, KeyError, AttributeError):
            errors.append(f"Line {i}: unreadable values")
            continue
        if con.execute("SELECT 1 FROM kc_columns WHERE element_id = ? AND column_no = ?", (element_id, col)).fetchone():
            skipped += 1
            continue
        reasons = []
        if d < dd - db.KC_DEPTH_TOL_M:
            reasons.append(f"depth {d:.2f} m < {dd - db.KC_DEPTH_TOL_M:.2f} m")
        if b < db_ * db.KC_BINDER_MIN_RATIO:
            reasons.append(f"binder {b:.1f} kg/m < {db_ * db.KC_BINDER_MIN_RATIO:.1f} kg/m")
        cur = con.execute("INSERT INTO kc_columns (element_id,column_no,installed_on,design_depth,depth,design_binder,binder,ok) VALUES (?,?,?,?,?,?,?,?)",
                          (element_id, col, day, dd, d, db_, b, 0 if reasons else 1))
        added += 1
        if reasons:
            bad.append({"column_no": col, "reasons": reasons, "row_id": cur.lastrowid, "depth_short": dd - d, "binder_ratio": b / db_})
        new_ids.append(cur.lastrowid)
    ncr_out = None
    if bad:
        major = any(x["depth_short"] > 0.5 or x["binder_ratio"] < 0.85 for x in bad)
        code = next_ncr_code(con)
        item = con.execute("SELECT id, requirement_id FROM itp_items WHERE itp_id = ? AND seq = 3", (el["itp_id"],)).fetchone()
        desc = "Rig data import found columns outside tolerance:\n" + "\n".join(f"• {x['column_no']}: {'; '.join(x['reasons'])}" for x in bad)
        cur = con.execute(
            "INSERT INTO ncrs (code,element_id,itp_item_id,requirement_id,source,severity,title,description,status,raised_by,created_at,due_date) "
            "VALUES (?,?,?,?,'rig_data',?,?,?,'open',?,?,?)",
            (code, element_id, item["id"] if item else None, item["requirement_id"] if item else None, "major" if major else "minor",
             f"{len(bad)} lime-cement column{'s' if len(bad) > 1 else ''} out of tolerance – {el['code']}", desc, "Rig data check",
             now_iso(), (date.today() + timedelta(days=5 if major else 10)).isoformat()))
        ncr_out = {"id": cur.lastrowid, "code": code, "severity": "major" if major else "minor"}
        con.executemany("UPDATE kc_columns SET ncr_id = ? WHERE id = ?", [(ncr_out["id"], x["row_id"]) for x in bad])
        log(con, user, "ncr", ncr_out["id"], "raised", f"{code} raised automatically from rig data ({len(bad)} columns) on {el['code']}")
    log(con, user, "kc", element_id, "import", f"Imported {added} columns on {el['code']} ({len(bad)} out of tolerance, {skipped} duplicates skipped)")
    con.commit()
    return {"added": added, "skipped": skipped, "out_of_tolerance": [{"column_no": x["column_no"], "reasons": x["reasons"]} for x in bad],
            "errors": errors, "ncr": ncr_out}


@app.get("/api/events")
def events(con=Depends(get_con)):
    return rows(con.execute("SELECT * FROM events ORDER BY ts DESC, id DESC LIMIT 50"))


@app.post("/api/demo/reset")
def demo_reset(x_reset_token: str = Header(default=""), con=Depends(get_con)):
    if RESET_TOKEN and x_reset_token != RESET_TOKEN:
        raise HTTPException(403, "Reset token required")
    db.reset(con)
    return {"ok": True}


@app.get("/sample/kc_rig_export.csv")
def sample_csv():
    return FileResponse(os.path.join(BASE, "..", "sample_data", "kc_rig_export.csv"), media_type="text/csv",
                        filename="kc_rig_export.csv")


# ---------------------------------------------------------------- dossier (printable)
@app.get("/dossier/{eid}", response_class=HTMLResponse)
def dossier(eid: int, con=Depends(get_con)):
    e = element_state(con, eid)
    h = html.escape
    pt = {"H": "Hold", "W": "Witness", "R": "Review"}
    rows_html = []
    for it in e["items"]:
        last = it["inspections"][-1] if it["inspections"] else None
        hist = "<br>".join(
            f'{h(i["inspected_at"].replace("T", " "))} · {h(i["inspector"])} · <b class="{i["result"]}">{i["result"].upper()}</b>'
            + (f' – {h(i["notes"])}' if i["notes"] else "")
            + (f' · <a href="/uploads/{h(i["photo"])}">photo</a>' if i["photo"] else "")
            for i in it["inspections"]) or '<span class="missing">No record</span>'
        rows_html.append(
            f'<tr><td>{it["seq"]}</td><td><b>{h(it["activity"])}</b><br><i>{h(it["activity_sv"])}</i></td><td>{pt[it["point_type"]]}</td>'
            f'<td>{h(it["req_code"] or "–")}</td><td>{h(it["evidence"])}</td><td>{hist}</td>'
            f'<td class="st {"ok" if last and last["result"] == "pass" else "no"}">{"✔" if last and last["result"] == "pass" else "✗"}</td></tr>')
    ncr_rows = "".join(
        f'<tr><td>{h(n["code"])}</td><td>{h(n["title"])}</td><td>{h(n["severity"])}</td><td>{h(n["status"])}</td>'
        f'<td>{h((n["closed_at"] or "").replace("T", " "))}</td></tr>' for n in e["ncrs"]) or '<tr><td colspan="5">No NCRs</td></tr>'
    status = "Ready for handover" if e["handover_ready"] else f'Incomplete – {e["passed"]}/{e["total"]} ITP items released, {e["open_ncrs"]} open NCR(s)'
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dossier {h(e['code'])}</title>
<style>
body{{font:14px/1.5 system-ui,sans-serif;color:#15201e;margin:32px auto;max-width:1000px;padding:0 16px}}
h1{{font-size:22px;margin:0}} .demo{{background:#fbead6;padding:6px 10px;border-radius:4px;font-size:12px;display:inline-block}}
table{{border-collapse:collapse;width:100%;margin:12px 0 24px}} th,td{{border:1px solid #cfd8d5;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#eef3f1;font-size:12px;text-transform:uppercase;letter-spacing:.04em}} .pass{{color:#1f7a4d}} .fail{{color:#b3261e}}
.st.ok{{color:#1f7a4d;font-weight:700}} .st.no{{color:#b3261e;font-weight:700}} .missing{{color:#8a8a8a}} i{{color:#566562}}
.status{{font-size:16px;font-weight:700;margin:12px 0}} @media print{{.noprint{{display:none}} body{{margin:0}}}}
</style></head><body>
<p class="demo">DEMO – fictitious data · Techne QTrace</p>
<h1>Element quality file · Relationshandling</h1>
<p><b>{h(e['code'])}</b> – {h(e['name'])}<br>{h(e['package'])} · {h(e['chainage'])} · {h(e['itp_code'])} rev {h(e['itp_rev'])} ({h(e['itp_title'])})</p>
<p class="status">{h(status)} · {e['completeness']} %</p>
<p class="noprint"><button onclick="print()">Print / save as PDF</button></p>
<h2>Inspection and test records</h2>
<table><tr><th>#</th><th>Activity</th><th>Point</th><th>Req.</th><th>Evidence</th><th>Records</th><th></th></tr>{''.join(rows_html)}</table>
<h2>Non-conformities</h2>
<table><tr><th>Code</th><th>Title</th><th>Severity</th><th>Status</th><th>Closed</th></tr>{ncr_rows}</table>
<p style="color:#566562;font-size:12px">Generated {h(now_iso().replace('T', ' '))}</p>
</body></html>"""


app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
app.mount("/", StaticFiles(directory=os.path.join(BASE, "static"), html=True), name="static")
