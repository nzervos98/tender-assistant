from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import ClientProfile, Tender, TenderScore
from app.services import rescore
from app.services.scoring import cpv_match_key, rule_score_tender


def test_rescore_batches_reads_and_preserves_user_fields(monkeypatch):
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    profile = ClientProfile(slug='batch', name='Batch', cpv_codes=['72000000-5'])
    tenders = [Tender(source='khmdhs_notice', source_reference=str(i), title=f'Tender {i}', cpv_codes=['72000000-5']) for i in range(25)]
    db.add_all([profile, *tenders])
    db.flush()
    saved = TenderScore(tender_id=tenders[0].id, profile_id=profile.id, user_status='saved', user_notes='Keep this', is_new_in_latest_ingest=False)
    db.add(saved)
    db.commit()
    monkeypatch.setattr(rescore, 'RESCORE_BATCH_SIZE', 10)
    selects = []

    def record(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith('SELECT'):
            selects.append(statement)

    event.listen(engine, 'before_cursor_execute', record)
    result = rescore.rescore_existing_tenders(db, profile_id=profile.id)
    event.remove(engine, 'before_cursor_execute', record)
    assert result['scores_updated'] == 25
    # Profile + count + 3 tender/score batches + terminating tender query.
    assert len(selects) <= 9
    assert saved.user_status == 'saved'
    assert saved.user_notes == 'Keep this'
    assert saved.is_new_in_latest_ingest is False
    for row in db.query(TenderScore).all():
        tender = db.get(Tender, row.tender_id)
        expected = rule_score_tender(tender, profile)
        assert row.score == expected.score
        assert row.reasons == expected.reasons[:20]
        assert row.cpv_match_type == cpv_match_key(tender, profile)
        if row.id != saved.id:
            assert row.is_new_in_latest_ingest is True


def test_scoring_skips_text_without_requirements(monkeypatch):
    from app.services import scoring

    tender = Tender(title='Text', cpv_codes=['72000000-5'], pdf_text='Large PDF')
    profile = ClientProfile(cpv_codes=['72000000-5'], required_certificates=[])
    monkeypatch.setattr(scoring, 'normalize_text', lambda _value: (_ for _ in ()).throw(AssertionError('unnecessary text processing')))
    result = scoring.rule_score_tender(tender, profile)
    assert result.score == 100
    assert result.cpv_match_type == 'exact_full'
