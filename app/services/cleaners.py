"""Cleaner rules: sign-up, the roster for a date, the permanent default cleaner, and purging expired sign-ups."""
import datetime as dt
import logging
import threading
import time
import uuid

from sqlalchemy.orm import Session

from app.config import DEFAULT_CLEANER_NAME, get_settings
from app.models import Cleaner
from app.repositories import cleaners as cleaner_repo
from app.services.audit import append_audit
from app.services.errors import Conflict, NotFound

log = logging.getLogger(__name__)

# The roster endpoint purges as a side effect (Render's free tier has no cron), at most this often per process.
PURGE_EVERY_SECONDS = 60


def sign_up_or_resume(
    db: Session, name: str, paypal_email: str, *, confirmed: bool = False, known_id: uuid.UUID | None = None
) -> tuple[Cleaner, bool]:
    """(cleaner, created). A PayPal email already held by an active cleaner returns that cleaner (name unchanged)
    instead of adding a second one, and its 24-hour clock restarts. That only happens when the caller is the same
    browser (`known_id` is that cleaner's id) or has confirmed it's them; otherwise Conflict is raised and
    nothing changes, so a failed attempt can't keep someone else's account alive. There are no passwords, so the
    confirmation is an honest-user check, not security."""
    # Two simultaneous sign-ups for the same email must not both create a cleaner.
    cleaner_repo.lock_email(db, paypal_email)
    cleaner = cleaner_repo.get_active_by_email(db, paypal_email)
    created = cleaner is None
    if created:
        cleaner = cleaner_repo.add(db, name, paypal_email)
    elif not (confirmed or known_id == cleaner.id):
        db.rollback()  # release the lock
        raise Conflict("An account with this PayPal email already exists. Only continue if it's yours.")
    else:
        cleaner_repo.restart_clock(cleaner)  # an explicit sign-in always counts, whatever touch()'s throttle says
    db.commit()
    return cleaner, created


def get_cleaner(db: Session, cleaner_id: uuid.UUID) -> Cleaner:
    """Counts as using the cleaner."""
    cleaner = cleaner_repo.get_active(db, cleaner_id)
    if cleaner is None:
        raise NotFound("Cleaner not found (sign-ups are deleted after 24 hours without use)")
    cleaner_repo.touch(db, cleaner.id)
    db.commit()
    return cleaner


def get_roster(db: Session, date: dt.date, *, only_available: bool) -> list[tuple[Cleaner, bool]]:
    """Active cleaners with whether each is free on `date`. Also purges expired cleaners (at most once a minute)
    and (re)creates the default cleaner if it is missing."""
    purge_if_due(db)
    ensure_default_cleaner(db)
    return [
        (cleaner, free) for cleaner, free in cleaner_repo.list_active_with_availability(db, date)
        if free or not only_available
    ]


def ensure_default_cleaner(db: Session) -> Cleaner | None:
    """Create or update the one permanent cleaner from PAYPAL_CLEANER_EMAIL and DEFAULT_CLEANER_NAME.

    With no PAYPAL_CLEANER_EMAIL there is no default cleaner (and none is created). Idempotent.
    """
    settings = get_settings()
    email = settings.paypal_cleaner_email.strip()
    if not email:
        return None
    name = settings.default_cleaner_name.strip() or DEFAULT_CLEANER_NAME
    cleaner = cleaner_repo.get_default(db)
    if cleaner is None:
        cleaner = cleaner_repo.add_default(db, name, email)
        db.commit()
    elif (cleaner.name, cleaner.paypal_email) != (name, email):
        cleaner.name, cleaner.paypal_email = name, email
        db.commit()
    return cleaner


def purge_expired(db: Session) -> dict[str, int]:
    """Delete expired cleaners and everything of theirs: their jobs, and those jobs' photos, checks, payments,
    payouts and checklists. The default cleaner never expires.

    Audit rows stay (they're append-only and hold ids and counts, never names or emails), so the hash chain is
    never touched. Idempotent; writes one count-only audit row only when it deleted something.
    """
    counts = cleaner_repo.delete_expired(db)
    if counts["cleaners"]:
        append_audit(db, job_id=None, actor="system", event="CLEANERS_PURGED", payload=counts)
    db.commit()
    return counts


_last_purge = 0.0
_purge_lock = threading.Lock()


def purge_if_due(db: Session) -> None:
    """purge_expired() at most once a minute per process. A failure is logged, never raised: the caller is a
    request that has nothing to do with the purge."""
    global _last_purge
    with _purge_lock:
        now = time.monotonic()
        if _last_purge and now - _last_purge < PURGE_EVERY_SECONDS:
            return
        _last_purge = now
    try:
        purge_expired(db)
    except Exception:
        db.rollback()
        log.exception("Purging expired cleaners failed")
