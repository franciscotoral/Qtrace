import hashlib
import io
import json
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from PIL import Image

from test_api import as_, item, p4
from app import db
from app.quality import first_time_pass
from app.security import password_hash
from scripts.backup import backup, restore
from app.migrations import migrate, VERSION
from app.quality import all_element_states
from app.security import validate_config

PDF = b"%PDF-1.4\n1 0 obj <</Type /Catalog>> endobj\n%%EOF\n"


def upload(client, eid, iid=None, nid=None):
    data = {}
    if eid is not None:
        data["element_id"] = eid
    if iid is not None:
        data["itp_item_id"] = iid
    if nid is not None:
        data["ncr_id"] = nid
    response = client.post(
        "/api/evidence",
        data=data,
        files={"file": ("evidence.pdf", PDF, "application/pdf")},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def advance(client, nid, role, **fields):
    ncr = client.get(f"/api/ncrs/{nid}").json()
    return client.post(
        f"/api/ncrs/{nid}/advance",
        headers=as_(role),
        json={"expected_version": ncr["version"], **fields},
    )


def kc(client):
    return next(e for e in client.get("/api/elements").json() if e["type"] == "kc_area")


def csv_import(client, row, eid=None):
    head = (
        "column_no,installed_on,design_depth_m,depth_m,design_binder_kg_m,binder_kg_m\n"
    )
    return client.post(
        "/api/kc/import",
        data={"element_id": eid or kc(client)["id"]},
        files={"file": ("rig.csv", (head + row).encode(), "text/csv")},
    )


def test_rig_ncr_blocks_work_until_correction_and_acceptance(client):
    eid = kc(client)["id"]
    imported = csv_import(client, "H2-041,2026-10-25,10.5,9,28,27").json()
    nid = imported["ncr"]["id"]
    state = client.get(f"/api/elements/{eid}").json()
    activity = item(state, 3)
    assert activity["state"] == "awaiting_disposition"
    assert item(state, 4)["state"] == "blocked"
    assert (
        advance(client, nid, "quality", containment="Area isolated").status_code == 200
    )
    assert (
        advance(
            client,
            nid,
            "engineer",
            disposition="repair",
            disposition_note="Approved method",
            release_conditions="Test repaired columns",
        ).status_code
        == 200
    )
    assert (
        client.get(f"/api/elements/{eid}").json()["items"][2]["state"]
        == "awaiting_action"
    )
    proof = upload(client, eid, nid=nid)
    assert (
        advance(
            client,
            nid,
            "quality",
            correction="Repair complete",
            root_cause_cat="Equipment",
            root_cause="Depth sensor drift",
            corrective_action="Calibrate weekly",
            evidence_id=proof,
        ).status_code
        == 200
    )
    assert (
        advance(
            client,
            nid,
            "quality",
            verification="Attempted early closure",
            evidence_id=proof,
        ).status_code
        == 409
    )
    evidence = upload(client, eid, activity["id"])
    response = client.post(
        "/api/inspections",
        data={
            "element_id": eid,
            "itp_item_id": activity["id"],
            "result": "pass",
            "notes": "Measured and accepted per repair method",
            "evidence_id": evidence,
        },
    )
    assert response.status_code == 200, response.text
    assert (
        advance(
            client,
            nid,
            "quality",
            verification="Follow-up checks demonstrate effectiveness",
            evidence_id=proof,
        ).status_code
        == 200
    )
    assert item(client.get(f"/api/elements/{eid}").json(), 4)["state"] == "pending"
    assert client.get("/api/audit/verify").json()["valid"]


@pytest.mark.parametrize(
    "row",
    [
        "H2-041,2026-10-25,1,1,28,28",  # Forged design
        "H2-999,2026-10-25,10.5,10.5,28,28",  # Unknown column
        "H2-041,2026-10-25,10.5,nan,28,28",
        "H2-041,2026-10-25,10.5,inf,28,28",
        "H2-041,2026-10-25,10.5,-1,28,28",
        "H2-041,2026-10-25,10.5,10.5,0,28",
        ",2026-10-25,10.5,10.5,28,28",
        "H2-041,invalid,10.5,10.5,28,28",
    ],
)
def test_invalid_csv_is_rejected_atomically(client, row):
    eid = kc(client)["id"]
    before = client.get(f"/api/elements/{eid}").json()["kc"]
    response = csv_import(client, "H2-042,2026-10-25,10.5,10.5,28,28\n" + row, eid)
    assert response.status_code == 422
    assert client.get(f"/api/elements/{eid}").json()["kc"] == before


def test_duplicates_idempotent_but_changed_measurements_rejected(client):
    row = "H2-041,2026-10-25,10.5,10.5,28,28"
    assert csv_import(client, row).json()["added"] == 1
    second = csv_import(client, row).json()
    assert second["added"] == 0 and second["skipped"] == 1
    assert csv_import(client, "H2-041,2026-10-25,10.5,9,28,28").status_code == 422


def test_whitespace_headers_and_exact_tolerances(client):
    content = " column_no , installed_on , design_depth_m , depth_m , design_binder_kg_m , binder_kg_m \nH2-041,2026-10-25,10.5,10.3,28,26.6"
    response = client.post(
        "/api/kc/import",
        data={"element_id": kc(client)["id"]},
        files={"file": ("rig.csv", content, "text/csv")},
    )
    assert response.status_code == 200 and response.json()["ncr"] is None


def test_first_time_pass_ignores_successful_reinspection(client):
    with db.connect() as con:
        expected = con.execute(
            "SELECT AVG(result='pass')*100 FROM inspections WHERE id IN (SELECT MIN(id) FROM inspections GROUP BY element_id,itp_item_id)"
        ).fetchone()[0]
        assert first_time_pass(con, "1900-01-01") == round(expected)
        first = con.execute(
            "SELECT * FROM inspections WHERE result='fail' LIMIT 1"
        ).fetchone()
        con.execute(
            "INSERT INTO inspections(element_id,itp_item_id,inspected_at,inspector,result) VALUES (?,?,?,'Test','pass')",
            (first["element_id"], first["itp_item_id"], "2099-01-01"),
        )
        assert first_time_pass(con, "1900-01-01") == round(expected)
        assert first_time_pass(con, "2099-01-01") is None


def test_stale_and_parallel_decisions_are_not_applied_twice(client):
    state = client.get(f"/api/elements/{p4(client)['id']}").json()
    nid = item(state, 4)["ncr"]["id"]
    body = {
        "expected_version": 1,
        "disposition": "rework",
        "disposition_note": "Move bars",
        "release_conditions": "Measure cover",
    }

    def submit(_):
        return client.post(
            f"/api/ncrs/{nid}/advance", headers=as_("engineer"), json=body
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, range(2))) == [200, 409]


