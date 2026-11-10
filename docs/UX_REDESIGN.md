# QTrace UX/UI phase 1 — October 2026

This is a usability-focused change set on `feat/ux-workspace-2026-10`. It does not change inspection acceptance rules, engineering authority, audit events, backend permissions or the persistence schema.

## Implemented

- **Role worklist on the dashboard.** Shows open NCR decisions relevant to the acting role, the next required decision, overdue deadlines, and direct record links. This is a **role-based** list, not a personal-ownership or notification system.
- **NCR register search and filters.** Code/title/element search; status, severity, source, decisions awaiting the current role, and overdue records. A clear action, live result count and empty state are provided.
- **Mobile NCR records and navigation.** On narrow screens the NCR table becomes accessible linked record cards. The eight-item horizontal navigation is replaced by an expandable menu with keyboard Escape support and appropriate expanded state.
- **Inspection validation and feedback.** Inspection notes must be entered before submission; passing requires supporting evidence; saving displays progress; error recovery revalidates the form. Existing server validations and required evidence rules remain authoritative.
- **Project setup shortcuts.** In-page navigation to the main setup sections, without disrupting their forms.
- **Rig CSV preflight.** Checks client-side file size and the required six-column header before enabling upload. The existing atomic server-side validation is unchanged; this preliminary check cannot certify the content of CSV rows.
- **Browser regression checks.** Tests cover dashboard worklist, filtering, mobile menu, form state, setup shortcuts and CSV preflight in addition to existing workflow checks.

## UX principles

1. Give field teams a clear next action while retaining requirement → ITP → inspection → NCR → evidence traceability.
2. Distinguish restrictions, approvals, accepted inspections and documentary completeness.
3. Preserve server-side authority: no simulated decision or local validation should bypass technical controls.
4. Keep the interface useful on narrow mobile screens without horizontal navigation over eight modules.
5. Keep original document metadata, revisions and audit evidence untouched.

## Follow-up work (not included)

- Validated per-person assignments, notifications, and saved user preferences.
- Full visual accessibility assessment (WCAG), testing with actual field users and devices, and localized date/time display.
- Complex inspection form wizard, photographic previews and offline evidence capture.
- Real project multi-tenancy, enterprise SSO/MFA, and a Swedish/Spanish localization workflow.
- Richer telemetry interactions, rules approval, monitoring alerts and an extended evidence export experience.

## Verification

GitHub Actions runs `pytest`, Ruff, dependency audit, Playwright browser workflows, and a Docker health check. Confirm the latest branch run passes before merging. Do not treat passing tests as acceptance against real OL31 contractual limits.


## Phase 2 — Midnight/teal design system (November 2026)

- Added `app/static/dashboard-theme.css`, a responsive dark-navy/teal visual layer over the existing CSS. Uses native HTML/CSS, not generated screenshots or an additional frontend framework.
- Added a four-stage quality lifecycle on the dashboard, with real links to Elements, Requirements, NCRs and delivery records. These are navigational links, **not** steps that approve work.
- Added **handover readiness**: number/percentage of elements satisfying existing server-calculated readiness rules. This is not an ISO-compliance score or an OL31 progress claim.
- Added a **technical monitoring snapshot** using `/api/devices` (active, reporting, stale/shutdown devices, with a link to a session). Failure to load monitoring does not hide the main dashboard. Device-health telemetry is not used as construction acceptance evidence.
- Kept the existing battery/endurance chart and device-detail views, inspection/NCR worklist, roles, audit workflow, server validation, project demo banner and mobile navigation.
- Extended the Playwright dashboard smoke test to assert that the lifecycle links and dashboard insight panels render.

### Display/data integrity

The visual concepts illustrated a hypothetical QTrace dashboard. The implementation does not copy illustrative figures (e.g. 96.4% compliance or 1,287 inspections) into the app. Actual counts are sourced from QTrace API endpoints and still refer to the explicitly fictitious reference dataset. The generated concept images are **not** evidence of product functionality.

### Verification

Run the repository's existing pytest, Ruff, Playwright and Docker CI checks. Check contrast, mobile scrolling, kiosk-size layouts and the browser's real rendering before production deployment. No acceptance rules or backend tables have been modified in this workstream.
