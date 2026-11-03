# Security and deployment boundary

The default application mode is `authenticated` and startup fails unless named accounts and a session secret are configured. `QMS_MODE=demo` deliberately enables fictional identities through the role selector; never put confidential data in that mode. The base Compose file is explicitly a local demo and publishes only to loopback.

## Implemented controls

- Local named accounts, scrypt hashes, eight-hour signed HttpOnly/SameSite=Strict cookies; password changes revoke existing sessions for that account. Logout clears the browser cookie. There is no server-side session revocation list; a copied cookie remains valid until expiry/password change/secret rotation.
- Server-enforced roles and independent approval of draft baselines/requirements/ITPs in authenticated mode. No implicit privileged role for unknown demo identities.
- Private APIs, evidence, photos, dossiers, package downloads and OpenAPI schema require authentication outside demo mode.
- Custom same-origin write header and Origin validation; no permissive CORS. Set `QMS_PUBLIC_ORIGIN` behind HTTPS termination.
- Route maps load OpenStreetMap tiles directly in the viewer's browser (`img-src https://tile.openstreetmap.org`, origin-only referrer). The tile server therefore learns the viewer's IP address and the map area being viewed; remove that source from the CSP and the map degrades to the track and GPX export. Device positions are personal data when a device is carried by a person.
- Field devices: one exact route (`POST /api/telemetry/ingest`) bypasses user sessions and the same-origin header; it requires a per-device bearer token (random 256-bit, stored as SHA-256, shown once, rotatable, revoked on retirement), limits bodies to 4 KB, rejects foreign browser origins and throttles each device to one reading per 30 s. A token only appends readings for its own device: it cannot read data or change any other record. Firmware masks the token in its serial output; treat flashed devices as holding a credential.
- Login attempt throttling is bounded and process-local. Deploy one worker as documented; add gateway limits for broader protection.
- Bounded requests/files, actual image decoding, normalization, attachment-only PDF downloads, CSP, anti-framing and no-store responses.
- Reset is disabled unless explicitly enabled in demo mode. Authenticated mode forbids reset and reset-on-start. Restart preserves data by default.
- Pinned runtime graph (`requirements.lock`), automated advisory checking and Dependabot. Audit results are time-specific, not a permanent guarantee.

## Operator responsibilities

Use HTTPS. Keep secrets/account files outside Git; restrict filesystem permissions and back up credentials separately from the quality database. Protect backups, which contain complete project evidence. Review PDF files with an organization's approved malware scanner before operational use; the app is not a malware scanner. Configure data retention, project access boundaries and independent audit retention before processing real records.

Only trust the reverse proxy addresses you actually control. Do not use `--forwarded-allow-ips '*'`. Configure gateway controls and OS patching. The application does not ship enterprise SSO/MFA, antivirus, multi-project tenant isolation, encrypted backup storage or a legal retention policy.

Report security defects privately to the repository owner with affected revision, reproduction and impact. Do not put real passwords, session cookies, project documents or exploit traffic against a live deployment into public issues.
