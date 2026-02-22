"""Create comic_regenerate_history table

Revision ID: 20260217_create_comic_regenerate_history
Revises: 20260207200000_add_language_to_comics
Create Date: 2026-02-17 10:00:00.000000

Tracks all attempts to regenerate comic videos with different narrator languages.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '20260217_create_comic_regenerate_history'
down_revision = '20260207200000_add_language_to_comics'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Create comic_regenerate_history table
    op.create_table(
        'comic_regenerate_history',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('comic_id', sa.Integer(), nullable=False),
        sa.Column('triggered_by', sa.Integer(), nullable=True),
        sa.Column('old_language', sa.String(length=10), nullable=True),
        sa.Column('new_language', sa.String(length=10), nullable=False),
        sa.Column('status', sa.String(length=50), nullable=False, server_default='QUEUED'),
        sa.Column('task_id', sa.String(length=500), nullable=True),
        sa.Column('triggered_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('video_started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('video_completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('retry_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('success', sa.Boolean(), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('error_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(['comic_id'], ['comics.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['triggered_by'], ['users.id_users'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id')
    )
    
    # Create indices
    op.create_index('ix_comic_regenerate_history_comic_id', 'comic_regenerate_history', ['comic_id'], unique=False)
    op.create_index('ix_comic_regenerate_history_triggered_by', 'comic_regenerate_history', ['triggered_by'], unique=False)
    op.create_index('ix_comic_regenerate_history_status', 'comic_regenerate_history', ['status'], unique=False)
    op.create_index('ix_comic_regenerate_history_created_at', 'comic_regenerate_history', ['created_at'], unique=False)
    op.create_index('ix_comic_regenerate_history_task_id', 'comic_regenerate_history', ['task_id'], unique=False)


def downgrade() -> None:
    # Drop indices
    op.drop_index('ix_comic_regenerate_history_task_id', table_name='comic_regenerate_history')
    op.drop_index('ix_comic_regenerate_history_created_at', table_name='comic_regenerate_history')
    op.drop_index('ix_comic_regenerate_history_status', table_name='comic_regenerate_history')
    op.drop_index('ix_comic_regenerate_history_triggered_by', table_name='comic_regenerate_history')
    op.drop_index('ix_comic_regenerate_history_comic_id', table_name='comic_regenerate_history')
    
    # Drop table
    op.drop_table('comic_regenerate_history')
