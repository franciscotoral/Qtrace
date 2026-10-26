# Deployment, backup and recovery

## Local interview demo

Python 3.12 or newer. From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe scripts/demo.py
```

On Linux/macOS use `.venv/bin/python` instead. Open http://127.0.0.1:8010. The launcher explicitly selects demo mode and enables its reset button; it does not erase data on restart. Demo users and approvals are simulated.

```bash
docker compose up -d --build
```

Compose is also an explicit demo, bound to 127.0.0.1:8010. Reset is disabled there by default. To reset a disposable demo, temporarily set `QMS_ALLOW_RESET=1` and use the Quality role. An optional `DEMO_RESET_TOKEN` additionally requires `X-Reset-Token`; the browser button cannot supply this secret. Never enable reset for real data.

## Authenticated deployment

Start with a separate, empty data volume/directory. Reusing a demo database does not turn its fictitious records or approvals into real evidence.

Create individual accounts; the utility prompts for passwords without echoing them:

```bash
python scripts/accounts.py /private/qtrace/users.json quality1 --name "Quality reviewer" --role quality
python scripts/accounts.py /private/qtrace/users.json engineer1 --name "Design reviewer" --role engineer
python scripts/accounts.py /private/qtrace/users.json inspector1 --name "Site inspector" --role inspector
```

Set these through your private environment/secret manager (never commit their values):

| Variable | Authenticated deployment |
|---|---|
| `QMS_MODE` | `authenticated` (application default) |
| `QMS_USERS_FILE` | Absolute path to the private account JSON |
| `QMS_SESSION_SECRET` | Random secret of at least 32 characters; rotate to revoke all sessions |
| `QMS_PUBLIC_ORIGIN` | Exact origin, e.g. `https://quality.example.com`, without a path |
| `QMS_COOKIE_SECURE` | `1` (default); `0` only for isolated local HTTP tests |
| `RESET_ON_START` | `0`; `1` is forbidden in authenticated mode |
| `QMS_ALLOW_RESET` | `0`; authenticated mode always rejects reset |
| `QMS_DB` | Writable SQLite path (Docker default `/data/qms.sqlite`) |
| `QMS_UPLOADS` | Legacy photo directory (new evidence is in SQLite) |
| `QMS_TELEMETRY_MIN_INTERVAL_S` | Minimum spacing between readings from one device; default `30` |

Generate a secret locally with `python -c "import secrets; print(secrets.token_urlsafe(48))"` and store it privately. Do not paste it into chat, logs or Git.

```bash
docker compose -f docker-compose.yml -f docker-compose.auth.yml up -d --build
```

The authenticated override requires `QMS_USERS_FILE`, `QMS_SESSION_SECRET` and `QMS_PUBLIC_ORIGIN` in the host environment. The account file is mounted read-only as a Compose secret. Ensure UID 10001 can read that mounted file without granting broad host access; file-backed secret permissions vary by Compose/host. Verify sign-in before exposing the service.

Configure the domain in `deploy/Caddyfile` or `deploy/nginx.conf`. Caddy obtains HTTPS certificates; nginx's provided HTTP template requires Certbot/TLS configuration before real use. The app port remains loopback-only. Set the same HTTPS origin in the app so write-origin checks work behind TLS termination. Trust forwarded headers only from explicitly controlled proxy addresses if needed.

## systemd alternative

Install the repository at `/opt/qtrace`, create a dedicated `qtrace` service account, create its virtual environment, install `requirements.lock`, and make `/opt/qtrace/data` writable by that account. Keep application source read-only to the service user. Place the private environment in `/etc/qtrace/environment` and the accounts file in a location readable by `qtrace` but not other users. The provided service reads that environment and grants writes only to `/opt/qtrace/data`.

Install `deploy/qtrace.service`, run `systemctl daemon-reload`, then `systemctl enable --now qtrace`. Use `journalctl -u qtrace` for diagnostics. Keep one Uvicorn worker; write serialization and login throttling are designed for this deployment size.

## Field devices

Register each device in **Monitoring** and copy its one-time token into the firmware (`firmware/README.md`). Devices post to `https://<your origin>/api/telemetry/ingest`; no proxy change is needed because the route is under the existing site. Keep the proxy body limit; device readings are under 4 KB. If a token is exposed or a device is lost, rotate or retire it immediately. Without hardware, `scripts/simulate_device.py` sends the same requests.

## Health and observability

`GET /api/health` verifies database readability and expected schema version. It is deliberately unauthenticated and exposes no quality records. It does not prove successful writes, available disk headroom or complete backups. Monitor disk space, process restarts, HTTP errors, latency and backup freshness externally.

Access logs include request ID, method, path, status and elapsed milliseconds. They omit query parameters, request bodies, credentials and document contents. Protect logs because record IDs and paths can still be operationally sensitive.

## Backup and tested restore

The online backup uses SQLite's backup API, validates integrity/foreign keys and includes any referenced legacy photos. New evidence, original imports and handover packages are already in the database. For the first migration from an older deployment, stop writes before backing up. The utility below expects the new schema; preserve a raw copy of the old database and uploads before first upgrade.

```bash
python scripts/backup.py create data/qms.sqlite data/uploads /backups/qtrace-2026-10-26.backup.zip
python scripts/backup.py restore /backups/qtrace-2026-10-26.backup.zip /recovery/qtrace-2026-10-26
```

Restore refuses an existing destination, verifies checksums and database integrity, then writes a new directory. Stop the app and point `QMS_DB`/`QMS_UPLOADS` at that restored directory. Verify health, sign-in, a known inspection, its file download and a handover package before returning to service. Keep accounts and session secrets separately; they are intentionally excluded from quality-data backups.

Schedule backups using the organization's approved scheduler, copy them to protected independent storage and rehearse restore. The repository supplies the verified utility, not an installed backup schedule or remote storage service. Maximum supported restore archive expansion is 2 GB; larger databases need an operational backup plan.

## Upgrade and rollback

1. Back up and record the application commit/image plus schema version.
2. Install pinned dependencies/build the candidate image; run API, browser and security checks.
3. Stop the old app, start one new process; additive migrations run during startup. Records are preserved, and missing evidence remains visibly missing.
4. Verify health, sign-in, critical workflows and backups.
5. Roll back by restoring the matching pre-upgrade backup to a new directory and running its matching application version. Never run older code against a newer schema.

## Verification commands

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q --cov=app --cov-report=term-missing --cov-fail-under=85
python -m ruff check app scripts tests --select E9,F
python -m pip_audit -r requirements.lock --no-deps --disable-pip
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python scripts/ui_smoke.py
```

The browser check uses an isolated local server/database and headless Chromium; on Windows it uses installed Edge. It writes screenshots/logs into ignored `test-results/`. Docker build/health checks run separately in GitHub Actions.
