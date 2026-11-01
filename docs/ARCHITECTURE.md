# Architecture and maintenance

Single-process FastAPI application, same-origin browser UI, SQLite persistence, optional reverse proxy. Small deployment surface is intentional; no external frontend runtime or CDN is required.

| Module | Responsibility |
|---|---|
| `main.py` | Application assembly, read API, inspection/NCR decisions, live dossier |
| `quality.py` | Shared work restrictions, evidence completeness, first-pass metric, batched dashboard state |
| `rig.py` | Atomic CSV validation against approved design revisions |
| `controls.py` | Evidence, design approval, audit verification, frozen handover packages |
| `registers.py` | Immutable requirement/ITP revisions, approval, elements, audit findings |
| `telemetry.py` | Device registry and tokens, authenticated ingest, power state, sessions and stretches on battery, battery estimation and per-device calibration |
| `security.py` | Named account verification, signed session, explicit demo identities |
| `middleware.py` | Body limit before multipart parsing, same-origin writes, access logging, security headers |
| `dependencies.py` | Transaction boundary and conflict handling |
| `migrations.py` | Additive versioned schema migration |
| `audit.py` | UTC events and integrity chain |
| `files.py` | File validation, normalization and transactional storage |
| `db.py` | Original relational schema and explicitly fictitious seed data |
| `static/app.js` | Main views and API interaction |
| `static/workspace.js` | Login, evidence controls, project setup, table accessibility/search |
| `static/monitoring.js` | Device list/registration, device page and hand-drawn SVG battery chart |

## Tradeoffs

- SQLite is retained deliberately. Serialized writes, version checks, indexes and batched reads improve consistency without pretending that changing databases alone provides it. Dashboard state loads use six SELECTs independent of element count. Lists of elements, requirements and NCRs support `limit` (1–500), `offset` and `X-Next-Offset`; the current browser gathers pages for local search. Very large projects would need server-side filtered views and load testing.
- Evidence is stored in the database for atomic delivery/backup. This is suitable for a bounded pilot, not an unlimited media repository. Consider object storage with transactional metadata and retention controls for larger projects.
- No automatic migrations remove or rewrite existing quality records. Back up before upgrade; downgrading requires a matching backup, not schema deletion.
- Named account authentication is local, using scrypt password hashes and signed, expiring HttpOnly cookies. It is not SSO. Enterprise identity, MFA, project-level tenancy and organization-specific approval matrices need integration with the chosen provider.
- The audit chain is tamper-evident relative to an independent copy, not a qualified electronic signature or an immutable external ledger.
- Existing records migrated from v1 remain identifiable as legacy: no invented author approvals, evidence or verified event history.
- Telemetry rows live in SQLite next to the quality record (schema v5). At five-minute intervals one device produces about 105,000 rows a year, which SQLite handles; many devices or second-level sampling would need retention/aggregation rules or a time-series store. Readings are deliberately outside the audit hash chain; device lifecycle events and session starts are inside it.
- The ingest endpoint is the only write that does not come from the browser. `Guard` exempts that exact path from session identity and the same-origin header, caps its body at 4 KB and still rejects foreign browser origins; the endpoint authenticates the device token itself.

## Verification

`pytest` checks quality transitions, role denial, CSV attacks/errors, stale/concurrent decisions, first-attempt metrics, file validation, register approval, schema preservation, evidence-based delivery, authenticated access and backup/restore. Browser smoke tests use isolated data and exercise an entire NCR lifecycle and desktop/mobile pages. CI additionally builds/starts Docker, runs Ruff and audits the pinned runtime dependency graph.

The tests do not establish regulatory compliance, penetration-test coverage, production load capacity, visual accessibility conformance or real engineering acceptance. Validate those separately for the actual deployment and project.
