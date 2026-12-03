import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import AppUser, BackgroundJob, ClientProfile, Tender, TenderScore
from app.services import job_queue, profile_deletion
from app.services.profile_deletion import request_profile_deletion, delete_profile_batch
from app.main import _visible_profiles_query


def setup_db():
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    user = AppUser(username='delete-test', password_hash='x', role='user')
    profile = ClientProfile(slug='delete', name='Delete', owner=user)
    other = ClientProfile(slug='keep', name='Keep', owner=user)
    orphan = Tender(source='khmdhs_notice', source_reference='orphan', title='Orphan')
    shared = Tender(source='khmdhs_notice', source_reference='shared', title='Shared')
    db.add_all([user, profile, other, orphan, shared])
    db.flush()
    db.add_all([TenderScore(profile=profile, tender=orphan), TenderScore(profile=profile, tender=shared), TenderScore(profile=other, tender=shared)])
    db.commit()
    return db, factory, user, profile, other, orphan, shared


def test_request_is_logical_and_cancels_only_queued_jobs():
    db, _, user, profile, other, _, _ = setup_db()
    queued, _ = job_queue.enqueue_job(db, job_type='ingest', profile_id=profile.id)
    running, _ = job_queue.enqueue_job(db, job_type='rescore', profile_id=profile.id)
    running.status = 'running'
    db.commit()
    deletion = request_profile_deletion(db, profile, user.id)
    db.commit()
    db.refresh(queued)
    assert profile.deletion_pending and not profile.is_active
    assert queued.status == 'failed'
    assert running.status == 'running'
    assert db.query(TenderScore).filter_by(profile_id=profile.id).count() == 2
    assert deletion.queue_name == 'maintenance'
    assert [p.id for p in _visible_profiles_query(db, user).all()] == [other.id]
    with pytest.raises(ValueError):
        job_queue.enqueue_job(db, job_type='ingest', profile_id=profile.id)


def test_cleanup_yields_for_running_work_then_deletes_in_batches(monkeypatch):
    db, _, user, profile, other, orphan, shared = setup_db()
    target_id, orphan_id, shared_id = profile.id, orphan.id, shared.id
    running, _ = job_queue.enqueue_job(db, job_type='ingest', payload={'scheduled': True})
    running.status = 'running'
    request_profile_deletion(db, profile, user.id)
    db.commit()
    assert delete_profile_batch(db, target_id)['reason'] == 'active_job'
    running.status = 'completed'
    db.commit()
    monkeypatch.setattr(profile_deletion, 'DELETE_BATCH_SIZE', 1)
    first = delete_profile_batch(db, target_id)
    db.commit()
    assert first['deferred']
    assert db.query(ClientProfile).filter_by(id=target_id).count() == 1
    second = delete_profile_batch(db, target_id)
    db.commit()
    assert second['deleted']
    assert db.query(ClientProfile).filter_by(id=target_id).count() == 0
    assert db.get(Tender, orphan_id) is None
    assert db.get(Tender, shared_id) is not None
    assert db.query(TenderScore).filter_by(profile_id=other.id).count() == 1


def test_orphan_scoped_job_cannot_become_global(monkeypatch):
    captured = {}
    job = BackgroundJob(id='orphan-job', job_type='ingest', profile_id=None, lock_key='ingest:profile:42')
    monkeypatch.setattr(job_queue, 'run_ingest', lambda **kwargs: pytest.fail('must not run as global'))
    monkeypatch.setattr(job_queue, '_complete', lambda job_id, **kwargs: captured.update(kwargs))
    job_queue.execute_job(job)
    assert 'error' in captured


def test_profile_deleted_during_fetch_is_not_written(monkeypatch):
    from contextlib import contextmanager
    from app.jobs import ingest

    db, _, _, profile, _, _, _ = setup_db()
    @contextmanager
    def scope():
        yield db
        db.commit()
    def fetch(*args, **kwargs):
        profile.deletion_pending = True
        profile.is_active = False
        db.commit()
        return lambda: pytest.fail('fetched records must not be applied to deleted profile')
    monkeypatch.setattr(ingest, 'init_db', lambda: None)
    monkeypatch.setattr(ingest, 'session_scope', scope)
    monkeypatch.setattr(ingest, 'ingest_khmdhs', fetch)
    result = ingest.run_ingest(profile_id=profile.id, recent_notices_only=True, send_email=False)
    assert result['reason'] == 'profile_deleted'


def test_delete_endpoint_hides_profile_without_inline_cleanup(monkeypatch):
    from starlette.requests import Request
    from fastapi import HTTPException
    import app.main as main

    db, _, user, profile, other, _, _ = setup_db()
    monkeypatch.setattr(main, 'current_user_from_request', lambda _request: user)
    request = Request({'type': 'http', 'method': 'POST', 'path': '/profiles/delete', 'headers': []})
    response = main.profile_delete(request, profile.id, db)
    assert response.status_code == 303
    assert profile.deletion_pending
    assert db.query(TenderScore).filter_by(profile_id=profile.id).count() == 2
    with pytest.raises(HTTPException) as exc:
        main.profile_delete(request, other.id, db)
    assert exc.value.status_code == 400
