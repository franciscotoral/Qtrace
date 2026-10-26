"""Atomic rig imports checked against a separately approved design baseline."""

import csv
import hashlib
import io
import math
import uuid
from datetime import date, timedelta

from fastapi import HTTPException

from .audit import log, now_iso
from .quality import next_ncr_code


def import_csv(con, raw, filename, element_id, user):
    el = con.execute(
        "SELECT * FROM elements WHERE id=? AND type='kc_area'", (element_id,)
    ).fetchone()
    design = con.execute(
        "SELECT * FROM design_revisions WHERE element_id=? AND status='approved'",
        (element_id,),
    ).fetchone()
    if not el or not design:
        raise HTTPException(
            409, "A KC element with an approved design revision is required"
        )
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        fields = [f.strip() for f in (reader.fieldnames or [])]
        required = {
            "column_no",
            "installed_on",
            "design_depth_m",
            "depth_m",
            "design_binder_kg_m",
            "binder_kg_m",
        }
        if not required.issubset(fields) or len(fields) != len(set(fields)):
            raise HTTPException(
                400, "Unique CSV headers required: " + ", ".join(sorted(required))
            )
        reader.fieldnames = fields
        incoming = list(reader)
    except (UnicodeError, csv.Error):
        raise HTTPException(400, "Invalid UTF-8 CSV") from None
    if not incoming or len(incoming) > 5000:
        raise HTTPException(400, "CSV must contain between 1 and 5,000 rows")
    approved = {
        r["column_no"]: r
        for r in con.execute(
            "SELECT * FROM design_columns WHERE revision_id=?", (design["id"],)
        )
    }
    existing = {
        r["column_no"]: r
        for r in con.execute(
            "SELECT * FROM kc_columns WHERE element_id=?", (element_id,)
        )
    }
    errors, prepared, seen, skipped = [], [], set(), 0
    for number, row in enumerate(incoming, 2):
        try:
            col = row["column_no"].strip()
            day = date.fromisoformat(row["installed_on"].strip()).isoformat()
            dd, d, db, b = [
                float(row[k])
                for k in (
                    "design_depth_m",
                    "depth_m",
                    "design_binder_kg_m",
                    "binder_kg_m",
                )
            ]
            if not col or len(col) > 80 or None in row or col in seen:
                raise ValueError("empty, duplicate or malformed column identifier")
            seen.add(col)
            if (
                not all(math.isfinite(v) and v > 0 for v in (dd, d, db, b))
                or max(dd, d) > 200
                or max(db, b) > 5000
            ):
                raise ValueError(
                    "measurements must be finite, positive and within supported ranges"
                )
            if col not in approved:
                raise ValueError("column is absent from the approved design")
            baseline = approved[col]
            if not math.isclose(
                dd, baseline["depth"], abs_tol=1e-6
            ) or not math.isclose(db, baseline["binder"], abs_tol=1e-6):
                raise ValueError(
                    "CSV design differs from approved revision " + design["revision"]
                )
            dd, db = baseline["depth"], baseline["binder"]
            if col in existing:
                old = existing[col]
                if old["installed_on"] != day or any(
                    not math.isclose(old[k], v, abs_tol=1e-6)
                    for k, v in [
                        ("design_depth", dd),
                        ("depth", d),
                        ("design_binder", db),
                        ("binder", b),
                    ]
                ):
                    raise ValueError(
                        "conflicting existing measurement; original record preserved"
                    )
                skipped += 1
                continue
            reasons = []
            if d + 1e-9 < dd - design["depth_tolerance"]:
                reasons.append(
                    f"depth {d:.2f} m < {dd - design['depth_tolerance']:.2f} m"
                )
            if b + 1e-9 < db * design["binder_ratio"]:
                reasons.append(
                    f"binder {b:.2f} kg/m < {db * design['binder_ratio']:.2f} kg/m"
                )
            prepared.append(
                {
                    "column_no": col,
                    "day": day,
                    "dd": dd,
                    "d": d,
                    "db": db,
                    "b": b,
                    "reasons": reasons,
                }
            )
        except (ValueError, KeyError, AttributeError, TypeError) as exc:
            errors.append(f"Line {number}: {exc}")
    if errors:
        raise HTTPException(
            422,
            {
                "message": "Import rejected; no rows saved",
                "errors": errors[:100],
                "error_count": len(errors),
            },
        )
    if not prepared:
        return {
            "added": 0,
            "skipped": skipped,
            "out_of_tolerance": [],
            "errors": [],
            "ncr": None,
            "design_revision": design["revision"],
            "message": "No new measurements; identical records already exist",
        }
    import_id = uuid.uuid4().hex
    con.execute(
        "INSERT INTO imports VALUES (?,?,?,?,?,?,?,?,?)",
        (
            import_id,
            element_id,
            filename[:150],
            hashlib.sha256(raw).hexdigest(),
            raw,
            design["id"],
            user["username"],
            now_iso(),
            "kc-v2",
        ),
    )
    bad = [p for p in prepared if p["reasons"]]
    ncr = None
    if bad:
        major = any(p["dd"] - p["d"] > 0.5 or p["b"] / p["db"] < 0.85 for p in bad)
        item = con.execute(
            "SELECT id,requirement_id FROM itp_items WHERE itp_id=? AND check_kind='production_review'",
            (el["itp_id"],),
        ).fetchone()
        if not item:
            raise HTTPException(409, "KC ITP requires a production review activity")
        code = next_ncr_code(con)
        description = "\n".join(
            f"{p['column_no']}: {'; '.join(p['reasons'])}" for p in bad
        )
        cur = con.execute(
            "INSERT INTO ncrs(code,element_id,itp_item_id,requirement_id,source,severity,title,description,status,raised_by,created_at,due_date) VALUES (?,?,?,?,'rig_data',?,?,?,'open',?,?,?)",
            (
                code,
                element_id,
                item["id"],
                item["requirement_id"],
                "major" if major else "minor",
                f"{len(bad)} columns outside approved design — {el['code']}",
                description,
                user["name"],
                now_iso(),
                (date.today() + timedelta(days=5 if major else 10)).isoformat(),
            ),
        )
        ncr = {
            "id": cur.lastrowid,
            "code": code,
            "severity": "major" if major else "minor",
        }
        log(
            con,
            user,
            "ncr",
            ncr["id"],
            "raised",
            f"{code} raised from rig import",
            {"import_id": import_id, "design_revision": design["revision"]},
        )
    for p in prepared:
        con.execute(
            "INSERT INTO kc_columns(element_id,column_no,installed_on,design_depth,depth,design_binder,binder,ok,ncr_id,design_revision_id,import_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                element_id,
                p["column_no"],
                p["day"],
                p["dd"],
                p["d"],
                p["db"],
                p["b"],
                int(not p["reasons"]),
                ncr["id"] if p["reasons"] else None,
                design["id"],
                import_id,
            ),
        )
    log(
        con,
        user,
        "kc",
        element_id,
        "import",
        f"Imported {len(prepared)} columns; {len(bad)} deviations",
        {
            "sha256": hashlib.sha256(raw).hexdigest(),
            "import_id": import_id,
            "design_revision_id": design["id"],
        },
    )
    return {
        "added": len(prepared),
        "skipped": skipped,
        "out_of_tolerance": [
            {"column_no": p["column_no"], "reasons": p["reasons"]} for p in bad
        ],
        "errors": [],
        "ncr": ncr,
        "design_revision": design["revision"],
        "import_id": import_id,
    }
