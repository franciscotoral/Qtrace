"""Evidence, controlled baselines, audit and immutable handover packages."""

import hashlib
import html
import io
import json
import uuid
import zipfile

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .audit import log, now_iso, verify
from .dependencies import get_con
from .files import read_bounded, store_evidence, validate_file
from .quality import element_state, rows
from .security import demo_mode, get_user, require_role

router = APIRouter(prefix="/api", tags=["Controlled records"])


@router.post("/inspections/{iid}/evidence")
def link_evidence(
    iid: int,
    evidence_id: str = Form(...),
    con=Depends(get_con, scope="function"),
    user=Depends(get_user),
):
    from .files import require_evidence

    require_role(user, "quality")
    inspection = con.execute("SELECT * FROM inspections WHERE id=?", (iid,)).fetchone()
    if not inspection or inspection["evidence_id"]:
        raise HTTPException(
            409, "Only a legacy inspection without evidence can be supplemented"
        )
    require_evidence(
        con, evidence_id, inspection["element_id"], item_id=inspection["itp_item_id"]
    )
    con.execute("UPDATE inspections SET evidence_id=? WHERE id=?", (evidence_id, iid))
    log(
        con,
        user,
        "inspection",
        iid,
        "evidence_supplemented",
        "Evidence added after inspection; original decision unchanged",
        {"evidence_id": evidence_id},
    )
    return {"ok": True}


@router.post("/evidence")
def upload_evidence(
    element_id: int | None = Form(None),
    itp_item_id: int | None = Form(None),
    ncr_id: int | None = Form(None),
    file: UploadFile = File(...),
    con=Depends(get_con, scope="function"),
    user=Depends(get_user),
):
    if ncr_id:
        ncr = con.execute("SELECT * FROM ncrs WHERE id=?", (ncr_id,)).fetchone()
        if not ncr or ncr["element_id"] != element_id:
            raise HTTPException(400, "NCR does not match the element")
    if itp_item_id:
        match = con.execute(
            "SELECT 1 FROM elements e JOIN itp_items i ON e.itp_id=i.itp_id WHERE e.id=? AND i.id=?",
            (element_id, itp_item_id),
        ).fetchone()
        if not match:
            raise HTTPException(400, "Activity does not belong to the element")
    if not ncr_id and not itp_item_id:
        raise HTTPException(400, "Link the evidence to an activity or NCR")
    data, mime, name = validate_file(read_bounded(file), file.filename or "evidence")
    identifier = store_evidence(
        con, data, mime, name, user, element_id, itp_item_id, ncr_id
    )
    log(
        con,
        user,
        "evidence",
        None,
        "uploaded",
        name,
        {
            "evidence_id": identifier,
            "element_id": element_id,
            "ncr_id": ncr_id,
            "sha256": hashlib.sha256(data).hexdigest(),
        },
    )
    return {"id": identifier, "name": name}


@router.get("/evidence/{identifier}/file")
def evidence_file(identifier: str, con=Depends(get_con, scope="function")):
    record = con.execute("SELECT * FROM evidence WHERE id=?", (identifier,)).fetchone()
    if not record:
        raise HTTPException(404, "Evidence not found")
    return Response(
        record["content"],
        media_type=record["mime"],
        headers={
            "Content-Disposition": f'attachment; filename="evidence-{identifier}{".pdf" if record["mime"] == "application/pdf" else ".jpg"}"'
        },
    )


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )


class DesignColumn(StrictModel):
    column_no: str = Field(min_length=1, max_length=80)
    depth: float = Field(gt=0, le=200)
    binder: float = Field(gt=0, le=5000)


class Design(StrictModel):
    revision: str = Field(min_length=1, max_length=40)
    reference: str = Field(min_length=3, max_length=300)
    depth_tolerance: float = Field(ge=0, le=2, default=0.2)
    binder_ratio: float = Field(gt=0, le=1, default=0.95)
    columns: list[DesignColumn] = Field(min_length=1, max_length=5000)


@router.get("/elements/{eid}/designs")
def designs(eid: int, con=Depends(get_con, scope="function")):
    out = rows(
        con.execute(
            "SELECT * FROM design_revisions WHERE element_id=? ORDER BY id DESC", (eid,)
        )
    )
    for design in out:
        design["columns"] = rows(
            con.execute(
                "SELECT column_no,depth,binder FROM design_columns WHERE revision_id=? ORDER BY column_no",
                (design["id"],),
            )
        )
    return out


