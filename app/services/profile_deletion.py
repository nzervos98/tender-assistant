"""Fast logical removal, followed by bounded, coordinated physical cleanup."""
from sqlalchemy import or_, text

from app.models import BackgroundJob, ClientProfile, TenderScore
from app.services.tender_cleanup import delete_unreferenced_tenders
from app.services.timezone import now_utc

DELETE_BATCH_SIZE = 250


def request_profile_deletion(db, profile, user_id):
    from app.services.job_queue import enqueue_job

    if db.get_bind().dialect.name == 'postgresql':
        db.execute(text("SET LOCAL lock_timeout = '2s'"))
    profile.deletion_pending = True
    profile.is_active = False
    db.flush()
    db.query(BackgroundJob).filter(
        BackgroundJob.profile_id == profile.id, BackgroundJob.status == 'queued',
    ).update({BackgroundJob.status: 'failed', BackgroundJob.error: 'Η εργασία ακυρώθηκε λόγω διαγραφής προφίλ.',
        BackgroundJob.finished_at: now_utc()}, synchronize_session=False)
    job, _ = enqueue_job(db, job_type='profile_delete', requested_by_user_id=user_id,
        payload={'target_profile_id': profile.id}, queue_name='maintenance')
    return job


def delete_profile_batch(db, profile_id):
    # Never wait behind a long writer transaction: yield the maintenance queue.
    if db.get_bind().dialect.name == 'postgresql':
        if not db.execute(text('SELECT pg_try_advisory_xact_lock(782461910)')).scalar():
            return {'deferred': True, 'reason': 'writer_busy'}
    profile = db.get(ClientProfile, profile_id)
    if profile is None:
        return {'deleted': True, 'scores_deleted': 0, 'tenders_deleted': 0}
    if not profile.deletion_pending:
        raise ValueError('Profile is not marked for deletion')
    blockers = db.query(BackgroundJob.id).filter(
        BackgroundJob.status == 'running',
        or_(BackgroundJob.profile_id == profile_id,
            (BackgroundJob.profile_id.is_(None) & BackgroundJob.job_type.in_(('ingest', 'rescore', 'signal_reconciliation')))),
    ).first()
    if blockers:
        return {'deferred': True, 'reason': 'active_job'}
    pdf_jobs = db.query(BackgroundJob).filter(
        BackgroundJob.status == 'running', BackgroundJob.job_type == 'pdf_analysis',
    ).all()
    if any(profile_id in (job.payload or {}).get('profile_ids', []) for job in pdf_jobs):
        return {'deferred': True, 'reason': 'active_pdf_job'}
    db.query(BackgroundJob).filter(
        BackgroundJob.profile_id == profile_id, BackgroundJob.status == 'queued',
    ).update({BackgroundJob.status: 'failed', BackgroundJob.error: 'Η εργασία ακυρώθηκε λόγω διαγραφής προφίλ.',
        BackgroundJob.finished_at: now_utc()}, synchronize_session=False)
    rows = db.query(TenderScore.id, TenderScore.tender_id).filter(
        TenderScore.profile_id == profile_id,
    ).order_by(TenderScore.id).limit(DELETE_BATCH_SIZE).all()
    if rows:
        db.query(TenderScore).filter(TenderScore.id.in_([row.id for row in rows])).delete(synchronize_session=False)
        db.flush()
    removed = delete_unreferenced_tenders(db, [row.tender_id for row in rows]) if rows else 0
    more = db.query(TenderScore.id).filter(TenderScore.profile_id == profile_id).first() is not None
    if not more:
        # Bulk deletion avoids loading the entire ORM relationship graph.
        db.query(ClientProfile).filter(ClientProfile.id == profile_id).delete(synchronize_session=False)
    return {'deleted': not more, 'deferred': more, 'scores_deleted': len(rows), 'tenders_deleted': removed}
