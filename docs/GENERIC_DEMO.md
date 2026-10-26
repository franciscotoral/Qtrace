# Generic civil infrastructure portfolio

The example programme covers bridges, tunnels, foundations and ground improvement. All seeded identities, locations, drawing codes, measurements and approvals are synthetic. Real standard identifiers are educational references, not proof of compliance or project acceptance. Values must not be adopted as engineering design criteria.

No project, client or contractor endorses this independent prototype. New user uploads and entries are not automatically anonymised: review them before public sharing. Historical Git commits and previously downloaded packages/screenshots can retain the earlier example names.

## Existing demo upgrade

Pulling the code does not rewrite existing records, audit hashes or approved packages. Preserve the old database and switch this demo to a fresh path. Do not use this procedure to migrate real project records.

On the demo server, after pulling the branch, create a systemd override:

```bash
install -d /etc/systemd/system/qtrace.service.d
cat > /etc/systemd/system/qtrace.service.d/generic-demo.conf <<'EOF'
[Service]
Environment=QMS_DB=/opt/qtrace/data/civil-demo.sqlite
Environment=QMS_UPLOADS=/opt/qtrace/data/civil-demo-uploads
EOF
systemctl daemon-reload
systemctl restart qtrace
curl --fail http://127.0.0.1:8010/api/health
```

The existing qms.sqlite and uploads remain untouched. The new database seeds automatically on first start in demo mode. Repeating the procedure preserves the new database. The environment file must not override these database paths. Check the Elements screen for DEMO- codes and generic locations before sharing. Previously approved packages stay with their original database; they are not relabelled.
