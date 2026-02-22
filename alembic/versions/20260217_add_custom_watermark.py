"""Add custom watermark path to users table

Revision ID: 20260217_add_custom_watermark
Revises: 20260217_add_premium_system
Create Date: 2026-02-17 10:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '20260217_add_custom_watermark'
down_revision = '20260217_add_premium_system'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add custom watermark column to users table
    op.add_column('users', sa.Column('custom_watermark_path', sa.String(), nullable=True))
    
    # Create index for quick lookup
    op.create_index('idx_custom_watermark_path', 'users', ['custom_watermark_path'])


def downgrade() -> None:
    # Drop index
    op.drop_index('idx_custom_watermark_path', table_name='users')
    
    # Remove column
    op.drop_column('users', 'custom_watermark_path')
