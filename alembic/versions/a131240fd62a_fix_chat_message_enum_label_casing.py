"""fix chat_message enum label casing

Revision ID: a131240fd62a
Revises: 843d27abc511
Create Date: 2026-07-10 19:57:01.580595

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a131240fd62a'
down_revision: Union[str, Sequence[str], None] = '843d27abc511'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # The prior migration added the enum label lowercase ('chat_message'), but
    # SQLAlchemy's Enum type stores Python enum *member names* (all other
    # trip_event_type labels are uppercase, e.g. 'STATUS_CHANGED') — correct it.
    op.execute("ALTER TYPE trip_event_type RENAME VALUE 'chat_message' TO 'CHAT_MESSAGE'")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("ALTER TYPE trip_event_type RENAME VALUE 'CHAT_MESSAGE' TO 'chat_message'")
