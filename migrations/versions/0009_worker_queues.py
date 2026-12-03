"""Separate interactive and maintenance work."""
from alembic import op
import sqlalchemy as sa

revision = '0009_worker_queues'
down_revision = '0008_checkpoint_application'
branch_labels = None
depends_on = None


def upgrade():
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('background_jobs')}
    if 'queue_name' not in columns:
        op.add_column('background_jobs', sa.Column('queue_name', sa.String(20), server_default='interactive', nullable=False))
    # Scheduled work and all of its descendants belong to maintenance.
    bind = op.get_bind()
    rows = bind.execute(sa.text('SELECT id,job_type,profile_id,requested_by_user_id,payload FROM background_jobs')).mappings().all()
    import json
    maintenance = set()
    for row in rows:
        payload = row['payload'] or {}
        if isinstance(payload, str):
            payload = json.loads(payload)
        if row['job_type'] in ('cleanup', 'signal_reconciliation') or payload.get('scheduled') or (row['profile_id'] is None and row['requested_by_user_id'] is None and not payload.get('after_ingest_job_id') and row['job_type'] == 'rescore'):
            maintenance.add(row['id'])
    changed = True
    while changed:
        changed = False
        for row in rows:
            payload = row['payload'] or {}
            if isinstance(payload, str):
                payload = json.loads(payload)
            parent = payload.get('after_ingest_job_id') or payload.get('root_ingest_job_id')
            if parent in maintenance and row['id'] not in maintenance:
                maintenance.add(row['id'])
                changed = True
    for job_id in maintenance:
        bind.execute(sa.text("UPDATE background_jobs SET queue_name='maintenance' WHERE id=:id"), {'id': job_id})
    indexes = {i['name'] for i in sa.inspect(bind).get_indexes('background_jobs')}
    if 'ix_background_jobs_queue_name' not in indexes:
        op.create_index('ix_background_jobs_queue_name', 'background_jobs', ['queue_name'])


def downgrade():
    op.drop_index('ix_background_jobs_queue_name', table_name='background_jobs')
    op.drop_column('background_jobs', 'queue_name')
