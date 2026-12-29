"""Resolve a job that the policy engine parked in PENDING_APPROVAL."""
import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import Job, JobStatus
from app.paypal.client import PayPalClient
from app.repositories import cleaners as cleaner_repo
from app.repositories import decisions as decision_repo
from app.services.errors import Conflict
from app.services.jobs import get_job
from app.services.settlement import settle_after_release
from app.services.state_machine import InvalidTransition, transition


def decide_approval(
    db: Session, job_id: uuid.UUID, paypal: PayPalClient, *, approve: bool, decided_by: str, reason: str | None
) -> Job:
    """approve: PENDING_APPROVAL -> RELEASED, then capture and payout (best effort; /settle retries).
    deny: PENDING_APPROVAL -> REJECTED (the cleaner can re-clean).

    decided_by is free text, so the audit actor is the fixed "admin" and the name goes in the payload.
    """
    job = get_job(db, job_id)
    try:
        # transition() locks the job row and re-checks the status, so two racing decisions can't both win.
        transition(
            db, job, JobStatus.RELEASED if approve else JobStatus.REJECTED,
            actor="admin", event="APPROVAL_APPROVED" if approve else "APPROVAL_DENIED",
            payload={"decided_by": decided_by, "reason": reason},
        )
    except InvalidTransition:
        db.rollback()
        raise Conflict(f"Job is {job.status}; only a PENDING_APPROVAL job can be approved or denied") from None

    approval = decision_repo.pending_approval(db, job.id)
    if approval is None:  # PENDING_APPROVAL always has one; if not, don't half-apply the decision
        db.rollback()
        raise Conflict("No pending approval found for this job")
    cleaner_repo.touch(db, job.cleaner_id)
    approval.status = "APPROVED" if approve else "DENIED"
    approval.decided_by = decided_by
    approval.decided_at = datetime.now(timezone.utc)
    if reason is not None:
        approval.reason = reason
    db.commit()
    db.refresh(job)
    if approve:
        settle_after_release(db, job, paypal)
    return job
