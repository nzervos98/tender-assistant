"""Conservative coordination of destructive browser actions with worker jobs."""
from app.models import BackgroundJob


def conflicting_jobs(db, profile_ids, tender_id=None):
    profile_ids = set(profile_ids)
    jobs = db.query(BackgroundJob).filter(BackgroundJob.status.in_(('queued', 'running'))).all()
    conflicts = []
    for job in jobs:
        payload = job.payload or {}
        scoped = job.profile_id in profile_ids
        global_work = job.profile_id is None and job.job_type in {'ingest', 'rescore', 'signal_reconciliation', 'cleanup'}
        deleting = job.job_type == 'profile_delete' and payload.get('target_profile_id') in profile_ids
        pdf = job.job_type == 'pdf_analysis' and (
            (tender_id is not None and payload.get('tender_id') == tender_id)
            or bool(profile_ids.intersection(payload.get('profile_ids') or []))
        )
        if scoped or global_work or deleting or pdf:
            conflicts.append(job)
    return conflicts
