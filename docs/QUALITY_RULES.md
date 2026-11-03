# Quality decisions and acceptance criteria

QTrace is a prototype, not a certified QMS or a statement of compliance with any real project contract. All seeded engineering references and limits are fictitious.

## Inspection and NCR decisions

1. A pending hold point blocks later activities. An active blocking NCR also restricts its affected activity, regardless of whether it originated from an inspection, an audit or rig data.
2. A failed inspection requires explanatory notes and creates a linked NCR. All inspections require notes; a successful inspection also requires a linked evidence file.
3. Containment is recorded by an inspector or quality. Engineering approves disposition and explicit acceptance conditions.
4. Quality records correction, cause and preventive action, with supporting evidence. Rejected work requires explicit replacement confirmation. Re-inspection remains unavailable until this step is complete.
5. A successful acceptance inspection is linked to applicable active NCRs. For repair, rework, replacement, other dispositions and concessions, the inspector must verify the recorded engineering conditions. QTrace records this human decision; it does not interpret engineering prose or automatically prove physical compliance.
6. Closing an activity NCR requires its current successful acceptance inspection, linked verification evidence and an effectiveness statement. A project-level audit finding uses documentary evidence rather than a nonexistent inspection.
7. Final element release requires every preceding activity and its evidence, with no open element NCRs. Handover approval additionally checks the final activity's evidence.

Releasing a product and verifying a corrective action are separate decisions. A successfully accepted activity may allow subsequent work while its NCR awaits effectiveness verification; final handover still waits for closure.

## Rig data

- An engineer approves a separately registered design revision. The current approved baseline supplies depth, binder and tolerances; CSV design values are checked for agreement, never adopted as authority.
- Design revisions and imported measurements are immutable. Earlier imports retain their original baseline reference. A new baseline does not silently reassess historical measurements.
- Each KC ITP identifies its production review activity by `check_kind`, not by its position in the list.
- CSV: UTF-8 (optional BOM), comma separator; normalized unique headers; 1–5,000 rows, maximum 2 MB.
- Empty identifiers, unknown columns, malformed dates, non-finite/non-positive/out-of-range numbers, duplicate identifiers within a file, design mismatches and conflicting existing measurements reject the entire import. Identical existing measurements are skipped.
- On success, retain original CSV bytes, SHA-256, importer, approved design revision and rule version. Out-of-tolerance measurements generate one linked blocking NCR per import.
- Depth and binder are process checks, not substitutes for field strength testing, calibration or settlement monitoring. The major/minor classification remains a demonstration rule (depth shortfall >0.5 m or binder <85%). A real pilot requires approved classification rules.
- A conflicting measurement is not overwritten. A formal measurement-amendment workflow is still a future extension; retain the original record and resolve the discrepancy through the project's approved process.

## Field devices and telemetry

Phase 1 records device health (battery voltage, signal, uptime). It informs operations and does not accept or reject work.

- Quality or Engineering registers a device with a unique identifier, optional element and expected report interval (60 s–24 h). A random token is shown once; QTrace keeps only its SHA-256. Rotating issues a new token and invalidates the old one. Retiring is permanent and stops ingestion. Each of these actions is an audit event.
- Ingest accepts JSON readings up to 4 KB with `Authorization: Bearer <token>` (or a `token` field for modem firmware without custom headers; both must agree if both are sent). The server timestamp (UTC) is authoritative; the device clock is not used.
- Plausibility limits reject the whole reading: battery 2000–5000 mV (0 means not measured), CSQ 0–31 or 99, surface −40…125 °C, air −40…85 °C, humidity 0–100 %. Non-finite numbers and unknown fields are rejected.
- A reporting session starts when the random `boot_id` changes, or, for firmware without it, when both uptime and sequence decrease. Session starts are audit events. A repeated sequence number in the current session is acknowledged as a duplicate without storing it; an older missing number arriving late is rejected. Readings closer than 30 s (`QMS_TELEMETRY_MIN_INTERVAL_S`) are refused.
- Readings are immutable and never edited or deleted through the API.
- Status: *reporting* if the last reading is within 2.4 × the interval, otherwise *no recent data*. Missed reports count gaps longer than two intervals. For a battery endurance test, the duration of the last session is the result.
- Battery % is interpolated from the device curve (generic LiPo open-circuit curve until calibrated) and the drain rate is the average over the current stretch on battery (median of the first and last five readings, at least one hour of data), because the flat middle of the LiPo curve makes short recent windows understate the drain; both are estimates, not fuel-gauge measurements.

### Power state, low-battery shutdown and calibration

