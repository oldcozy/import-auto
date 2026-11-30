"""candidate_wish

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-30 11:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0011'
down_revision: Union[str, Sequence[str], None] = '0010'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('candidates', schema=None) as batch_op:
        batch_op.add_column(sa.Column('wish_status', sa.String(length=20), server_default='', nullable=False))
        batch_op.add_column(sa.Column('wish_checked_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('wish_price_cny', sa.Numeric(precision=12, scale=2), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('candidates', schema=None) as batch_op:
        batch_op.drop_column('wish_price_cny')
        batch_op.drop_column('wish_checked_at')
        batch_op.drop_column('wish_status')