@router.post("/elements/{eid}/designs")
def create_design(
    eid: int,
    body: Design,
    con=Depends(get_con, scope="function"),
    user=Depends(get_user),
):
    require_role(user, "engineer", "quality")
    if not con.execute(
        "SELECT 1 FROM elements WHERE id=? AND type='kc_area'", (eid,)
    ).fetchone():
        raise HTTPException(400, "Select a KC element")
    if len({c.column_no for c in body.columns}) != len(body.columns):
        raise HTTPException(400, "Duplicate column identifiers")
    cur = con.execute(
        "INSERT INTO design_revisions(element_id,revision,reference,created_by,depth_tolerance,binder_ratio) VALUES (?,?,?,?,?,?)",
        (
            eid,
            body.revision,
            body.reference,
            user["username"],
            body.depth_tolerance,
            body.binder_ratio,
        ),
    )
    con.executemany(
        "INSERT INTO design_columns VALUES (?,?,?,?)",
        [(cur.lastrowid, c.column_no, c.depth, c.binder) for c in body.columns],
    )
    log(
        con, user, "design", cur.lastrowid, "created", body.reference, body.model_dump()
    )
    return {"id": cur.lastrowid, "status": "draft"}


@router.post("/designs/{did}/approve")
def approve_design(
    did: int, con=Depends(get_con, scope="function"), user=Depends(get_user)
):
    require_role(user, "engineer")
    design = con.execute("SELECT * FROM design_revisions WHERE id=?", (did,)).fetchone()
    if not design or design["status"] != "draft":
        raise HTTPException(409, "Only a draft revision can be approved")
    if not demo_mode() and design["created_by"] == user["username"]:
        raise HTTPException(403, "An independent engineer must approve this baseline")
    con.execute(
        "UPDATE design_revisions SET status='superseded' WHERE element_id=? AND status='approved'",
        (design["element_id"],),
    )
    con.execute(
        "UPDATE design_revisions SET status='approved',approved_by=?,approved_at=? WHERE id=?",
        (user["username"], now_iso(), did),
    )
    log(
        con,
        user,
        "design",
        did,
        "approved",
        design["revision"],
        {"previous": dict(design), "status": "approved"},
    )
    return {"ok": True}


@router.get("/audit/verify")
def audit_verify(con=Depends(get_con, scope="function"), user=Depends(get_user)):
    require_role(user, "quality")
    return verify(con)