- **External power.** Firmware sends `ext_power`. For older readings it is inferred: a device that has reported a battery ADC value and then reports none is on USB, because the T-SIM boards disconnect the battery divider while USB is connected. Readings on external power have no battery voltage, are shaded on the chart and never enter charge or drain estimates.
- **Stretches on battery.** Drain rate and remaining time use only the current stretch on battery (since the last reading on external power), so charging periods inside a session cannot distort them. Each session lists its stretches and how each ended: plugged in, device stopped (the next session began), low-battery cut-off, or still on battery.
- **Low battery.** A reading with `low_battery` is an audit event; when no newer reading arrives the device is shown as *Low-battery shutdown*.
- **Calibration.** Quality or Engineering can replace the generic LiPo curve with the device's own curve, built from one stretch on battery that ran until the device stopped (at least 30 readings, 6 h and a 0.3 V drop). Charge remaining is taken as the fraction of that run's time still to go, which is valid for an always-on device at a steady report interval; voltage is smoothed with a seven-reading median and the curve is forced to be monotonic. The source session, readings, voltages, author and time are stored, the change is an audit event, and the generic curve can be restored. Calibrate again whenever firmware, report interval or load changes. Stored readings are never altered; only their displayed estimate changes.

### Positions

Readings may carry a GNSS fix (`lat`, `lon`, `alt_m`, `speed_kmh`, `gnss_sats`). Positions are stored as received, never smoothed or corrected; distance is the sum of great-circle segments between consecutive fixes, so GNSS scatter while standing still adds a few metres. A position records where the device was, not where an activity took place, and is not evidence of location for acceptance purposes unless the project defines it so.

### Phase 2 design (schema prepared, not yet active)

`monitoring_rules` holds revisioned limits per element and metric, approved independently like design baselines. Dew point is computed on the server (Magnus, a = 17.62, b = 243.12 °C) when air temperature and humidity are sent; the steel-coating margin is surface temperature minus dew point (ISO 8502-4 practice: at least 3 °C). Planned behaviour: a metric outside an approved rule for its sustain time opens one blocking `sensor_data` NCR on the monitored activity; data gaps during a monitored activity count as missing evidence; readings are never re-evaluated against later rules; handover packages include the period's readings and excursions with SHA-256. Sensor calibration and metrological traceability remain the project's responsibility.

## Evidence and delivery

Evidence can be a PDF or an actual decoded JPEG/PNG/WebP image. Images are normalized to JPEG without client metadata. Limits: 8 MB per file, 20 million image pixels, 10 MB total HTTP request.

Evidence bytes live in SQLite so they participate in the same transaction and online backup. Files are linked to the relevant activity or NCR. Hashes detect byte changes. File presence is not proof that its contents are sufficient: the named reviewer remains responsible for checking relevance, measurements and approval conditions. PDF inspection is limited to basic format validation; downloads are attachments, and there is no antivirus integration.

Legacy passed inspections without documents remain incomplete for handover. Quality may supplement their evidence; the original decision is retained and a new audit event records the later attachment. Seed data is never given fabricated evidence during migration.

Handover approval produces an immutable, numbered ZIP (maximum 100 MB source files), with an HTML index, a JSON manifest containing inspections, requirements/ITP references, NCR decisions, design revisions and KC measurements, original CSVs and evidence files. Each file and the entire package have SHA-256 checksums. The printable HTML dossier is a live summary; the ZIP is the frozen delivery record. New project events do not alter an older package.

## Indicators

- First attempt passed: first-ever inspection for each element/activity pair, restricted to pairs whose first inspection date is within the last 30 days. Re-inspection success does not improve this indicator. No cohort returns null.
- Activity completeness: accepted current activities / total activities. Evidence completeness is shown separately.
- Handover readiness: all activities accepted, evidence complete, zero open element NCRs. Ready does not mean already approved.
- Average close time: elapsed calendar time for closed NCRs; no business-day calendar.
- KC tolerance percentage: original measurements within their original approved limits. Later NCR closure does not rewrite measurement conformity.

## Record revisions and concurrency

New requirements and ITPs are drafts until approved. Named authenticated reviewers cannot approve their own drafts. Demo role switching explicitly simulates this separation. `supersedes_id` links revisions; existing elements/inspections retain original references. New elements can select only an approved ITP of the matching type. Changes to the approved baseline of existing physical work require an explicit project decision; no silent reassignment is provided.

Writes acquire a SQLite `BEGIN IMMEDIATE` transaction before checking state. NCR updates also require `expected_version`; stale decisions return 409. Commit occurs before returning the response. Busy writers return a retriable conflict.

New timestamps are UTC with microsecond precision. Legacy timestamps have no recorded zone and are preserved; do not use their apparent precision as evidence of historical chronology. Audit events include named identity, changes and a hash chain. This detects changes relative to a trusted chain head, but cannot defeat a privileged administrator who rewrites the whole database. Preserve independent backups/chain heads.
