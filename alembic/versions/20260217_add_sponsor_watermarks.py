"""Add sponsor watermarks support

Revision ID: 20260217_add_sponsor_watermarks
Revises: 20260217_add_custom_watermark
Create Date: 2026-02-17 11:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '20260217_add_sponsor_watermarks'
down_revision = '20260217_add_custom_watermark'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Create sponsor_watermarks table
    op.create_table(
        'sponsor_watermarks',
        sa.Column('id_sponsor', sa.Integer(), nullable=False),
        sa.Column('sponsor_name', sa.String(), nullable=False),
        sa.Column('sponsor_code', sa.String(), nullable=False),
        sa.Column('description', sa.String(), nullable=True),
        sa.Column('logo_url', sa.String(), nullable=False),
        sa.Column('logo_path', sa.String(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='1'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('created_by', sa.String(), nullable=True),
        sa.PrimaryKeyConstraint('id_sponsor'),
        sa.UniqueConstraint('sponsor_code'),
    )
    
    # Create indexes on sponsor_watermarks
    op.create_index('ix_sponsor_watermarks_sponsor_name', 'sponsor_watermarks', ['sponsor_name'])
    op.create_index('ix_sponsor_watermarks_sponsor_code', 'sponsor_watermarks', ['sponsor_code'])
    op.create_index('ix_sponsor_watermarks_is_active', 'sponsor_watermarks', ['is_active'])
    
    # Add sponsor_watermark_id column to users
    op.add_column('users', sa.Column('sponsor_watermark_id', sa.Integer(), nullable=True))
    
    # Create foreign key for sponsor_watermark_id
    op.create_foreign_key(
        'fk_users_sponsor_watermark_id',
        'users', 'sponsor_watermarks',
        ['sponsor_watermark_id'], ['id_sponsor'],
        ondelete='SET NULL'
    )
    
    # Add premium system columns to users
    op.add_column('users', sa.Column('is_premium', sa.Boolean(), nullable=False, server_default='0'))
    op.add_column('users', sa.Column('premium_uses_remaining', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('users', sa.Column('premium_activated_at', sa.DateTime(timezone=True), nullable=True))
    
    # Create indexes for new user columns
    op.create_index('ix_users_sponsor_watermark_id', 'users', ['sponsor_watermark_id'])
    op.create_index('ix_users_is_premium', 'users', ['is_premium'])
    op.create_index('ix_users_premium_activated_at', 'users', ['premium_activated_at'])


def downgrade() -> None:
    # Drop foreign key
    op.drop_constraint('fk_users_sponsor_watermark_id', 'users', type_='foreignkey')
    
    # Drop indexes
    op.drop_index('ix_users_premium_activated_at', table_name='users')
    op.drop_index('ix_users_is_premium', table_name='users')
    op.drop_index('ix_users_sponsor_watermark_id', table_name='users')
    
    # Remove columns
    op.drop_column('users', 'premium_activated_at')
    op.drop_column('users', 'premium_uses_remaining')
    op.drop_column('users', 'is_premium')
    op.drop_column('users', 'sponsor_watermark_id')
    
    # Recreate custom_watermark_path column
    op.add_column('users', sa.Column('custom_watermark_path', sa.String(), nullable=True))
    op.create_index('idx_custom_watermark_path', 'users', ['custom_watermark_path'])
    
    # Drop sponsor_watermarks table
    op.drop_index('ix_sponsor_watermarks_is_active', table_name='sponsor_watermarks')
    op.drop_index('ix_sponsor_watermarks_sponsor_code', table_name='sponsor_watermarks')
    op.drop_index('ix_sponsor_watermarks_sponsor_name', table_name='sponsor_watermarks')
    op.drop_table('sponsor_watermarks')
