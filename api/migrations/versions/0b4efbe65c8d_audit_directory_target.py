"""audit directory target

Revision ID: 0b4efbe65c8d
Revises: 074dd4ea9772
Create Date: 2026-12-26 15:20:25.225072

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0b4efbe65c8d"
down_revision: Union[str, Sequence[str], None] = "074dd4ea9772"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("admin_events", sa.Column("target_id", sa.Uuid(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("admin_events", "target_id")
