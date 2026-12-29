"""Serialize migration jobs and refuse schema-changing rollbacks."""

import argparse
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text


def config():
    cfg = Config()
    cfg.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[1] / "migrations")
    )
    return cfg


def head(cfg):
    heads = ScriptDirectory.from_config(cfg).get_heads()
    if len(heads) != 1:
        raise RuntimeError("Expected exactly one Alembic head")
    return heads[0]


def release(engine, rollback=False):
    cfg = config()
    expected = head(cfg)
    with engine.begin() as conn:
        if not conn.scalar(text("SELECT pg_try_advisory_xact_lock(550019, 1)")):
            raise RuntimeError("Another release holds the migration lock")
        cfg.attributes["connection"] = conn
        current = MigrationContext.configure(conn).get_current_heads()
        if rollback and current != (expected,):
            raise RuntimeError(
                "Rollback requires a matching schema. Use a forward fix."
            )
        if not rollback and current != (expected,):
            command.upgrade(cfg, "head")
        if MigrationContext.configure(conn).get_current_heads() != (expected,):
            raise RuntimeError("Unexpected revision after migration")
        command.check(cfg)
    print("Verified schema", expected)


if __name__ == "__main__":
    from app.db.database import engine

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    release(engine, args.rollback)
