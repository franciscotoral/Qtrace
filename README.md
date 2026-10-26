# QTrace: quality traceability demo for rail infrastructure

A small, working web app that shows **one complete quality traceability chain** on a large railway project, modelled on a section like OL31 Vagnhärad (Ostlänken, Sweden):

```
Requirement → ITP with hold points → site inspection (mobile + photo) → automatic NCR
            → containment → disposition (design engineer) → corrective action → verification
            → KPI dashboard → element handover file (relationshandling)
```

It also checks **lime-cement column rig data** automatically: import the rig's CSV export, and any column outside tolerance raises a non-conformity immediately, before the embankment is built on top.

> **All data is fictitious.** Element codes, drawing references, permit values and people are invented for demonstration. This project is not affiliated with, or endorsed by, any client or contractor.

![Dashboard](docs/screenshots/dashboard.png)

## What it demonstrates

| | |
|---|---|
| **Hold points enforced by the server** | A failed hold point locks every following ITP activity. The API refuses the request, not only the UI. |
| **Failed inspection → NCR** | Raised automatically and linked to the element, the ITP activity and the source requirement. Notes are mandatory because they become the NCR description. |
| **NCR workflow by role** | Containment (inspector or quality) → disposition (**design engineer only**) → correction, root cause and corrective action (quality) → effectiveness check and close (quality). Re-inspection stays locked until a disposition is approved. |
| **Rig data check** | Depth ≥ design − 0.20 m and binder ≥ 95 % of design (demo values). Out-of-tolerance columns are grouped into one NCR, graded major or minor. |
| **Traceability** | From one requirement to every site check and every NCR it produced. |
| **Handover file** | One printable quality file per element, built while the work is done. |
| **Audit trail** | Who did what, and when. |

Swedish terms are shown next to the English ones (*Avvikelse*, *Kontrollplan*, *Stoppunkt*, *Relationshandling*).

| Hold point blocking work | NCR workflow by role |
|---|---|
| ![Hold point](docs/screenshots/hold-point.png) | ![NCR](docs/screenshots/ncr-workflow.png) |
| **Rig data → automatic NCR** | **Requirement traceability** |
| ![Rig data](docs/screenshots/rig-data.png) | ![Traceability](docs/screenshots/traceability.png) |

## Stack

- **Backend:** Python, FastAPI, SQLite (standard-library `sqlite3`, no ORM)
- **Frontend:** plain HTML, CSS and JavaScript with no build step, served by FastAPI
- **Deployment:** Docker, plus Caddy (automatic HTTPS) or nginx; systemd unit included
- **API docs:** generated at `/api/docs`
- **Tests:** pytest, run by GitHub Actions on every push

```
app/
  main.py          API, quality rules (hold points, role-based NCR flow), printable dossier
  db.py            SQLite schema and demo seed (dates relative to today)
  static/          index.html, app.js, styles.css
sample_data/       rig export with 30 columns (3 out of tolerance)
tests/             API tests for the core rules
deploy/            Caddyfile, nginx.conf, systemd unit
docs/              screenshots, deployment guide (Spanish)
```

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
RESET_ON_START=1 uvicorn app.main:app --reload
# open http://127.0.0.1:8000
```

Or with Docker:

```bash
docker compose up -d --build
# open http://127.0.0.1:8010
```

Use the **Acting as** switch in the top bar to change between site inspector, Quality Officer and design engineer. **Reset demo data** (bottom right, click twice) restores the sample data.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `RESET_ON_START` | unset (`1` in compose) | Restore the demo data on every start |
| `DEMO_RESET_TOKEN` | empty | If set, reset requires the `X-Reset-Token` header (the UI button stops working) |
| `QMS_DB` | `data/qms.sqlite` | Database path |
| `QMS_UPLOADS` | `data/uploads` | Inspection photos |

Server deployment with your own domain: see [docs/DESPLIEGUE.md](docs/DESPLIEGUE.md) (in Spanish).

## Limitations

- No real authentication: the role switch simulates users. A production system would use SSO and role-based permissions.
- SQLite with a single process is enough for a demo. Production would use PostgreSQL and object storage for photos.
- This is not a replacement for a commercial platform. The point is the process and the data structure, and how sources like rig data or monitoring can feed the quality system directly.

## Author

Francisco Toral · [Techne Soluciones](https://technesoluciones.es) · Quality management, CE marking and compliance for construction.

## License

[MIT](LICENSE)
