"""Cleaner rows. The expiry rule lives here because the database's clock evaluates it inside every query."""
import datetime as dt
import uuid

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Cleaner, Job
from app.repositories import jobs as job_repo

CLEANER_TTL = dt.timedelta(hours=24)
# touch() writes at most this often per cleaner.
TOUCH_EVERY = dt.timedelta(minutes=1)


def _active():
    """SQL condition: the default cleaner, or a sign-up used within the last 24 hours. Expired rows are hidden at
    once, even before anything has deleted them."""
    return or_(Cleaner.is_seed, Cleaner.last_used_at > func.now() - CLEANER_TTL)


def get_active(db: Session, cleaner_id: uuid.UUID, *, lock: bool = False) -> Cleaner | None:
    """lock=True holds the row until the transaction ends."""
    stmt = select(Cleaner).where(Cleaner.id == cleaner_id, _active())
    return db.scalar(stmt.with_for_update() if lock else stmt)


def get_active_by_email(db: Session, email: str) -> Cleaner | None:
    """The active, non-default cleaner with this PayPal email (case-insensitive), if any. The newest wins if
    older duplicates exist."""
    return db.scalar(
        select(Cleaner)
        .where(~Cleaner.is_seed, func.lower(Cleaner.paypal_email) == email.strip().lower(), _active())
        .order_by(Cleaner.created_at.desc())
        .limit(1)
    )


def list_active_with_availability(db: Session, date: dt.date) -> list[tuple[Cleaner, bool]]:
    """Active cleaners with whether each is free on `date`; the default cleaner first, then newest sign-ups."""
    taken = job_repo.cleaner_is_booked(Cleaner.id, date)
    rows = db.execute(
        select(Cleaner, ~taken).where(_active()).order_by(Cleaner.is_seed.desc(), Cleaner.created_at.desc())
    )
    return [(c, bool(free)) for c, free in rows]


def lock_email(db: Session, email: str) -> None:
    """Serialise work on one PayPal email until the transaction ends."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(email.strip().lower()))))


def add(db: Session, name: str, paypal_email: str) -> Cleaner:
    cleaner = Cleaner(name=name, paypal_email=paypal_email)
    db.add(cleaner)
    return cleaner


def restart_clock(cleaner: Cleaner) -> None:
    """Unconditional, unlike touch()."""
    cleaner.last_used_at = func.now()


def touch(db: Session, cleaner_id: uuid.UUID | None) -> None:
    """Record that the workflow just used this cleaner, which restarts its 24-hour clock. Skipped when the stored
    value is under a minute old, so a polling page doesn't turn every read into a write. A missing or already
    expired cleaner is left alone (it must not be revived)."""
    if cleaner_id is None:
        return
    db.execute(
        update(Cleaner)
        .where(Cleaner.id == cleaner_id, _active(), Cleaner.last_used_at < func.now() - TOUCH_EVERY)
        .values(last_used_at=func.now())
    )


def get_default(db: Session) -> Cleaner | None:
    return db.scalar(select(Cleaner).where(Cleaner.is_seed))


def add_default(db: Session, name: str, paypal_email: str) -> Cleaner | None:
    """Insert the default cleaner, or return the one another worker created first (uq_cleaners_one_seed)."""
    try:
        with db.begin_nested():
            cleaner = Cleaner(name=name, paypal_email=paypal_email, is_seed=True)
            db.add(cleaner)
    except IntegrityError:
        cleaner = get_default(db)
    return cleaner


def delete_expired(db: Session) -> dict[str, int]:
    """Delete expired cleaners with their jobs and everything attached to those jobs. Returns the counts."""
    expired = select(Cleaner.id).where(~Cleaner.is_seed, ~_active())
    deleted = job_repo.delete_with_children(db, select(Job.id).where(Job.cleaner_id.in_(expired)))
    # RETURNING, so a concurrent purge that got there first is not counted twice.
    cleaners = len(db.execute(delete(Cleaner).where(Cleaner.id.in_(expired)).returning(Cleaner.id)).all())
    return {"cleaners": cleaners, **deleted}
