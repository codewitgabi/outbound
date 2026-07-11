"""seed locations

Revision ID: eab1e998cca5
Revises: 153ba9056df6
Create Date: 2026-07-10 19:41:41.747742

"""
import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from api.v1.utils.location_seed_data import LOCATIONS

# revision identifiers, used by Alembic.
revision: str = 'eab1e998cca5'
down_revision: Union[str, Sequence[str], None] = '153ba9056df6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


locations_table = sa.table(
    "locations",
    sa.column("id", sa.Uuid()),
    sa.column("iata_code", sa.String()),
    sa.column("city", sa.String()),
    sa.column("country", sa.String()),
    sa.column("region", sa.String()),
)


def upgrade() -> None:
    """Upgrade schema."""
    op.bulk_insert(
        locations_table,
        [{**row, "id": uuid.uuid4()} for row in LOCATIONS],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(locations_table.delete())
