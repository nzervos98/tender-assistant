"""Track records applied atomically with reconciliation results."""
from alembic import op
import sqlalchemy as sa

revision = '0008_checkpoint_application'
down_revision = '0007_manual_watch_tracking'
branch_labels = None
depends_on = None


def upgrade():
    columns = {column['name'] for column in sa.inspect(op.get_bind()).get_columns('api_sync_checkpoints')}
    if 'applied_fingerprint' not in columns:
        op.add_column('api_sync_checkpoints', sa.Column('applied_fingerprint', sa.String(64), nullable=True))
    if 'applied_record_count' not in columns:
        op.add_column('api_sync_checkpoints', sa.Column('applied_record_count', sa.Integer(), server_default='0', nullable=False))


def downgrade():
    op.drop_column('api_sync_checkpoints', 'applied_record_count')
    op.drop_column('api_sync_checkpoints', 'applied_fingerprint')
