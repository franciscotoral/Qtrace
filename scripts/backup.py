"""SQLite online backup and verified restore into a NEW directory only."""

import argparse
import hashlib
import json
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path


def backup(database, uploads, output):
    database, uploads, output = Path(database), Path(uploads), Path(output)
    if output.exists():
        raise ValueError("Refusing to overwrite a backup")
    with tempfile.TemporaryDirectory() as temporary:
        snapshot = Path(temporary) / "qms.sqlite"
        with (
            closing(
                sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
            ) as source,
            closing(sqlite3.connect(snapshot)) as target,
        ):
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Database integrity check failed")
            if target.execute("PRAGMA foreign_key_check").fetchall():
                raise ValueError("Foreign key check failed")
            photos = [
                r[0]
                for r in target.execute(
                    "SELECT photo FROM inspections WHERE photo IS NOT NULL"
                )
                if not target.execute(
                    "SELECT 1 FROM evidence WHERE id=?", (r[0],)
                ).fetchone()
            ]
        files = {"qms.sqlite": snapshot.read_bytes()}
        for name in photos:
            path = (uploads / name).resolve()
            if path.parent != uploads.resolve() or not path.is_file():
                raise ValueError("Missing or unsafe legacy photo: " + name)
            files["uploads/" + name] = path.read_bytes()
        manifest = {
            name: hashlib.sha256(content).hexdigest() for name, content in files.items()
        }
        with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as archive:
            for name, content in files.items():
                archive.writestr(name, content)
            archive.writestr("backup-manifest.json", json.dumps(manifest, indent=2))
    return manifest


def restore(archive_path, destination):
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError(
            "Restore destination must not exist; never overwrite a live database"
        )
    with zipfile.ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("backup-manifest.json"))
        if "qms.sqlite" not in manifest:
            raise ValueError("Backup is missing its database")
        if sum(info.file_size for info in archive.infolist()) > 2 * 1024**3:
            raise ValueError("Backup exceeds supported 2 GB restore size")
        for name, expected in manifest.items():
            target = (destination / name).resolve()
            if not target.is_relative_to(destination) or name.startswith(("/", "\\")):
                raise ValueError("Unsafe backup path")
            if hashlib.sha256(archive.read(name)).hexdigest() != expected:
                raise ValueError("Backup checksum mismatch: " + name)
        # Validate the database before creating the destination.
        with tempfile.TemporaryDirectory() as temporary:
            db = Path(temporary) / "check.sqlite"
            db.write_bytes(archive.read("qms.sqlite"))
            with closing(sqlite3.connect(db)) as con:
                if (
                    con.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                    or con.execute("PRAGMA foreign_key_check").fetchall()
                ):
                    raise ValueError("Restored database failed integrity checks")
        destination.mkdir(parents=True)
        for name in manifest:
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(name))
        (destination / "uploads").mkdir(exist_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("database")
    create.add_argument("uploads")
    create.add_argument("output")
    recover = sub.add_parser("restore")
    recover.add_argument("archive")
    recover.add_argument("destination")
    args = parser.parse_args()
    if args.command == "create":
        backup(args.database, args.uploads, args.output)
        print("Verified backup created")
    else:
        restore(args.archive, args.destination)
        print(
            "Verified restore complete; point a stopped application at the new directory"
        )
