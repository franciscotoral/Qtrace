"""Quality decisions shared by API, dashboards and delivery packages."""

from collections import defaultdict

from fastapi import HTTPException


def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def next_ncr_code(con):
    # All writes run inside BEGIN IMMEDIATE; sequence allocation is serialized.
    n = con.execute("SELECT COALESCE(MAX(id),0) FROM ncrs").fetchone()[0]
    return f"NCR-{n + 1:04d}"


def element_state(con, element_id, cache=None):
    record = (
        cache["elements"].get(element_id)
        if cache
        else con.execute(
            "SELECT e.*, i.code AS itp_code,i.title AS itp_title,i.title_sv AS itp_title_sv,i.revision AS itp_rev FROM elements e JOIN itps i ON i.id=e.itp_id WHERE e.id=?",
            (element_id,),
        ).fetchone()
    )
    if not record:
        raise HTTPException(404, "Element not found")
    el = dict(record)
    items = (
        [dict(i) for i in cache["items"][el["itp_id"]]]
        if cache
        else rows(
            con.execute(
                "SELECT it.*,r.code AS req_code,r.title AS req_title FROM itp_items it LEFT JOIN requirements r ON r.id=it.requirement_id WHERE it.itp_id=? ORDER BY it.seq",
                (el["itp_id"],),
            )
        )
    )
    inspections = (
        cache["inspections"][element_id]
        if cache
        else rows(
            con.execute(
                "SELECT * FROM inspections WHERE element_id=? ORDER BY id",
                (element_id,),
            )
        )
    )
    ncrs = (
        cache["ncrs"][element_id]
        if cache
        else rows(
            con.execute(
                "SELECT * FROM ncrs WHERE element_id=? ORDER BY id", (element_id,)
            )
        )
    )
    evidence = (
        cache["evidence"][element_id]
        if cache
        else rows(
            con.execute(
                "SELECT id,name,sha256,itp_item_id,ncr_id,created_at FROM evidence WHERE element_id=? ORDER BY created_at",
                (element_id,),
            )
        )
    )
    blocked_by, next_item, passed = None, None, 0
    for item in items:
        history = [i for i in inspections if i["itp_item_id"] == item["id"]]
        last = history[-1] if history else None
        active = [
            n
            for n in ncrs
            if n["status"] != "closed"
            and n["blocks_work"]
            and (n["itp_item_id"] == item["id"] or n["itp_item_id"] is None)
        ]
        # A second failure must not be hidden by an older disposition.
        unresolved = [
            n for n in active if n["status"] in ("open", "contained", "dispositioned")
        ]
        awaiting_acceptance = [n for n in active if not n["acceptance_inspection_id"]]
        item.update(
            inspections=history,
            ncr=(unresolved or awaiting_acceptance or [None])[0],
            evidence_files=[e for e in evidence if e["itp_item_id"] == item["id"]],
        )
        if blocked_by:
            item.update(state="blocked", blocked_by=blocked_by)
        elif unresolved:
            item["state"] = (
                "awaiting_disposition"
                if unresolved[0]["status"] in ("open", "contained")
                else "awaiting_action"
            )
        elif awaiting_acceptance:
            item["state"] = "reinspect"
        elif last and last["result"] == "pass":
            item["state"] = "passed"
            passed += 1
        elif last:
            item["state"] = "reinspect"
        else:
            item["state"] = "pending"
        item["evidence_complete"] = bool(
            last
            and last["result"] == "pass"
            and last["evidence_id"]
            and any(e["id"] == last["evidence_id"] for e in item["evidence_files"])
        )
        if item["state"] in ("pending", "reinspect") and next_item is None:
            next_item = item["id"]
        if not blocked_by and (
            (item["point_type"] == "H" and item["state"] != "passed")
            or unresolved
            or awaiting_acceptance
        ):
            blocked_by = f"{item['seq']}. {item['activity']}"
    open_ncrs = [n for n in ncrs if n["status"] != "closed"]
    missing = [
        {"id": i["id"], "activity": i["activity"], "required": i["evidence"]}
        for i in items
        if not i["evidence_complete"]
    ]
    handovers = (
        cache["handovers"][element_id]
        if cache
        else rows(
            con.execute(
                "SELECT id,revision,approved_by,approved_at,sha256 FROM handovers WHERE element_id=? ORDER BY revision DESC",
                (element_id,),
            )
        )
    )
    el.update(
        items=items,
        ncrs=ncrs,
        next_item=next_item,
        completeness=round(100 * passed / len(items)) if items else 0,
        passed=passed,
        total=len(items),
        open_ncrs=len(open_ncrs),
        missing_evidence=missing,
        evidence_files=evidence,
        evidence_completeness=round(100 * (len(items) - len(missing)) / len(items))
        if items
        else 0,
        handover_ready=bool(items)
        and passed == len(items)
        and not open_ncrs
        and not missing,
        handovers=handovers,
    )
    return el


def all_element_states(con):
    """Fixed six SELECTs for a dashboard, rather than six queries per element."""
    cache = {
        "elements": {
            r["id"]: dict(r)
            for r in con.execute(
                "SELECT e.*,i.code AS itp_code,i.title AS itp_title,i.title_sv AS itp_title_sv,i.revision AS itp_rev FROM elements e JOIN itps i ON i.id=e.itp_id ORDER BY e.id"
            )
        }
    }
    queries = {
        "items": (
            "itp_id",
            "SELECT it.*,r.code AS req_code,r.title AS req_title FROM itp_items it LEFT JOIN requirements r ON r.id=it.requirement_id ORDER BY it.seq",
        ),
        "inspections": ("element_id", "SELECT * FROM inspections ORDER BY id"),
        "ncrs": ("element_id", "SELECT * FROM ncrs ORDER BY id"),
        "evidence": (
            "element_id",
            "SELECT id,element_id,name,sha256,itp_item_id,ncr_id,created_at FROM evidence ORDER BY created_at",
        ),
        "handovers": (
            "element_id",
            "SELECT id,element_id,revision,approved_by,approved_at,sha256 FROM handovers ORDER BY revision DESC",
        ),
    }
    for name, (key, query) in queries.items():
        cache[name] = defaultdict(list)
        for row in con.execute(query):
            cache[name][row[key]].append(dict(row))
    return [element_state(con, eid, cache) for eid in cache["elements"]]


def first_time_pass(con, since):
    # Cohort is the first-ever inspection date, not the date of a later attempt.
    results = rows(
        con.execute(
            """SELECT i.result FROM inspections i
        WHERE i.id=(SELECT MIN(j.id) FROM inspections j WHERE j.element_id=i.element_id AND j.itp_item_id=i.itp_item_id)
        AND i.inspected_at>=?""",
            (since,),
        )
    )
    return (
        round(100 * sum(r["result"] == "pass" for r in results) / len(results))
        if results
        else None
    )