@router.post("/elements/{eid}/handover")
def handover(eid: int, con=Depends(get_con, scope="function"), user=Depends(get_user)):
    require_role(user, "quality")
    state = element_state(con, eid)
    if not state["handover_ready"]:
        raise HTTPException(
            409,
            "All activities, linked evidence and NCRs must be complete before approval",
        )
    evidence = con.execute(
        "SELECT * FROM evidence WHERE element_id=?", (eid,)
    ).fetchall()
    imports = con.execute("SELECT * FROM imports WHERE element_id=?", (eid,)).fetchall()
    if sum(len(r["content"]) for r in [*evidence, *imports]) > 100 * 1024 * 1024:
        raise HTTPException(
            413, "Package exceeds 100 MB; split the delivery into smaller elements"
        )
    revision = con.execute(
        "SELECT COALESCE(MAX(revision),0)+1 FROM handovers WHERE element_id=?", (eid,)
    ).fetchone()[0]
    identifier = uuid.uuid4().hex
    manifest = {
        "notice": "Independent demo. Synthetic seed data; simulated approvals. No project or company affiliation."
        if demo_mode()
        else "QTrace controlled quality records.",
        "package_id": identifier,
        "revision": revision,
        "approved_at": now_iso(),
        "approved_by": user["username"],
        "mode": "demo" if demo_mode() else "authenticated",
        "element": state,
        "itp": dict(
            con.execute("SELECT * FROM itps WHERE id=?", (state["itp_id"],)).fetchone()
        ),
        "requirements": rows(
            con.execute(
                "SELECT DISTINCT r.* FROM requirements r JOIN itp_items i ON i.requirement_id=r.id WHERE i.itp_id=?",
                (state["itp_id"],),
            )
        ),
        "audit_events": rows(
            con.execute(
                """SELECT * FROM events WHERE
            (entity IN ('element','kc','handover') AND entity_id=?) OR
            (entity='ncr' AND entity_id IN (SELECT id FROM ncrs WHERE element_id=?)) OR
            (entity='inspection' AND entity_id IN (SELECT id FROM inspections WHERE element_id=?))
            ORDER BY id""",
                (eid, eid, eid),
            )
        ),
        "designs": designs(eid, con),
        "columns": rows(
            con.execute("SELECT * FROM kc_columns WHERE element_id=?", (eid,))
        ),
        "files": [],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for group, records in [("evidence", evidence), ("imports", imports)]:
            for record in records:
                extension = (
                    ".csv"
                    if group == "imports"
                    else ".pdf"
                    if record["mime"] == "application/pdf"
                    else ".jpg"
                )
                path = f"{group}/{record['id']}{extension}"
                archive.writestr(path, record["content"])
                manifest["files"].append(
                    {"path": path, "name": record["name"], "sha256": record["sha256"]}
                )
        serialized = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2)
        archive.writestr("manifest.json", serialized)
        links = "".join(
            f'<li><a href="{html.escape(f["path"])}">{html.escape(f["name"])}</a> · SHA-256 {f["sha256"]}</li>'
            for f in manifest["files"]
        )
        inspection_rows = "".join(
            f"<tr><td>{item['seq']}</td><td>{html.escape(item['activity'])}</td><td>{html.escape(item['criteria'])}</td><td>{html.escape(item['req_code'] or '')}</td><td>{html.escape(item['inspections'][-1]['inspector'])}</td><td>{html.escape(item['inspections'][-1]['notes'])}</td></tr>"
            for item in state["items"]
        )
        ncr_rows = "".join(
            f"<tr><td>{html.escape(n['code'])}</td><td>{html.escape(n['title'])}</td><td>{html.escape(n['disposition_note'] or '')}</td><td>{html.escape(n['correction'] or '')}</td><td>{html.escape(n['verification'] or '')}</td></tr>"
            for n in state["ncrs"]
        )
        archive.writestr(
            "index.html",
            f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Quality handover</title><style>body{{font:14px/1.6 system-ui;margin:36px auto;padding:0 20px;max-width:1100px;color:#183c30}}table{{border-collapse:collapse;width:100%;font-size:12px}}td,th{{border:1px solid #ccd8d0;padding:8px;text-align:left}}li{{overflow-wrap:anywhere;margin:12px 0}}h1{{font-size:28px}}@media print{{body{{margin:0}}}}</style></head><body><p>{html.escape(manifest["notice"])}</p><h1>{html.escape(state["code"])} · revision {revision}</h1><p>Approved by {html.escape(user["username"])}. {manifest["approved_at"]}. Mode: {manifest["mode"]}.</p><p>{html.escape(state["itp_code"])} revision {html.escape(state["itp_rev"])}</p><h2>Accepted inspection records</h2><table><tr><th>Step</th><th>Activity</th><th>Criteria</th><th>Requirement</th><th>Inspector</th><th>Acceptance notes</th></tr>{inspection_rows}</table><h2>Closed non-conformities</h2><table><tr><th>Code</th><th>Finding</th><th>Disposition</th><th>Correction</th><th>Verification</th></tr>{ncr_rows}</table><h2>Evidence and original imports</h2><ul>{links}</ul><p>Complete requirements, history, NCRs and design revisions: <a href="manifest.json">manifest.json</a></p></body></html>',
        )
    package = buffer.getvalue()
    sha = hashlib.sha256(package).hexdigest()
    con.execute(
        "INSERT INTO handovers VALUES (?,?,?,?,?,?,?,?)",
        (
            identifier,
            eid,
            revision,
            user["username"],
            manifest["approved_at"],
            serialized,
            sha,
            package,
        ),
    )
    log(
        con,
        user,
        "handover",
        eid,
        "approved",
        f"Handover revision {revision}",
        {
            "notice": "Independent demo. Synthetic seed data; simulated approvals. No project or company affiliation."
            if demo_mode()
            else "QTrace controlled quality records.",
            "package_id": identifier,
            "sha256": sha,
        },
    )
    return {"id": identifier, "revision": revision, "sha256": sha}


@router.get("/handovers/{identifier}/download")
def download_handover(identifier: str, con=Depends(get_con, scope="function")):
    package = con.execute(
        "SELECT * FROM handovers WHERE id=?", (identifier,)
    ).fetchone()
    if not package:
        raise HTTPException(404, "Package not found")
    return Response(
        package["package"],
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="qtrace-handover-{identifier}.zip"',
            "X-Package-SHA256": package["sha256"],
        },
    )
