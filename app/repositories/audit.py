import uuid
from collections.abc import Iterable

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import AuditLog

# Arbitrary constant key for pg_advisory_xact_lock; serializes writers so the chain stays linear.
_CHAIN_LOCK_KEY = 7_265_001


def lock_chain(db: Session) -> None:
    """Held until the transaction ends, so the next writer sees this transaction's rows as the latest."""
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CHAIN_LOCK_KEY})


def latest_hash(db: Session) -> str | None:
    return db.scalar(select(AuditLog.hash).order_by(AuditLog.id.desc()).limit(1))


def latest_for_job(db: Session, job_id: uuid.UUID) -> AuditLog | None:
    return db.scalar(select(AuditLog).where(AuditLog.job_id == job_id).order_by(AuditLog.id.desc()).limit(1))


def iter_chain(db: Session) -> Iterable[AuditLog]:
    return db.scalars(select(AuditLog).order_by(AuditLog.id))


def add(db: Session, row: AuditLog) -> None:
    db.add(row)
    db.flush()
