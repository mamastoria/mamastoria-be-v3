"""Add videos JSON column to comics table

Revision ID: add_videos_column
Revises: (blank)
Create Date: 2026-02-17

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'add_videos_column'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add videos column to comics table
    op.add_column('comics', sa.Column('videos', postgresql.JSON(astext_type=sa.Text()), nullable=True, server_default='{}'))
    
    # Set default for existing rows
    op.execute("UPDATE comics SET videos = '{}' WHERE videos IS NULL")


def downgrade() -> None:
    op.drop_column('comics', 'videos')
