from alembic import context

from app import models  # noqa: F401 - register all tables
from app.db.base import metadata
from app.db.database import engine


def migrate(conn):
    context.configure(connection=conn, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    migrate(connection)
else:
    with engine.connect() as conn:
        migrate(conn)
