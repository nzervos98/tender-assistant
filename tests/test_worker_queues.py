import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import BackgroundJob
from app.services.job_queue import enqueue_job, claim_next_job, recover_interrupted_jobs
from app.services.khmdhs_client import SharedAdaptiveRateLimiter
from app.jobs.scheduler import global_rescore_due
from app.services.timezone import now_utc
from datetime import timedelta
from app.models import Tender


def session():
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def test_workers_claim_only_their_own_queue():
    db = session()
    maintenance, _ = enqueue_job(db, job_type='ingest', payload={'scheduled': True})
    interactive, _ = enqueue_job(db, job_type='rescore', payload={'after_profile_save': True})
    db.commit()
    assert claim_next_job(db, 'interactive').id == interactive.id
    assert claim_next_job(db, 'interactive') is None
    assert claim_next_job(db, 'maintenance').id == maintenance.id
    assert recover_interrupted_jobs(db, 'interactive') == 1
    assert maintenance.status == 'running'
    assert interactive.status == 'queued'


def test_followup_routing_can_be_inherited_without_a_user_id():
    db = session()
    followup, _ = enqueue_job(db, job_type='rescore', payload={'after_ingest_job_id': 'parent'}, queue_name='interactive')
    continuation, _ = enqueue_job(db, job_type='ingest', payload={'continuation': True}, queue_name='maintenance')
    assert followup.queue_name == 'interactive'
    assert continuation.queue_name == 'maintenance'


def test_manual_request_promotes_waiting_maintenance_job():
    db = session()
    scheduled, _ = enqueue_job(db, job_type='ingest', payload={'scheduled': True})
    db.commit()
    existing, created = enqueue_job(db, job_type='ingest', payload={'manual': True}, queue_name='interactive')
    assert not created
    assert existing.id == scheduled.id
    assert existing.queue_name == 'interactive'


def test_shared_limiter_never_falls_back_when_postgres_fails(monkeypatch):
    class BrokenSession:
        def get_bind(self):
            return type('Bind', (), {'dialect': type('Dialect', (), {'name': 'postgresql'})()})()
        def execute(self, *_args, **_kwargs):
            raise RuntimeError('database unavailable')
        def rollback(self):
            pass
        def close(self):
            pass

    monkeypatch.setattr('app.services.khmdhs_client.SessionLocal', BrokenSession)
    limiter = SharedAdaptiveRateLimiter(300)
    with pytest.raises(RuntimeError, match='request was not sent'):
        limiter._reserve()


def test_maintenance_has_a_lower_local_rate(monkeypatch):
    settings = type('Settings', (), {'worker_role': 'maintenance', 'khmdhs_maintenance_requests_per_minute': 60})()
    monkeypatch.setattr('app.services.khmdhs_client.get_settings', lambda: settings)
    limiter = SharedAdaptiveRateLimiter(300)
    assert limiter.base_interval == .2
    assert limiter.local.base_interval == 1


def test_periodic_global_rescore_skips_unchanged_data():
    db = session()
    assert global_rescore_due(db)
    job, _ = enqueue_job(db, job_type='rescore', payload={'scheduled': True})
    job.status = 'completed'
    job.started_at = now_utc()
    db.commit()
    assert not global_rescore_due(db)
    db.add(Tender(source='khmdhs_notice', source_reference='changed', title='Changed', updated_at=now_utc() + timedelta(seconds=1)))
    db.commit()
    assert global_rescore_due(db)
