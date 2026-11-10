# QTrace · evidence-led quality management

An independent quality-traceability prototype for large civil engineering infrastructure: bridges, tunnels, foundations and ground improvement. It connects requirements, inspection plans, field decisions, non-conformities and delivery evidence.

> All seeded project data, drawing references, tolerances and approvals are fictitious. QTrace has no affiliation with any infrastructure project, client or contractor and is not a certified or production-approved QMS.

![Quality workspace](docs/screenshots/dashboard.png)

## What works

| Capability | Implemented behavior |
|---|---|
| Work restrictions | Server-enforced hold points and active NCR restrictions, including rig-data findings |
| NCR decisions | Containment → engineering disposition and conditions → evidenced correction → acceptance inspection → evidenced effectiveness/closure |
| Rig imports | Atomic CSV validation against a separately approved design baseline; conflicts cannot overwrite measurements |
| Field monitoring | Registered LTE devices post readings with their own hashed bearer token; immutable telemetry, reporting sessions and battery-endurance view ([firmware](firmware/README.md)) |
| Controlled records | Requirement/ITP draft revisions, independent approval in authenticated mode, elements and manual audit NCRs |
| Evidence | Linked PDFs and validated images; incomplete records remain visibly incomplete |
| Handover | Quality approval freezes a versioned ZIP with manifest, evidence and original imports, including SHA-256 hashes |
| Access | Explicit simulated demo mode, or named local accounts with password hashes, signed sessions and roles |
| Audit | Named UTC events, change payloads and a verifiable hash chain |
| Recovery | Online database backup and checksum/integrity-verified restore into a new directory |
| Interface | Responsive workspace, table search, keyboard navigation, evidence status and project setup |

## Interface design

The workspace uses a responsive midnight-navy and teal theme. Its dashboard links the infrastructure-element, inspection/requirements, NCR and delivery workflows, and shows handover readiness and registered sensor health from the existing API. All figures reflect the current workspace dataset; there are no hard-coded design-mockup metrics. The generated visual concepts are not screenshots of the deployed application.

See [UX redesign notes](docs/UX_REDESIGN.md) for scope, limitations and verification.

## Run the local demo

Python 3.12+. Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe scripts/demo.py
```

Linux/macOS: use `.venv/bin/python`. Open **http://127.0.0.1:8010**.

The launcher explicitly selects demo mode. Restart preserves the dataset; the Quality role can reset this disposable demo. Use **Acting as** to demonstrate responsibility boundaries. Legacy sample inspections intentionally lack evidence, so their handovers are not presented as complete.

Docker alternative:

```bash
docker compose up -d --build
```

The base Compose file is also a demo, bound to loopback, with reset disabled. An authenticated deployment uses the separate override and named accounts: [operations guide](docs/OPERATIONS.md).

## Interview walkthrough

1. Follow a requirement to its element and ITP.
2. Open the failed reinforcement hold point on P4. Show the blocked next activity and explain the required engineering decision.
3. Record disposition conditions, corrective-work evidence and a successful acceptance inspection. Close the NCR only after documented verification.
4. Import the sample rig CSV: three deviations generate a blocking NCR. Explain that the approved baseline is independent of the import.
5. Show evidence completeness and the distinction between a live dossier and an approved frozen handover.

The purpose is to demonstrate how engineering judgment and programming can improve traceability and reduce manual reporting within a project's approved tools. Its illustrative limits do not establish compliance with any real project contract.

## Stack and structure

Python / FastAPI / SQLite; browser-native HTML, CSS and JavaScript; Docker with Caddy or nginx; optional systemd. Device firmware for the LilyGO T-SIM7672G-S3 lives in `firmware/`; `scripts/simulate_device.py` sends the same readings without hardware. Dependencies are pinned in `requirements.lock`; API documentation is at `/api/docs` (protected in authenticated mode).

See [architecture](docs/ARCHITECTURE.md), [quality rules and KPI definitions](docs/QUALITY_RULES.md), [security boundaries](SECURITY.md), [deployment and recovery](docs/OPERATIONS.md), and [changes](docs/CHANGELOG.md).

## Verification

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q --cov=app --cov-report=term-missing --cov-fail-under=85
python -m ruff check app scripts tests --select E9,F
python -m pip_audit -r requirements.lock --no-deps --disable-pip
```

Browser checks:

```bash
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python scripts/ui_smoke.py
```

Windows uses installed Edge; Linux uses headless Chromium. The script runs an isolated local server and database, exercises the NCR/evidence workflow and checks desktop/mobile routes. CI runs API coverage, lint, dependency advisory checks, browser checks and Docker build/health checks.

## Remaining deployment boundaries

Local accounts are not enterprise SSO/MFA. The hash chain is not a qualified signature or protection against an administrator rewriting the entire database. Evidence presence does not validate its technical content. Human reviewers still judge engineering conditions, concession authority and effectiveness. File scanning, organizational permissions/retention, external monitoring, backup scheduling and real project acceptance must be configured and verified for a pilot. See the guides for precise limits.

## Author and license

Francisco Toral · [Techne Soluciones](https://technesoluciones.es) · Quality management, CE marking and construction compliance.

[MIT](LICENSE).

## Public portfolio and existing demos

See [generic demo upgrade](docs/GENERIC_DEMO.md) to switch an existing installation to fresh synthetic records without rewriting history. Review user-entered records and uploads before sharing publicly.
