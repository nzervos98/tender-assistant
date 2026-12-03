from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import BackgroundJob, ClientProfile, SystemEvent, Tender, TenderScore
from app.services.ingest_markers import ingest_group_counts
from app.services.scoring import rule_score_tender
from app.services.opportunity_status import is_tender_actionable
from app.services.tender_cleanup import delete_unreferenced_tenders
from app.services.write_lock import acquire_tender_write_lock


OPPORTUNITY_SOURCES = ('khmdhs_notice', 'khmdhs_request')
RESCORE_BATCH_SIZE = 250


def rescore_existing_tenders(
    db: Session,
    profile_id: Optional[int] = None,
    active_profiles_only: bool = True,
    ingest_run_id: str | None = None,
) -> dict[str, object]:
    """Recalculate relevance scores for tenders already stored in PostgreSQL.

    This intentionally does not call KIMDIS or download PDFs.
    It only reads the current tenders + profiles and rewrites TenderScore rows.
    Existing workflow status and user notes remain untouched. Reads and writes
    are batched; the caller still owns the single transaction.
    """
    acquire_tender_write_lock(db)
    profile_query = db.query(ClientProfile).filter(ClientProfile.deletion_pending.is_(False))
    if profile_id:
        profile_query = profile_query.filter(ClientProfile.id == profile_id)
    elif active_profiles_only:
        profile_query = profile_query.filter(ClientProfile.is_active.is_(True))
    if profile_id is None:
        active_jobs = db.query(BackgroundJob).filter(
            BackgroundJob.status.in_(('queued', 'running')), BackgroundJob.profile_id.isnot(None),
        ).all()
        initial_ids = {job.profile_id for job in active_jobs if
            (job.payload or {}).get('initial_profile_ingest')
            or (job.payload or {}).get('initial_profile_backfill')
            or (job.payload or {}).get('initial_profile_stage') == 'recent'}
        if initial_ids:
            profile_query = profile_query.filter(~ClientProfile.id.in_(initial_ids))
    profiles = profile_query.order_by(ClientProfile.name.asc()).all()

    # Only opportunity sources are rescored. Historical rows that may remain from
    # older installations must never turn into opportunities.
    tender_query = (
        db.query(Tender)
        .filter(Tender.source.in_(OPPORTUNITY_SOURCES))
    )
    total_tenders = tender_query.count()
    profile_ids = [profile.id for profile in profiles]
    threshold = get_settings().match_threshold
    updated = 0
    removed = 0
    orphan_candidates: set[int] = set()
    matches = 0
    high = 0

    last_id = 0
    while profiles:
        tenders = tender_query.filter(Tender.id > last_id).order_by(Tender.id).limit(RESCORE_BATCH_SIZE).all()
        if not tenders:
            break
        last_id = tenders[-1].id
        existing_scores = {
            (row.tender_id, row.profile_id): row
            for row in db.query(TenderScore).filter(
                TenderScore.tender_id.in_([tender.id for tender in tenders]),
                TenderScore.profile_id.in_(profile_ids),
            ).all()
        }
        for tender in tenders:
            for profile in profiles:
                rule = rule_score_tender(tender, profile)
                existing = existing_scores.get((tender.id, profile.id))
                if not rule.matched_cpv:
                    # Preserve explicit user work even outside the profile CPVs.
                    if existing is None:
                        continue
                    if existing.user_status == 'new' and not existing.user_notes:
                        db.delete(existing)
                        removed += 1
                        orphan_candidates.add(tender.id)
                        continue
                score = existing
                if score is None:
                    score = TenderScore(tender_id=tender.id, profile_id=profile.id)
                    db.add(score)
                data = {
                    'score': rule.score,
                    'rule_score': rule.score,
                    'matched_cpv': rule.matched_cpv,
                    'cpv_match_type': rule.cpv_match_type,
                    'matched_keywords': rule.matched_keywords,
                    'missing_requirements': rule.missing_requirements,
                    'reasons': rule.reasons[:20],
                    'recommended_action': rule.recommended_action,
                }
                for key, value in data.items():
                    setattr(score, key, value)
                if existing is None:
                    score.is_new_in_latest_ingest = True
                    if ingest_run_id:
                        score.first_seen_ingest_run_id = ingest_run_id
                        score.last_seen_ingest_run_id = ingest_run_id
                updated += 1
                actionable = tender.source == 'khmdhs_notice' and is_tender_actionable(tender)
                if actionable and rule.score >= threshold:
                    matches += 1
                if actionable and rule.score >= 75:
                    high += 1
        db.flush()

    db.flush()
    orphan_tenders_removed = delete_unreferenced_tenders(db, orphan_candidates) if orphan_candidates else 0
    ingest_summary = None
    if ingest_run_id:
        event = db.query(SystemEvent).filter(
            SystemEvent.event_type == 'ingest',
            SystemEvent.payload['ingest_run_id'].as_string() == ingest_run_id,
        ).order_by(SystemEvent.id.desc()).first()
        if event is not None:
            counts = ingest_group_counts(db, profiles, ingest_run_id, threshold)
            ingest_summary = {**event.payload, 'per_profile': counts,
                'tenders': sum(item['tenders'] for item in counts.values()),
                'signals': sum(item['signals'] for item in counts.values()),
                'new_tenders': sum(item['new_tenders'] for item in counts.values()),
                'matches': sum(item['matches'] for item in counts.values())}
            event.payload = ingest_summary
    return {
        **({'ingest_summary': ingest_summary} if ingest_summary is not None else {}),
        'profiles': len(profiles),
        'tenders': total_tenders,
        'scores_updated': updated,
        'scores_removed': removed,
        'orphan_tenders_removed': orphan_tenders_removed,
        'matches': matches,
        'high': high,
    }
