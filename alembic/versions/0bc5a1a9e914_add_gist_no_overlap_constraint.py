"""add_gist_no_overlap_constraint

Revision ID: 0bc5a1a9e914
Revises: 2d0a6466d9d3
Create Date: 2026-08-21 00:32:05.184218

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0bc5a1a9e914'
down_revision: Union[str, Sequence[str], None] = '2d0a6466d9d3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: Add btree_gist extension and EXCLUDE USING gist constraint."""
    # 1. Enable btree_gist extension (required for = operators on UUID and INT inside GiST index)
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")

    # 2. Add GiST Exclusion Constraint to prevent double-booking for the same staff member
    # '[)' represents half-open interval [start, end), allowing back-to-back adjacent bookings
    op.execute("""
        ALTER TABLE appointments
        ADD CONSTRAINT no_overlapping_staff_appointments
        EXCLUDE USING gist (
            tenant_id WITH =,
            user_id WITH =,
            tstzrange(start_time, end_time, '[)') WITH &&
        )
        WHERE (status NOT IN ('CANCELLED', 'RESCHEDULED'));
    """)


def downgrade() -> None:
    """Downgrade schema: Drop GiST Exclusion Constraint."""
    op.execute("ALTER TABLE appointments DROP CONSTRAINT IF EXISTS no_overlapping_staff_appointments;")
