"""Bounded, authenticated local archives. No unencrypted dump is written to disk."""

import hashlib
import json
import os
import shutil
import tempfile
import time
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from cryptography.fernet import Fernet

from app.recovery import postgres
from app.storage.base import check_key, checked_read
from app.storage.local import LocalPictureStore

REPO = Path(__file__).resolve().parents[3]


def private_dir(path):
    if (
        not path.is_absolute()
        or path.resolve().is_relative_to(REPO)
        or path.is_symlink()
    ):
        raise ValueError("Choose an absolute private path outside the repo")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Require a private directory owned by the operator (0700)")


def publish(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name, path)  # Atomic publication without overwriting an earlier file.


def keyring(key, init=False):
    private_dir(key.parent)
    if init:
        publish(key, Fernet.generate_key())
    info = key.lstat()
    if (
        key.is_symlink()
        or not key.is_file()
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("Require a private encryption key (0600)")
    return Fernet(key.read_bytes())


def capture(db, store, folder, cipher):
    private_dir(folder)
    state, when, dump = postgres.snapshot(db)
    filename = "network-" + uuid4().hex + ".snbackup"
    manifest = dict(
        format=1,
        filename=filename,
        database=db["dbname"],
        snapshot=when,
        state=state,
        picture_hashes={},
    )
    buffer = BytesIO()
    with ZipFile(buffer, "w") as bundle:
        bundle.writestr("database.dump", dump)
        for key in state["pictures"]:
            check_key(key)
            blob = checked_read(store.get(key))
            if buffer.tell() + len(blob) > postgres.MAX_SIZE:
                raise ValueError("Backup exceeds local archive limit")
            manifest["picture_hashes"][key] = hashlib.sha256(blob).hexdigest()
            bundle.writestr(key, blob)
        bundle.writestr("manifest.json", json.dumps(manifest))
    if buffer.tell() > postgres.MAX_SIZE:
        raise ValueError("Backup exceeds local archive limit")
    path = folder / filename
    publish(path, cipher.encrypt(buffer.getvalue()))
    return path, manifest


def unpack(path, cipher):
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > 2 * postgres.MAX_SIZE
    ):
        raise ValueError("Invalid archive file")
    data = cipher.decrypt(path.read_bytes())
    with ZipFile(BytesIO(data)) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        if manifest["format"] != 1 or manifest["filename"] != path.name:
            raise ValueError("Unknown or renamed backup")
        keys = manifest["state"]["pictures"]
        if sorted(manifest["picture_hashes"]) != keys or sorted(
            bundle.namelist()
        ) != sorted(["manifest.json", "database.dump", *keys]):
            raise ValueError("Archive inventory mismatch")
        pictures = {}
        for key in keys:
            check_key(key)
            blob = checked_read(bundle.read(key))
            if hashlib.sha256(blob).hexdigest() != manifest["picture_hashes"][key]:
                raise ValueError("Picture mismatch")
            pictures[key] = blob
        return manifest, bundle.read("database.dump"), pictures


def recover(db, path, cipher, maintenance_user, keep_under=None):
    start = time.monotonic()
    manifest, dump, pictures = unpack(path, cipher)
    if keep_under is not None:
        private_dir(keep_under)
    root = Path(tempfile.mkdtemp(prefix="recovery_", dir=keep_under))
    success = False
    try:
        with postgres.fresh_database(
            db, maintenance_user, keep=keep_under is not None
        ) as target:
            actual = postgres.import_dump(target, dump)
            if actual != manifest["state"]:
                raise ValueError("Restored database failed inventory comparison")
            store = LocalPictureStore(root)
            for key in actual["pictures"]:
                store.put(key, pictures[key])
                if store.get(key) != pictures[key]:
                    raise ValueError("Restored picture failed comparison")
        success = True
        report = summary(manifest)
        report["restore_seconds"] = round(time.monotonic() - start, 3)
        if keep_under is not None:
            report.update(database=target["dbname"], picture_root=str(root))
        return report
    finally:
        if not success or keep_under is None:
            shutil.rmtree(root)


def summary(manifest):
    state = manifest["state"]
    return dict(
        snapshot=manifest["snapshot"],
        revision=state["revision"],
        tables=len(state["tables"]),
        rows=sum(x[0] for x in state["tables"].values()),
        pictures=len(state["pictures"]),
    )


def expired(folder, cipher, source, days, now=None):
    """Consider authenticated archives of this database only. Always retain the latest."""
    if days < 1:
        raise ValueError("Retention must be at least one day")
    cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
    copies = []
    for path in folder.glob("network-*.snbackup"):
        manifest, _, _ = unpack(path, cipher)
        if manifest["database"] == source:
            copies.append((datetime.fromisoformat(manifest["snapshot"]), path))
    return [path for when, path in sorted(copies)[:-1] if when < cutoff]
