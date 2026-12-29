"""Booking, reading and deleting jobs."""
import uuid
from datetime import datetime, time, timezone

from sqlalchemy.orm import Session

from app.checklists import CHECKLIST_TEMPLATES
from app.models import ChecklistItem, Job, JobStatus
from app.repositories import cleaners as cleaner_repo
from app.repositories import jobs as job_repo
from app.schemas import JobCreate
from app.services.audit import append_audit
from app.services.errors import Conflict, NotFound
from app.services.payout_status import PAYOUT_FAILED


def book_job(db: Session, booking: JobCreate) -> Job:
    # Lock the cleaner row so two simultaneous bookings for the same day are checked one after the other:
    # the second waits here, then sees the first job and is refused.
    cleaner = cleaner_repo.get_active(db, booking.cleaner_id, lock=True)
    if cleaner is None:
        raise NotFound("Cleaner not found (cleaner data is deleted after 24 hours without use)")
    if job_repo.is_cleaner_booked(db, cleaner.id, booking.service_date):
        db.rollback()  # release the lock
        raise Conflict(f"{cleaner.name} is already booked on {booking.service_date}. Pick another cleaner or date.")

    cleaner_repo.touch(db, cleaner.id)  # committed with the job below
    job = Job(
        status=JobStatus.BOOKED.value,
        customer_name=booking.customer_name,
        customer_email=booking.customer_email,
        address=booking.address,
        service_type=booking.service_type,
        cleaner_id=cleaner.id,
        service_date=booking.service_date,
        strict_check=booking.strict_check,
        # Whole-day booking: scheduled_at is only a display value, noon UTC so it falls on the same calendar day
        # in every common timezone. service_date is what counts.
        scheduled_at=datetime.combine(booking.service_date, time(12), tzinfo=timezone.utc),
        amount=booking.amount,
        currency=booking.currency,
        checklist_items=[
            ChecklistItem(label=label, required=required, position=i)
            for i, (label, required) in enumerate(CHECKLIST_TEMPLATES[booking.service_type])
        ],
    )
    job_repo.add(db, job)
    # Initial state has no from_status, so this bypasses transition() on purpose.
    append_audit(
        db,
        job_id=job.id,
        actor="customer",
        event="JOB_BOOKED",
        to_status=JobStatus.BOOKED.value,
        payload={
            "service_type": job.service_type,
            "cleaner_id": job.cleaner_id,  # an id only: cleaner names and emails never go into the audit log
            "service_date": job.service_date,
            "amount": job.amount,
            "currency": job.currency,
            "strict_check": job.strict_check,
        },
    )
    db.commit()
    db.refresh(job)
    return job


def list_cleaner_jobs(
    db: Session, cleaner_id: uuid.UUID, *, status: JobStatus | None, limit: int, offset: int
) -> list[Job]:
    cleaner_repo.touch(db, cleaner_id)  # the cleaner is looking at their jobs
    db.commit()
    return job_repo.list_for_cleaner(db, cleaner_id, status=status, limit=limit, offset=offset)


def get_job(db: Session, job_id: uuid.UUID) -> Job:
    job = job_repo.get_with_details(db, job_id)
    if job is None:
        raise NotFound("Job not found")
    return job


def get_job_for_cleaner_action(db: Session, job_id: uuid.UUID) -> Job:
    """get_job() for the cleaner's side: any action there on a job counts as using its cleaner."""
    job = get_job(db, job_id)
    cleaner_repo.touch(db, job.cleaner_id)
    db.commit()  # so read-only calls (listing photos) keep the clock too
    return job


# Deleting is only allowed where no customer money is held or in flight: BOOKED (never paid) and PAID_OUT
# (finished and settled). Anywhere between, a PayPal hold or capture would be orphaned. The one exception is a
# CAPTURED job whose payout FAILED: nothing is in flight and settlement never retries it, so it is stuck.
_DELETABLE = {JobStatus.BOOKED.value, JobStatus.PAID_OUT.value}


def _is_deletable(job: Job) -> bool:
    if job.status in _DELETABLE:
        return True
    return job.status == JobStatus.CAPTURED.value and job.payout is not None and job.payout.status == PAYOUT_FAILED


def delete_job(db: Session, job_id: uuid.UUID) -> None:
    """Delete a job and its photos, checks, payment, payout, approvals and checklist. The audit log keeps its
    rows (ids only, no foreign key) and gets a JOB_DELETED row."""
    job = job_repo.get_for_update(db, job_id)
    if job is None:
        raise NotFound("Job not found")
    if not _is_deletable(job):
        db.rollback()  # release the lock
        raise Conflict(f"Job is {job.status}; only unpaid (BOOKED), finished (PAID_OUT) or failed-payout jobs can be deleted")
    status = job.status
    job_repo.delete(db, job_id)
    append_audit(db, job_id=job_id, actor="cleaner", event="JOB_DELETED", from_status=status)
    db.commit()
