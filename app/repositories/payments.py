"""The customer's side of the money (Payment) and the cleaner's (Payout). Both are one per job."""
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Payment, Payout


def get_payment(db: Session, job_id: uuid.UUID) -> Payment | None:
    return db.scalar(select(Payment).where(Payment.job_id == job_id))


def add_payment(db: Session, *, job_id: uuid.UUID, order_id: str, status: str) -> None:
    db.add(Payment(job_id=job_id, order_id=order_id, status=status))


def get_payout(db: Session, job_id: uuid.UUID) -> Payout | None:
    return db.scalar(select(Payout).where(Payout.job_id == job_id))


def get_payout_by_batch(db: Session, batch_id: str) -> Payout | None:
    return db.scalar(select(Payout).where(Payout.batch_id == batch_id))


def add_payout(db: Session, *, job_id: uuid.UUID, batch_id: str, amount: Decimal, status: str) -> None:
    db.add(Payout(job_id=job_id, batch_id=batch_id, amount=amount, status=status))
