from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.jobs import ingest
from app.models import ClientProfile, Tender, TenderScore
from app.services.khmdhs_client import KhmdhsClient
from app.services.repository import upsert_tender


def setup_db(monkeypatch):
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    profile = ClientProfile(slug='phases', name='Phases', cpv_codes=['72000000-5'])
    db.add(profile)
    db.commit()
    @contextmanager
    def scope():
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
    monkeypatch.setattr(ingest, 'init_db', lambda: None)
    monkeypatch.setattr(ingest, 'session_scope', scope)
    monkeypatch.setattr(ingest, 'collect_cpv_codes', lambda *_args, **_kwargs: ['72000000-5'])
    monkeypatch.setattr(ingest, '_checkpoint_store', lambda _db: None)
    return db, profile


def raw(reference, **extra):
    return dict(referenceNumber=reference, title=reference, objectDetails=[{'cpvs': [{'key': '72000000-5', 'value': 'IT'}]}], **extra)


def test_all_kimdis_calls_precede_tender_writes(monkeypatch):
    db, profile = setup_db(monkeypatch)
    client = KhmdhsClient()
    calls = []
    def network(rows):
        def fetch(*_args, **_kwargs):
            assert db.query(Tender).count() == 0
            assert not any(isinstance(item, Tender) for item in db.new)
            calls.append('network')
            return rows
        return fetch
    monkeypatch.setattr(client, 'search_notices', network([raw('26PROC000000001')]))
    monkeypatch.setattr(client, 'search_cancelled_notices', network([]))
    monkeypatch.setattr(client, 'search_requests', network([raw('26REQ000000001', noticeRefNo=['26PROC000000002'])]))
    monkeypatch.setattr(client, 'search_resource', network([raw('26PROC000000002')]))
    monkeypatch.setattr(ingest, 'KhmdhsClient', lambda: client)
    result = ingest.run_ingest(profile_id=profile.id, days_back=3, send_email=False)
    assert len(calls) >= 4
    assert result['tenders'] == 2
    assert db.query(Tender).count() == 3


def test_reconciliation_preserves_existing_profile_markers(monkeypatch):
    db, profile = setup_db(monkeypatch)
    tender = upsert_tender(db, KhmdhsClient().normalize_record('request', raw('26REQ000000001')), ingest_run_id='initial')
    score = ingest.score_and_store(db, tender, profile, ingest_run_id='initial')
    db.commit()
    client = KhmdhsClient()
    monkeypatch.setattr(client, 'search_requests', lambda **_kwargs: [raw('26REQ000000001')])
    monkeypatch.setattr(ingest, 'KhmdhsClient', lambda: client)
    ingest.run_signal_reconciliation()
    db.refresh(score)
    assert score.is_new_in_latest_ingest
    assert score.last_seen_ingest_run_id == 'initial'
    assert score.first_seen_ingest_run_id == 'initial'
