"""add language column to comics table

Revision ID: 20260207200000
Revises: 20260121172638
Create Date: 2026-02-07 20:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '20260207200000'
down_revision = '20260121172638'
branch_labels = None
depends_on = None


def upgrade():
    # Add language column to comics table with default value for existing rows
    # This handles both new columns and existing data safely
    op.add_column(
        'comics',
        sa.Column(
            'language',
            sa.String(length=10),
            nullable=False,
            server_default='id'  # Default 'id' for existing rows
        )
    )
    # After column is added, set server default to empty (already handled by migration)
    # This ensures new rows inserted without language param get 'id' as default


def downgrade():
    # Remove language column from comics table
    op.drop_column('comics', 'language')
