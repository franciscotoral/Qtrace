"""Create/update a named account in a private local JSON file; passwords never echo."""

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.security import password_hash  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("username")
    parser.add_argument("--name", required=True)
    parser.add_argument(
        "--role", required=True, choices=["inspector", "quality", "engineer"]
    )
    args = parser.parse_args()
    password = getpass.getpass("Password (12+ characters): ")
    if len(password) < 12 or password != getpass.getpass("Repeat password: "):
        parser.error("Passwords must match and contain at least 12 characters")
    users = (
        json.loads(args.file.read_text(encoding="utf-8")) if args.file.exists() else {}
    )
    users[args.username] = {
        "name": args.name,
        "role": args.role,
        "password_hash": password_hash(password),
    }
    args.file.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.file.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        json.dump(users, output, indent=2)
    temporary.replace(args.file)
    print("Account saved. Existing sessions for this account are revoked.")


if __name__ == "__main__":
    main()
