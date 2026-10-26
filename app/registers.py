"""Create immutable requirement/ITP revisions and project records."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from .audit import log, now_iso
from .controls import StrictModel
from .dependencies import get_con
from .quality import next_ncr_code, rows
from .security import get_user, require_role, demo_mode

router = APIRouter(prefix="/api", tags=["Registers"])


class Requirement(StrictModel):
    supersedes_id: int | None = None
    code: str = Field(min_length=1, max_length=60)
    revision: str = Field(min_length=1, max_length=30)
    source: Literal["Contract", "Design", "Permit", "Standard"]
    reference: str = Field(min_length=3, max_length=300)
    title: str = Field(min_length=3, max_length=200)
    text: str = Field(min_length=3, max_length=10000)
    owner: str = Field(min_length=1, max_length=100)
    verification: str = Field(min_length=3, max_length=1000)


@router.post("/requirements")
def create_requirement(
    body: Requirement, con=Depends(get_con, scope="function"), user=Depends(get_user)
):
    require_role(user, "quality")
    values = body.model_dump()
    values.update(status="draft", created_by=user["username"])
    cur = con.execute(
        f"INSERT INTO requirements({','.join(values)}) VALUES ({','.join('?' for _ in values)})",
        tuple(values.values()),
    )
    log(con, user, "requirement", cur.lastrowid, "created", body.code, values)
    return {"id": cur.lastrowid}


class Activity(StrictModel):
    activity: str = Field(min_length=3, max_length=200)
    activity_sv: str = Field(default="", max_length=200)
    check_text: str = Field(min_length=3, max_length=1000)
    criteria: str = Field(min_length=3, max_length=1000)
    point_type: Literal["H", "W", "R"]
    requirement_id: int
    evidence: str = Field(min_length=3, max_length=1000)
    check_kind: Literal["inspection", "production_review"] = "inspection"


class ITP(StrictModel):
    supersedes_id: int | None = None
    code: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=3, max_length=200)
    title_sv: str = Field(default="", max_length=200)
    revision: str = Field(min_length=1, max_length=30)
    applies_to: Literal["foundation", "kc_area", "tunnel_section", "other"]
    items: list[Activity] = Field(min_length=2, max_length=100)


@router.get("/itps")
def itps(con=Depends(get_con, scope="function")):
    result = rows(con.execute("SELECT * FROM itps ORDER BY id"))
    for itp in result:
        itp["items"] = rows(
            con.execute(
                "SELECT * FROM itp_items WHERE itp_id=? ORDER BY seq", (itp["id"],)
            )
        )
    return result


@router.post("/itps")
def create_itp(
    body: ITP, con=Depends(get_con, scope="function"), user=Depends(get_user)
):
    require_role(user, "quality")
    if body.items[-1].point_type != "H":
        raise HTTPException(400, "The final release must be a hold point")
    if (
        body.applies_to == "kc_area"
        and sum(i.check_kind == "production_review" for i in body.items) != 1
    ):
        raise HTTPException(
            400, "KC ITPs require exactly one production data review activity"
        )
    for item in body.items:
        if not con.execute(
            "SELECT 1 FROM requirements WHERE id=? AND status='approved'",
            (item.requirement_id,),
        ).fetchone():
            raise HTTPException(
                409, "Every activity must reference an approved requirement"
            )
    cur = con.execute(
        "INSERT INTO itps(code,title,title_sv,revision,applies_to) VALUES (?,?,?,?,?)",
        (body.code, body.title, body.title_sv, body.revision, body.applies_to),
    )
    identifier = cur.lastrowid
    con.execute(
        "UPDATE itps SET status='draft',created_by=?,supersedes_id=? WHERE id=?",
        (user["username"], body.supersedes_id, identifier),
    )
    for seq, item in enumerate(body.items, 1):
        con.execute(
            "INSERT INTO itp_items(itp_id,seq,activity,activity_sv,check_text,criteria,point_type,requirement_id,evidence,check_kind) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (identifier, seq, *item.model_dump().values()),
        )
    log(con, user, "itp", identifier, "registered", body.code, body.model_dump())
    return {"id": identifier}


class Element(StrictModel):
    code: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=3, max_length=200)
    type: Literal["foundation", "kc_area", "tunnel_section", "other"]
    package: str = Field(min_length=1, max_length=100)
    chainage: str = Field(min_length=1, max_length=100)
    itp_id: int


@router.post("/elements")
def create_element(
    body: Element, con=Depends(get_con, scope="function"), user=Depends(get_user)
):
    require_role(user, "quality")
    itp = con.execute("SELECT * FROM itps WHERE id=?", (body.itp_id,)).fetchone()
    if not itp or itp["applies_to"] != body.type or itp["status"] != "approved":
        raise HTTPException(400, "Select an ITP matching the element type")
    cur = con.execute(
        "INSERT INTO elements(code,name,type,package,chainage,itp_id) VALUES (?,?,?,?,?,?)",
        tuple(body.model_dump().values()),
    )
    log(con, user, "element", cur.lastrowid, "created", body.code, body.model_dump())
    return {"id": cur.lastrowid}


@router.post("/registers/{kind}/{identifier}/approve")
def approve_record(
    kind: Literal["requirements", "itps"],
    identifier: int,
    con=Depends(get_con, scope="function"),
    user=Depends(get_user),
):
    require_role(user, "quality", "engineer")
    record = con.execute(f"SELECT * FROM {kind} WHERE id=?", (identifier,)).fetchone()
    if not record or record["status"] != "draft":
        raise HTTPException(409, "Only a draft record can be approved")
    if not demo_mode() and record["created_by"] == user["username"]:
        raise HTTPException(403, "An independent reviewer must approve this revision")
    if record["supersedes_id"]:
        con.execute(
            f"UPDATE {kind} SET status='superseded' WHERE id=?",
            (record["supersedes_id"],),
        )
    con.execute(
        f"UPDATE {kind} SET status='approved',approved_by=?,approved_at=? WHERE id=?",
        (user["username"], now_iso(), identifier),
    )
    log(
        con,
        user,
        kind,
        identifier,
        "approved",
        record["code"],
        {"supersedes_id": record["supersedes_id"], "revision": record["revision"]},
    )
    return {"ok": True}


class ManualNCR(StrictModel):
    element_id: int | None = None
    itp_item_id: int | None = None
    requirement_id: int
    severity: Literal["minor", "major"]
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=10000)
    due_date: date


@router.post("/ncrs")
def create_ncr(
    body: ManualNCR, con=Depends(get_con, scope="function"), user=Depends(get_user)
):
    require_role(user, "quality", "inspector")
    if (
        body.itp_item_id
        and not con.execute(
            "SELECT 1 FROM elements e JOIN itp_items i ON i.itp_id=e.itp_id WHERE e.id=? AND i.id=?",
            (body.element_id, body.itp_item_id),
        ).fetchone()
    ):
        raise HTTPException(400, "Activity does not belong to element")
    if body.element_id and not body.itp_item_id:
        raise HTTPException(400, "Select the affected activity for an element NCR")
    if body.due_date < date.today():
        raise HTTPException(400, "Due date cannot be in the past")
    code = next_ncr_code(con)
    cur = con.execute(
        "INSERT INTO ncrs(code,element_id,itp_item_id,requirement_id,source,severity,title,description,status,raised_by,created_at,due_date) VALUES (?,?,?,?,'audit',?,?,?,'open',?,?,?)",
        (
            code,
            body.element_id,
            body.itp_item_id,
            body.requirement_id,
            body.severity,
            body.title,
            body.description,
            user["name"],
            now_iso(),
            body.due_date.isoformat(),
        ),
    )
    log(con, user, "ncr", cur.lastrowid, "raised", code, body.model_dump(mode="json"))
    return {"id": cur.lastrowid, "code": code}
