"""add chat_message trip event type

Revision ID: 843d27abc511
Revises: eab1e998cca5
Create Date: 2026-07-10 19:51:08.734048

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '843d27abc511'
down_revision: Union[str, Sequence[str], None] = 'eab1e998cca5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("ALTER TYPE trip_event_type ADD VALUE IF NOT EXISTS 'chat_message'")


def downgrade() -> None:
    """Downgrade schema."""
    # Postgres has no ALTER TYPE ... DROP VALUE — removing an enum value requires
    # recreating the type, which isn't worth doing for a downgrade path. No-op.
    pass
