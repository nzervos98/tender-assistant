"""Run manually against PostgreSQL; all data lives in a temporary test schema."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.db import Base
from app.models import BackgroundJob
from app.services import khmdhs_client
from app.services.job_queue import enqueue_job, claim_next_job
from app.services.write_lock import acquire_tender_write_lock


def main():
    url = get_settings().database_url
    admin = create_engine(url)
    schema = 'worker_smoke_' + uuid4().hex
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={'options': f'-csearch_path={schema}'})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        Base.metadata.create_all(engine)
        with sessions() as db:
            enqueue_job(db, job_type='ingest', payload={'manual': True})
            enqueue_job(db, job_type='rescore', payload={'scheduled': True})
            db.commit()

        def claim(role):
            with sessions() as db:
                job = claim_next_job(db, role)
                return job.queue_name

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(claim, ['interactive', 'maintenance'])) == ['interactive', 'maintenance']
        with sessions() as db:
            assert db.query(BackgroundJob).filter_by(status='running').count() == 2

        khmdhs_client.SessionLocal = sessions
        def reserve(_):
            return khmdhs_client.SharedAdaptiveRateLimiter(300)._reserve()
        with ThreadPoolExecutor(max_workers=2) as pool:
            delays = sorted(pool.map(reserve, range(2)))
        assert delays[1] >= .15, delays

        with sessions() as first, sessions() as second:
            acquire_tender_write_lock(first)
            assert not second.execute(text('SELECT pg_try_advisory_xact_lock(782461910)')).scalar()
            first.rollback()
            assert second.execute(text('SELECT pg_try_advisory_xact_lock(782461910)')).scalar()
        print('PostgreSQL smoke checks passed: queue isolation, shared API clock, transaction writer exclusion')
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


if __name__ == '__main__':
    main()
