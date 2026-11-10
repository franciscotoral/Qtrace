"""API smoke tests for the core quality rules."""

import os

ROOT = os.path.dirname(os.path.dirname(__file__))


def as_(user):
    return {"X-Demo-User": user}


def p4(client):
    els = client.get("/api/elements").json()
    return next(e for e in els if e["code"] == "DEMO-BR07-P4")


def item(element, seq):
    return next(i for i in element["items"] if i["seq"] == seq)


def test_dashboard_loads(client):
    d = client.get("/api/dashboard").json()
    assert d["kpi"]["elements"] == 5
    assert d["kpi"]["open_ncrs"] >= 1


def test_hold_point_blocks_following_items(client):
    el = client.get(f"/api/elements/{p4(client)['id']}").json()
    assert item(el, 4)["state"] == "awaiting_disposition"
    assert item(el, 5)["state"] == "blocked"
    r = client.post(
        "/api/inspections",
        headers=as_("inspector"),
        data={
            "element_id": el["id"],
            "itp_item_id": item(el, 5)["id"],
            "result": "pass",
            "notes": "Checked",
        },
    )
    assert r.status_code == 409


def test_ncr_workflow_enforces_roles_and_unlocks_reinspection(client):
    el = client.get(f"/api/elements/{p4(client)['id']}").json()
    ncr_id = item(el, 4)["ncr"]["id"]
    body = {
        "disposition": "rework",
        "disposition_note": "Reposition bars",
        "release_conditions": "Measure all bars",
        "expected_version": 1,
    }
    assert (
        client.post(
            f"/api/ncrs/{ncr_id}/advance", json=body, headers=as_("quality")
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/ncrs/{ncr_id}/advance", json=body, headers=as_("engineer")
        ).json()["status"]
        == "dispositioned"
    )
    r = client.post(
        "/api/inspections",
        headers=as_("inspector"),
        data={
            "element_id": el["id"],
            "itp_item_id": item(el, 4)["id"],
            "result": "pass",
            "notes": "OK",
        },
    )
    assert (
        r.status_code == 409
    )  # Corrective work and evidence are required before acceptance.


def test_failed_inspection_requires_notes_and_raises_ncr(client):
    els = client.get("/api/elements").json()
    a1 = client.get(
        f"/api/elements/{next(e for e in els if e['code'] == 'DEMO-BR03-A1')['id']}"
    ).json()
    nxt = item(a1, 3)
    base = {"element_id": a1["id"], "itp_item_id": nxt["id"], "result": "fail"}
    assert (
        client.post("/api/inspections", headers=as_("inspector"), data=base).status_code
        == 400
    )
    r = client.post(
        "/api/inspections",
        headers=as_("inspector"),
        data={**base, "notes": "Pile 4 toe above design level"},
    )
    assert r.json()["ncr"]["code"].startswith("NCR-")


def test_rig_data_import_flags_out_of_tolerance_columns(client):
    els = client.get("/api/elements").json()
    kc = next(e for e in els if e["type"] == "kc_area")
    with open(os.path.join(ROOT, "sample_data", "kc_rig_export.csv"), "rb") as fh:
        r = client.post(
            "/api/kc/import",
            headers=as_("quality"),
            data={"element_id": kc["id"]},
            files={"file": ("kc.csv", fh, "text/csv")},
        )
    out = r.json()
    assert out["added"] == 30
    assert {c["column_no"] for c in out["out_of_tolerance"]} == {
        "H2-048",
        "H2-057",
        "H2-063",
    }
    assert out["ncr"]["severity"] == "major"


def test_dossier_renders(client):
    r = client.get(f"/dossier/{p4(client)['id']}")
    assert r.status_code == 200 and "Element quality file" in r.text
    assert "No project or company affiliation" in r.text


def test_installable_web_app_manifest_and_icons(client):
    page = client.get("/").text
    assert 'rel="manifest" href="/manifest.webmanifest"' in page
    assert 'rel="apple-touch-icon"' in page
    manifest = client.get("/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    data = manifest.json()
    assert data["display"] == "standalone" and data["start_url"].startswith("/")
    purposes = {icon["purpose"] for icon in data["icons"]}
    assert purposes == {"any"}  # Transparent artwork is not a full-bleed maskable icon.
    for icon in data["icons"] + [{"src": "/icons/apple-touch-icon.png"}]:
        response = client.get(icon["src"])
        assert response.status_code == 200, icon["src"]
