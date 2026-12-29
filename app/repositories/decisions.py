"""Rows behind the release decision: vision results, the mandate, and human approvals."""
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Approval, Mandate, Verification


def latest_verification(db: Session, job_id: uuid.UUID) -> Verification | None:
    return db.scalar(
        select(Verification).where(Verification.job_id == job_id).order_by(Verification.id.desc()).limit(1)
    )


def add_verification(db: Session, *, job_id: uuid.UUID, score: Decimal, results: dict, model: str) -> None:
    db.add(Verification(job_id=job_id, score=score, results=results, model=model))


def latest_mandate(db: Session) -> Mandate | None:
    return db.scalar(select(Mandate).order_by(Mandate.id.desc()).limit(1))


def pending_approval(db: Session, job_id: uuid.UUID) -> Approval | None:
    return db.scalar(
        select(Approval).where(Approval.job_id == job_id, Approval.status == "PENDING")
        .order_by(Approval.id.desc()).limit(1)
    )


def add_pending_approval(db: Session, *, job_id: uuid.UUID, reason: str) -> None:
    db.add(Approval(job_id=job_id, status="PENDING", reason=reason))
    db.flush()
