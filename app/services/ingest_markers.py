"""Profile-scoped markers and counters for a complete multi-job ingest."""
from sqlalchemy import case, func, or_

from app.models import SystemEvent, Tender, TenderScore
from app.services.opportunity_status import actionable_tender_clause
from app.services.write_lock import acquire_tender_write_lock


def begin_ingest_group(db, profile_ids, run_id):
    acquire_tender_write_lock(db)
    already_applied = db.query(SystemEvent.id).filter(
        SystemEvent.event_type == 'ingest',
        SystemEvent.payload['ingest_run_id'].as_string() == run_id,
    ).first()
    if already_applied is None:
        db.query(TenderScore).filter(TenderScore.profile_id.in_(profile_ids)).update(
            {TenderScore.is_new_in_latest_ingest: False}, synchronize_session=False,
        )
        db.query(Tender).update({Tender.is_new_in_latest_ingest: False}, synchronize_session=False)
        db.flush()


def ingest_group_counts(db, profiles, run_id, threshold):
    notice = Tender.source == 'khmdhs_notice'
    active = actionable_tender_clause()
    new = TenderScore.is_new_in_latest_ingest.is_(True)
    columns = [
        TenderScore.profile_id,
        func.sum(case((notice, 1), else_=0)),
        func.sum(case((Tender.source == 'khmdhs_request', 1), else_=0)),
        func.sum(case((notice & active & new, 1), else_=0)),
        func.sum(case((notice & active & (TenderScore.score >= threshold), 1), else_=0)),
    ]
    rows = db.query(*columns).join(Tender).filter(
        TenderScore.profile_id.in_([p.id for p in profiles]),
        or_(TenderScore.last_seen_ingest_run_id == run_id, TenderScore.first_seen_ingest_run_id == run_id),
    ).group_by(TenderScore.profile_id).all()
    by_id = {row[0]: row for row in rows}
    result = {}
    for profile in profiles:
        row = by_id.get(profile.id, (profile.id, 0, 0, 0, 0))
        result[str(profile.id)] = dict(profile_id=profile.id, profile_name=profile.name,
            tenders=int(row[1] or 0), signals=int(row[2] or 0), new_tenders=int(row[3] or 0),
            scores=int(row[1] or 0), matches=int(row[4] or 0))
    return result
