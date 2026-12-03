"""Serialize tender/score writers while allowing independent network fetches."""
from sqlalchemy import text


def acquire_tender_write_lock(db):
    if db.get_bind().dialect.name != 'postgresql':
        return
    transaction = db.get_transaction()
    if transaction is not None and db.info.get('tender_write_transaction') is transaction:
        return
    db.execute(text('SELECT pg_advisory_xact_lock(782461910)'))
    db.info['tender_write_transaction'] = db.get_transaction()


def try_tender_write_lock(db):
    """Browser mutations must yield instead of waiting behind worker writes."""
    if db.get_bind().dialect.name != 'postgresql':
        return True
    transaction = db.get_transaction()
    if transaction is not None and db.info.get('tender_write_transaction') is transaction:
        return True
    acquired = bool(db.execute(text('SELECT pg_try_advisory_xact_lock(782461910)')).scalar())
    if acquired:
        db.info['tender_write_transaction'] = db.get_transaction()
    return acquired