def test_upload_validation_and_permission_checks(client):
    state = client.get(f"/api/elements/{p4(client)['id']}").json()
    data = {"element_id": state["id"], "itp_item_id": item(state, 4)["id"]}
    response = client.post(
        "/api/evidence",
        data=data,
        files={"file": ("fake.jpg", b"<script>alert(1)</script>", "image/jpeg")},
    )
    assert response.status_code == 400
    assert (
        client.post(
            "/api/evidence",
            data=data,
            files={
                "file": ("big.pdf", b"x" * (8 * 1024 * 1024 + 1), "application/pdf")
            },
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/inspections",
            headers=as_("engineer"),
            data={**data, "result": "fail", "notes": "Failed"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/inspections",
            headers=as_("invalid"),
            data={**data, "result": "fail", "notes": "Failed"},
        ).status_code
        == 401
    )
    assert (
        client.post("/api/demo/reset", headers={"X-QTrace-Request": "0"}).status_code
        == 403
    )
    assert (
        client.post(
            "/api/demo/reset", headers={"Origin": "https://other.example"}
        ).status_code
        == 403
    )


def test_images_decoded_and_normalized(client):
    stream = io.BytesIO()
    Image.new("RGB", (8, 8), "green").save(stream, format="PNG")
    state = client.get(f"/api/elements/{p4(client)['id']}").json()
    r = client.post(
        "/api/evidence",
        data={"element_id": state["id"], "itp_item_id": item(state, 4)["id"]},
        files={"file": ("image.png", stream.getvalue(), "image/png")},
    )
    assert r.status_code == 200
    file = client.get(f"/api/evidence/{r.json()['id']}/file")
    assert file.headers["content-type"] == "image/jpeg"
    assert file.content[:2] == b"\xff\xd8"


def test_design_revisions_require_engineering_approval(client):
    eid = kc(client)["id"]
    body = {
        "revision": "B",
        "reference": "Approved drawing B",
        "columns": [{"column_no": "H2-071", "depth": 12, "binder": 30}],
    }
    draft = client.post(f"/api/elements/{eid}/designs", json=body).json()
    assert client.post(f"/api/designs/{draft['id']}/approve").status_code == 403
    assert (
        client.post(
            f"/api/designs/{draft['id']}/approve", headers=as_("engineer")
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/designs/{draft['id']}/approve", headers=as_("engineer")
        ).status_code
        == 409
    )
    assert csv_import(client, "H2-071,2026-10-25,12,12,30,30", eid).status_code == 200
    revisions = client.get(f"/api/elements/{eid}/designs").json()
    assert [r["status"] for r in revisions] == ["approved", "superseded"]


def test_handover_requires_evidence_and_freezes_verifiable_package(client):
    eid = next(
        e["id"]
        for e in client.get("/api/elements").json()
        if e["code"] == "DEMO-BR07-P3"
    )
    assert client.post(f"/api/elements/{eid}/handover").status_code == 409
    state = client.get(f"/api/elements/{eid}").json()
    for activity in state["items"]:
        proof = upload(client, eid, activity["id"])
        if activity["state"] == "passed":
            r = client.post(
                f"/api/inspections/{activity['inspections'][-1]['id']}/evidence",
                data={"evidence_id": proof},
            )
        else:
            r = client.post(
                "/api/inspections",
                data={
                    "element_id": eid,
                    "itp_item_id": activity["id"],
                    "result": "pass",
                    "notes": "Final release reviewed",
                    "evidence_id": proof,
                },
            )
        assert r.status_code == 200, r.text
    assert client.get(f"/api/elements/{eid}").json()["handover_ready"]
    approved = client.post(f"/api/elements/{eid}/handover").json()
    response = client.get(f"/api/handovers/{approved['id']}/download")
    assert hashlib.sha256(response.content).hexdigest() == approved["sha256"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert len(manifest["files"]) == 8
        for entry in manifest["files"]:
            assert (
                hashlib.sha256(archive.read(entry["path"])).hexdigest()
                == entry["sha256"]
            )
    assert (
        client.get(f"/api/handovers/{approved['id']}/download").content
        == response.content
    )


def test_audit_detects_changed_record(client):
    upload(client, p4(client)["id"], 1)
    assert client.get("/api/audit/verify").json()["valid"]
    with db.connect() as con:
        con.execute(
            "UPDATE events SET detail='tampered' WHERE id=(SELECT MAX(id) FROM events)"
        )
    assert not client.get("/api/audit/verify").json()["valid"]


def test_backup_restore_and_overwrite_protection(client, tmp_path):
    upload(client, p4(client)["id"], 1)
    archive = tmp_path / "backup.zip"
    backup(db.DB_PATH, tmp_path / "uploads", archive)
    restored = tmp_path / "restored"
    restore(archive, restored)
    with sqlite3.connect(restored / "qms.sqlite") as con:
        assert con.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 1
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    with pytest.raises(ValueError):
        restore(archive, restored)
    with pytest.raises(ValueError):
        backup(db.DB_PATH, tmp_path / "uploads", archive)


def test_authenticated_mode_ignores_demo_header_and_revokes_sessions(
    client, monkeypatch, tmp_path
):
    users = tmp_path / "users.json"
    account = {
        "alice": {
            "name": "Alice",
            "role": "inspector",
            "password_hash": password_hash("correct horse battery"),
        }
    }
    users.write_text(json.dumps(account))
    monkeypatch.setenv("QMS_MODE", "authenticated")
    monkeypatch.setenv("QMS_USERS_FILE", str(users))
    monkeypatch.setenv("QMS_SESSION_SECRET", "test-secret-with-at-least-32-characters")
    monkeypatch.setenv("QMS_COOKIE_SECURE", "0")
    assert client.get("/api/dashboard", headers=as_("quality")).status_code == 401
    assert client.get("/dossier/1").status_code == 401
    assert (
        client.post(
            "/api/auth/login", json={"username": "alice", "password": "bad"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"username": "alice", "password": "correct horse battery"},
        ).status_code
        == 200
    )
    assert client.get("/api/dashboard").status_code == 200
    assert client.get("/api/auth/session").json()["user"]["key"] == "inspector"
    assert client.post("/api/demo/reset", headers=as_("quality")).status_code == 403
    account["alice"]["password_hash"] = password_hash("changed password value")
    users.write_text(json.dumps(account))
    assert client.get("/api/dashboard").status_code == 401


def test_health_headers_reset_disabled_and_request_limit(client, monkeypatch):
    response = client.get("/api/health")
    assert response.json()["status"] == "ok"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    monkeypatch.setenv("QMS_ALLOW_RESET", "0")
    assert client.post("/api/demo/reset").status_code == 403
    assert (
        client.post("/api/kc/import", content=b"x" * (10 * 1024 * 1024 + 1)).status_code
        == 413
    )


def test_registers_approval_and_new_element_workflow(client):
    body = {
        "code": "TEST-R-B",
        "revision": "B",
        "source": "Design",
        "reference": "Drawing B",
        "title": "Cover specification",
        "text": "Cover at least 50 mm",
        "owner": "Engineering",
        "verification": "Measure before pouring",
        "supersedes_id": 2,
    }
    created = client.post("/api/requirements", json=body)
    assert created.status_code == 200, created.text
    rid = created.json()["id"]
    activity = {
        "activity": "Check cover",
        "check_text": "Measure cover",
        "criteria": "At least 50 mm",
        "point_type": "H",
        "requirement_id": rid,
        "evidence": "Inspection report",
    }
    itp = {
        "code": "TEST-ITP-B",
        "title": "Controlled ITP",
        "revision": "B",
        "applies_to": "foundation",
        "items": [activity, {**activity, "activity": "Final release"}],
    }
    assert client.post("/api/itps", json=itp).status_code == 409
    assert (
        client.post(
            f"/api/registers/requirements/{rid}/approve", headers=as_("engineer")
        ).status_code
        == 200
    )
    response = client.post("/api/itps", json=itp)
    assert response.status_code == 200, response.text
    iid = response.json()["id"]
    element = {
        "code": "TEST-E",
        "name": "Test foundation",
        "type": "foundation",
        "package": "Bridges",
        "chainage": "1+000",
        "itp_id": iid,
    }
    assert client.post("/api/elements", json=element).status_code == 400
    assert (
        client.post(
            f"/api/registers/itps/{iid}/approve", headers=as_("engineer")
        ).status_code
        == 200
    )
    response = client.post("/api/elements", json=element)
    assert response.status_code == 200, response.text
    eid = response.json()["id"]
    state = client.get(f"/api/elements/{eid}").json()
    assert state["itp_rev"] == "B" and len(state["items"]) == 2
    assert (
        client.get(f"/api/requirements/{rid}/trace").json()["checks"][0]["element_id"]
        == eid
    )
    assert client.post("/api/elements", json=element).status_code == 409
    assert client.get("/api/itps").status_code == 200
    ncr = {
        "element_id": eid,
        "itp_item_id": state["items"][0]["id"],
        "requirement_id": rid,
        "severity": "major",
        "title": "Audit finding",
        "description": "Work started without verification",
        "due_date": "2099-01-01",
    }
    assert client.post("/api/ncrs", json=ncr).status_code == 200
    assert (
        client.get(f"/api/elements/{eid}").json()["items"][0]["state"]
        == "awaiting_disposition"
    )


def test_pagination_and_fixed_query_dashboard(client):
    first = client.get("/api/elements?limit=2")
    assert len(first.json()) == 2 and first.headers["x-next-offset"] == "2"
    assert client.get("/api/elements?limit=0").status_code == 422
    assert len(client.get("/api/requirements?limit=3").json()) == 3
    assert len(client.get("/api/ncrs?limit=2").json()) == 2
    assert client.get("/api/events?limit=500").status_code == 400
    with db.connect() as con:
        queries = []
        con.set_trace_callback(queries.append)
        states = all_element_states(con)
        assert len(states) == 5
        assert len([q for q in queries if q.startswith("SELECT")]) == 6


def test_additive_migration_preserves_old_records_and_does_not_invent_evidence():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript(db.SCHEMA)
    db.seed(con)
    before = con.execute("SELECT COUNT(*) FROM inspections").fetchone()[0]
    migrate(con, demo=True)
    migrate(con, demo=True)
    assert con.execute("PRAGMA user_version").fetchone()[0] == VERSION
    assert con.execute("SELECT COUNT(*) FROM inspections").fetchone()[0] == before
    assert con.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM design_revisions").fetchone()[0] == 1
    assert (
        con.execute(
            "SELECT COUNT(*) FROM itp_items WHERE check_kind='production_review'"
        ).fetchone()[0]
        == 1
    )
    con.close()


def test_authenticated_startup_requires_explicit_configuration(monkeypatch, tmp_path):
    monkeypatch.setenv("QMS_MODE", "authenticated")
    monkeypatch.delenv("QMS_SESSION_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        validate_config()
    monkeypatch.setenv("QMS_SESSION_SECRET", "secret-with-more-than-32-characters")
    monkeypatch.delenv("QMS_USERS_FILE", raising=False)
    with pytest.raises(RuntimeError):
        validate_config()
    users = tmp_path / "users.json"
    users.write_text(
        json.dumps(
            {
                "engineer": {
                    "name": "Engineer",
                    "role": "engineer",
                    "password_hash": password_hash("long test password"),
                }
            }
        )
    )
    monkeypatch.setenv("QMS_USERS_FILE", str(users))
    monkeypatch.setenv("RESET_ON_START", "1")
    with pytest.raises(RuntimeError):
        validate_config()
    monkeypatch.setenv("RESET_ON_START", "0")
    validate_config()
    monkeypatch.setenv("QMS_MODE", "invalid")
    with pytest.raises(RuntimeError):
        validate_config()


def test_rejected_work_requires_replacement_evidence(client):
    state = client.get(f"/api/elements/{p4(client)['id']}").json()
    nid = item(state, 4)["ncr"]["id"]
    assert (
        advance(
            client,
            nid,
            "engineer",
            disposition="reject",
            disposition_note="Remove rejected bars",
            release_conditions="Replacement inspected",
        ).status_code
        == 200
    )
    proof = upload(client, state["id"], nid=nid)
    action = {
        "correction": "Bars replaced",
        "root_cause_cat": "Materials",
        "root_cause": "Wrong order",
        "corrective_action": "Check orders",
        "evidence_id": proof,
    }
    assert advance(client, nid, "quality", **action).status_code == 400
    assert (
        advance(
            client, nid, "quality", **action, replacement_confirmed=True
        ).status_code
        == 200
    )


def test_backup_rejects_tampered_archive(tmp_path):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("qms.sqlite", b"bad database")
        output.writestr(
            "backup-manifest.json", json.dumps({"qms.sqlite": "wrong-hash"})
        )
    destination = tmp_path / "restore"
    with pytest.raises(ValueError, match="checksum"):
        restore(archive, destination)
    assert not destination.exists()


def test_generic_demo_public_records(client):
    forbidden = (
        "ol31",
        "vagnh",
        "tullgarn",
        "trosaån",
        "hölö",
        "hochtief",
        "trafikverket",
        "vg-",
    )
    paths = [
        "/",
        "/api/meta",
        "/api/elements",
        "/api/requirements",
        "/api/events",
        "/api/ncrs",
    ]
    for element in client.get("/api/elements").json():
        paths.extend([f"/api/elements/{element['id']}", f"/dossier/{element['id']}"])
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200
        assert not any(term in response.text.lower() for term in forbidden), path
