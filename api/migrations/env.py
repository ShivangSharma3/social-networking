from alembic import context

from app import models  # noqa: F401 - register all tables
from app.db.base import metadata
from app.db.database import engine

with engine.connect() as conn:
    context.configure(connection=conn, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
