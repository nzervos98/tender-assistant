"""Run manually against PostgreSQL; all data lives in a temporary test schema."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from contextlib import contextmanager
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.db import Base
from app.models import AppUser, BackgroundJob, ClientProfile, Tender, TenderScore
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
        from app.jobs import ingest
        client = khmdhs_client.KhmdhsClient()
        cpv = '72000000-5'
        with sessions() as db:
            profile = ClientProfile(slug='phases', name='Phases', cpv_codes=[cpv])
            db.add(profile)
            db.commit()
            profile_id = profile.id

        @contextmanager
        def scope():
            with sessions() as db:
                yield db
                db.commit()

        def network(reference=None):
            def fetch(*_args, **_kwargs):
                with sessions() as probe:
                    assert probe.execute(text('SELECT pg_try_advisory_xact_lock(782461910)')).scalar(), 'Writer lock held during KIMDIS fetch'
                    assert probe.query(Tender).count() == 0
                return [] if reference is None else [{'referenceNumber': reference, 'title': reference,
                    'objectDetails': [{'cpvs': [{'key': cpv, 'value': 'IT'}]}]}]
            return fetch

        with patch.object(ingest, 'init_db', lambda: None), patch.object(ingest, 'session_scope', scope), \
             patch.object(ingest, 'KhmdhsClient', lambda: client), \
             patch.object(ingest, 'collect_cpv_codes', lambda *_args, **_kwargs: [cpv]), \
             patch.object(ingest, '_checkpoint_store', lambda _db: None), \
             patch.object(client, 'search_notices', network('26PROC000000001')), \
             patch.object(client, 'search_cancelled_notices', network()), \
             patch.object(client, 'search_requests', network('26REQ000000001')):
            result = ingest.run_ingest(profile_id=profile_id, days_back=3, send_email=False)
            assert result['tenders'] == 1
        print('PostgreSQL ingest phases passed: no writer lock during network, successful atomic application')
        from app.services.profile_deletion import request_profile_deletion, delete_profile_batch
        with sessions() as db:
            db.query(BackgroundJob).filter(BackgroundJob.status == 'running').update({BackgroundJob.status: 'completed'})
            pending, _ = enqueue_job(db, job_type='ingest', profile_id=profile_id)
            db.commit()
            pending_id = pending.id
        with sessions() as writer:
            acquire_tender_write_lock(writer)
            with sessions() as db:
                profile = db.get(ClientProfile, profile_id)
                deletion = request_profile_deletion(db, profile, None)
                db.commit()
                assert db.get(BackgroundJob, pending_id).status == 'failed'
                assert delete_profile_batch(db, profile_id)['reason'] == 'writer_busy'
        with sessions() as db:
            result = delete_profile_batch(db, profile_id)
            db.commit()
            assert result['deleted']
            assert db.get(ClientProfile, profile_id) is None
        print('PostgreSQL deletion passed: immediate logical removal, nonblocking cleanup, physical removal')
        from app.services.admin_cleanup import execute_admin_cleanup
        from app.main import delete_tender
        with sessions() as db:
            user = AppUser(username='cleanup-smoke', password_hash='x', role='user')
            profile = ClientProfile(slug='cleanup-smoke', name='Cleanup smoke', owner=user)
            tender = Tender(source='khmdhs_notice', source_reference='cleanup-smoke', title='Cleanup smoke')
            db.add_all([user, profile, tender, TenderScore(profile=profile, tender=tender)])
            db.commit()
            profile_id, tender_id = profile.id, tender.id
            request = type('Request', (), {'state': type('State', (), {'current_user': user})()})()
            with sessions() as writer:
                acquire_tender_write_lock(writer)
                try:
                    execute_admin_cleanup(db, 'profile', profile_id)
                except RuntimeError:
                    db.rollback()
                else:
                    raise AssertionError('Admin cleanup must yield to active writer')
                response = delete_tender(request, tender_id, return_to='/kimdis', db=db)
                assert 'delete_error=busy' in response.headers['location']
                assert db.query(TenderScore).filter_by(tender_id=tender_id).count() == 1
            execute_admin_cleanup(db, 'profile', profile_id)
            db.commit()
            assert db.query(TenderScore).filter_by(profile_id=profile_id).count() == 0
            assert db.get(ClientProfile, profile_id) is not None
        print('PostgreSQL admin cleanup passed: busy writer rejection without partial deletion, safe retry')
        print('PostgreSQL smoke checks passed: queue isolation, shared API clock, transaction writer exclusion')
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


if __name__ == '__main__':
    main()
