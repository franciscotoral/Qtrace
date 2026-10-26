"""Atomic audit entries with a verifiable hash chain (not administrator-proof)."""

import hashlib
import json
from datetime import datetime, timezone


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def digest(previous, values):
    return hashlib.sha256(
        (
            previous
            + json.dumps(
                values, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            )
        ).encode()
    ).hexdigest()


def log(con, user, entity, entity_id, action, detail, payload=None):
    previous = con.execute(
        "SELECT hash FROM events WHERE hash != '' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    previous = previous[0] if previous else ""
    values = {
        "ts": now_iso(),
        "actor": user["name"],
        "actor_id": user.get("username", user["key"]),
        "entity": entity,
        "entity_id": entity_id,
        "action": action,
        "detail": detail,
        "payload": json.dumps(payload or {}, sort_keys=True, ensure_ascii=False),
    }
    con.execute(
        "INSERT INTO events(ts,actor,actor_id,entity,entity_id,action,detail,payload,previous_hash,hash) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (*values.values(), previous, digest(previous, values)),
    )


def verify(con):
    previous = ""
    checked = 0
    for row in con.execute("SELECT * FROM events WHERE hash != '' ORDER BY id"):
        values = {
            k: row[k]
            for k in (
                "ts",
                "actor",
                "actor_id",
                "entity",
                "entity_id",
                "action",
                "detail",
                "payload",
            )
        }
        if row["previous_hash"] != previous or row["hash"] != digest(previous, values):
            return {"valid": False, "checked": checked, "failed_event": row["id"]}
        previous = row["hash"]
        checked += 1
    legacy = con.execute("SELECT COUNT(*) FROM events WHERE hash='' ").fetchone()[0]
    return {
        "valid": True,
        "checked": checked,
        "legacy_unverified": legacy,
        "head": previous,
    }
