# Change log

## Candidate: installable web app (2026-11-03)

- Web app manifest, QTrace icon (SVG, 192/512 PNG, maskable variants, Apple touch icon) and theme colour, so the workspace can be added to a phone's home screen and opens full-screen. No service worker: the app stays online-only and is never served from a stale cache.

## Candidate: GNSS positions and route view (2026-11-03)

- Schema v7 (additive): `lat`, `lon`, `alt_m`, `speed_kmh`, `gnss_sats` per reading; latitude and longitude must arrive together and 0,0 is rejected.
- `GET /api/devices/{id}/track` (positions, distance, duration, average speed) and `GET /api/devices/{id}/track.gpx` (GPX 1.1 export).
- Device page: route map on OpenStreetMap tiles with start/end markers, route summary, GPX download.
- Firmware: built-in GNSS of the SIM7672G (`AT+CGNSSPWR`, `AT+CGNSSINFO`), a reading every 45 s while `GPS_ENABLED`.

## Candidate: device power state and battery calibration (2026-11-01)

- Schema v6 (additive): `ext_power` and `low_battery` per reading; battery-ADC capability and calibrated curve per device. Existing readings are untouched; the USB state of older readings is inferred.
- Readings on external power show *External power*, are shaded on the chart and are excluded from charge and drain estimates; estimates use only the current stretch on battery.
- Low-battery readings are audited and a silent device after one is shown as *Low-battery shutdown*.
- `GET /api/devices/{id}/sessions` lists sessions and their stretches on battery with how each ended; the device page can show any earlier session.
- Per-device calibration from a complete discharge (`POST/DELETE /api/devices/{id}/calibration`), audited and reversible.
- Firmware: reports USB power, low-battery cut-off with modem power-off and deep sleep, resumes on USB or recovered battery, and keeps the SSL profile verified in the field.

## Fix: battery remaining-time estimate (2026-10-27)

- The drain rate now averages the whole reporting session instead of the last two hours, with median-smoothed end points. On the flat LiPo plateau the previous window reported about 0.5 %/h and 130 h remaining for a session that was really draining about 1.75 %/h.

## Candidate: field device telemetry, phase 1 (2026-10-26)

- Schema v5 (additive): device registry, immutable telemetry and prepared monitoring rules.
- Device registration, one-time tokens stored as SHA-256, rotation and retirement with audit events.
- `POST /api/telemetry/ingest`: bearer-token authentication, 4 KB limit, plausibility checks, reporting sessions by boot identifier, idempotent duplicates, per-device rate limit and server-side dew point.
- Monitoring workspace: device list, registration, battery-endurance page with a self-hosted SVG chart (no CDN) and firmware settings.
- T-SIM7672G-S3 battery-test firmware, field notes and a device simulator; fictitious finished battery test in demo data.
- Validation errors with NaN/Infinity now return 422 instead of failing to serialize.

## Candidate: controlled quality workspace (2026-10-26)

- Responsive sidebar workspace, keyboard-accessible records, table search, evidence status, login, project setup and paginated audit history.
- First-ever inspection cohort metric, source-independent NCR restrictions, evidence-gated correction/acceptance/closure and final handover.
- Approved independent KC baselines, immutable revisions, atomic bounded CSV import, duplicate conflict handling and original-file provenance.
- Named local accounts with signed cookies and role checks; explicit demo mode; safe restart/reset defaults; request limits and decoded image validation.
- Requirement/ITP drafts and independent approval, new elements and manual audit NCRs.
- Version checks and serialized writes, additive schema migrations, indexes and batched dashboard reads.
- Timestamped event integrity chain, evidence-backed immutable ZIP handovers and verified online backup/restore tools.
- Updated pinned runtime dependencies, advisory checking, API/regression/restore/concurrency tests and headless desktop/mobile browser checks.

This candidate has not been certified or validated against a real project's approval matrix. Enterprise SSO, approved infrastructure deployment, monitoring/backup scheduling and project acceptance remain environment-specific work.
