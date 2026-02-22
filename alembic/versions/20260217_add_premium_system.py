"""Add premium system fields to users table

Revision ID: 20260217_add_premium_system
Revises: 20260217_add_is_private_column
Create Date: 2026-02-17 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '20260217_add_premium_system'
down_revision = '20260217_add_is_private_column'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add premium system columns to users table
    op.add_column('users', sa.Column('is_premium', sa.Boolean(), nullable=False, server_default='0'))
    op.add_column('users', sa.Column('premium_uses_remaining', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('users', sa.Column('premium_activated_at', sa.DateTime(timezone=True), nullable=True))
    
    # Create index for premium lookups
    op.create_index('idx_is_premium', 'users', ['is_premium'])
    op.create_index('idx_premium_activated_at', 'users', ['premium_activated_at'])


def downgrade() -> None:
    # Drop indexes
    op.drop_index('idx_premium_activated_at', table_name='users')
    op.drop_index('idx_is_premium', table_name='users')
    
    # Remove columns
    op.drop_column('users', 'premium_activated_at')
    op.drop_column('users', 'premium_uses_remaining')
    op.drop_column('users', 'is_premium')
