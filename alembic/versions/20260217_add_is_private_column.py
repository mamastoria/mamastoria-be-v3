"""add is_private column to comics table

Revision ID: 20260217_add_is_private
Revises: 20260217_create_comic_regenerate_history
Create Date: 2026-02-17 14:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '20260217_add_is_private'
down_revision = '20260217_create_comic_regenerate_history'
branch_labels = None
depends_on = None


def upgrade():
    # Add is_private column to comics table with default value False
    op.add_column(
        'comics',
        sa.Column(
            'is_private',
            sa.Boolean(),
            nullable=False,
            server_default='0'  # Default 0 (False) for existing rows
        )
    )
    # Create index for faster filtering
    op.create_index('idx_is_private', 'comics', ['is_private'])


def downgrade():
    # Remove index and column
    op.drop_index('idx_is_private', 'comics')
    op.drop_column('comics', 'is_private')
