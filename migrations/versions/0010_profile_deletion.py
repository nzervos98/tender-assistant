"""Allow safe asynchronous profile removal."""
from alembic import op
import sqlalchemy as sa

revision = '0010_profile_deletion'
down_revision = '0009_worker_queues'
branch_labels = None
depends_on = None


def upgrade():
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('client_profiles')}
    if 'deletion_pending' not in columns:
        op.add_column('client_profiles', sa.Column('deletion_pending', sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade():
    op.drop_column('client_profiles', 'deletion_pending')
