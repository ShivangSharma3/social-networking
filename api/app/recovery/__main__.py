"""Local PostgreSQL disaster-recovery CLI. Never restore over a running database."""

import argparse
import json
import time
from pathlib import Path

from app.recovery import archive, postgres
from app.storage import build_store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", type=Path, required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("init-key")
    actions.add_parser("backup").add_argument("directory", type=Path)
    for name in ("verify", "restore", "retention"):
        p = actions.add_parser(name)
        p.add_argument("--maintenance-user", default="postgres")
        if name == "retention":
            p.add_argument("directory", type=Path)
            p.add_argument("--days", type=int, required=True)
            p.add_argument("--apply", action="store_true")
        else:
            p.add_argument("file", type=Path)
            if name == "restore":
                p.add_argument("--under", type=Path, required=True)
    args = parser.parse_args()
    cipher = archive.keyring(args.key, init=args.action == "init-key")
    if args.action == "init-key":
        return {"key_created": True}
    db = postgres.connection()
    if args.action in ("verify", "restore"):
        return archive.recover(
            db, args.file, cipher, args.maintenance_user, getattr(args, "under", None)
        )
    if args.key.resolve().is_relative_to(args.directory.resolve()):
        raise ValueError("Keep the key outside the archive directory")
    if args.action == "backup":
        start = time.monotonic()
        path, manifest = archive.capture(db, build_store(), args.directory, cipher)
        return dict(
            file=str(path),
            backup_seconds=round(time.monotonic() - start, 3),
            **archive.summary(manifest),
        )
    archive.private_dir(args.directory)
    candidates = archive.expired(args.directory, cipher, db["dbname"], args.days)
    if args.apply and candidates:
        # Require a working newer restore before expiring anything.
        newer = []
        for path in args.directory.glob("network-*.snbackup"):
            manifest, _, _ = archive.unpack(path, cipher)
            if manifest["database"] == db["dbname"] and path not in candidates:
                newer.append((manifest["snapshot"], path))
        archive.recover(db, max(newer)[1], cipher, args.maintenance_user)
        for path in candidates:
            path.unlink()
    return dict(applied=args.apply, expired=[p.name for p in candidates])


if __name__ == "__main__":
    try:
        print(json.dumps(main(), indent=2))
    except Exception as exc:
        raise SystemExit(
            f"Recovery command failed ({type(exc).__name__}). Check permissions, tools, archive and key."
        ) from None
