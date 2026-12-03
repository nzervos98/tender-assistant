"""Repair initial-ingest markers only when no subsequent ingest intervened."""
import argparse

from sqlalchemy import text

from app.db import SessionLocal
from app.models import BackgroundJob, ClientProfile, SystemEvent, TenderScore
from app.services.activity import log_event
from app.services.ingest_markers import ingest_group_counts
from app.config import get_settings


def repair(db, profile_ids):
    if db.get_bind().dialect.name == 'postgresql':
        if not db.execute(text('SELECT pg_try_advisory_xact_lock(782461910)')).scalar():
            raise RuntimeError('A writer is active; retry after it finishes')
    outcomes = {}
    for profile_id in profile_ids:
        profile = db.get(ClientProfile, profile_id)
        if profile is None:
            raise ValueError(f'Profile {profile_id} not found')
        jobs = db.query(BackgroundJob).filter(
            BackgroundJob.profile_id == profile_id, BackgroundJob.job_type == 'ingest',
        ).order_by(BackgroundJob.created_at).all()
        if not jobs or (jobs[0].payload or {}).get('initial_profile_stage') != 'recent':
            raise ValueError(f'Profile {profile_id}: no initial chain found')
        root = jobs[0]
        if any(job.status != 'completed' for job in jobs):
            raise ValueError(f'Profile {profile_id}: incomplete ingest')
        if any((job.payload or {}).get('root_ingest_job_id') != root.id for job in jobs[1:]):
            raise ValueError(f'Profile {profile_id}: subsequent independent ingest exists')
        rescores = db.query(BackgroundJob).filter(
            BackgroundJob.profile_id == profile_id, BackgroundJob.job_type == 'rescore',
        ).all()
        followups = [job for job in rescores if (job.payload or {}).get('after_ingest_job_id') in {j.id for j in jobs}]
        if not followups or any(job.status != 'completed' for job in followups):
            raise ValueError(f'Profile {profile_id}: final rescore not complete')
        finish = max(job.finished_at for job in followups)
        events = db.query(SystemEvent).filter(SystemEvent.event_type == 'ingest').all()
        events = [event for event in events if (event.payload or {}).get('profile_id') == profile_id]
        if not events:
            raise ValueError(f'Profile {profile_id}: no ingest audit events')
        # A global ingest including this profile would supersede these markings.
        global_jobs = db.query(BackgroundJob).filter(
            BackgroundJob.job_type == 'ingest', BackgroundJob.profile_id.is_(None),
            BackgroundJob.created_at >= root.created_at,
        ).count()
        if global_jobs:
            raise ValueError('A later global ingest exists; manual review required')
        run_ids = {(event.payload or {}).get('ingest_run_id') for event in events} - {None}
        scores = db.query(TenderScore).filter(TenderScore.profile_id == profile_id).all()
        before = sum(bool(score.is_new_in_latest_ingest) for score in scores)
        for score in scores:
            if score.first_seen_ingest_run_id in run_ids or (
                score.first_seen_ingest_run_id is None and score.created_at <= finish
            ):
                score.is_new_in_latest_ingest = True
        db.flush()
        # Preserve historical run identifiers; refresh only the final summary.
        counts = ingest_group_counts(db, [profile], root.id, get_settings().match_threshold)
        from app.services.opportunity_status import is_tender_actionable
        notices = [score for score in scores if score.tender.source == 'khmdhs_notice']
        summary = counts[str(profile_id)]
        summary.update(tenders=len(notices), signals=len(scores) - len(notices), scores=len(notices),
            new_tenders=sum(bool(s.is_new_in_latest_ingest) and is_tender_actionable(s.tender) for s in notices),
            matches=sum(s.score >= get_settings().match_threshold and is_tender_actionable(s.tender) for s in notices))
        latest = max(events, key=lambda event: event.id)
        payload = {**latest.payload, **{key: summary[key] for key in ('tenders', 'signals', 'new_tenders', 'matches')}, 'per_profile': counts}
        latest.payload = payload
        jobs[-1].result = {**(jobs[-1].result or {}), **{key: payload[key] for key in ('tenders', 'signals', 'new_tenders', 'matches', 'per_profile')}}
        outcomes[profile_id] = {'before': before, 'after': sum(bool(s.is_new_in_latest_ingest) for s in scores), 'active_new': summary['new_tenders']}
    log_event(db, 'ingest_markers_repaired', 'Αποκατάσταση ενδείξεων αρχικής εισαγωγής', payload={'profiles': outcomes})
    return outcomes


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('profile_ids', nargs='+', type=int)
    args = parser.parse_args()
    with SessionLocal() as db:
        result = repair(db, args.profile_ids)
        db.commit()
        print(result)
