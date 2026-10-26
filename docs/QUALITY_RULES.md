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
