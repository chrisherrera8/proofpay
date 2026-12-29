"""Settlement: moves the money for a job the policy engine has released.

settle() does the next missing step: capture the held funds (RELEASED -> CAPTURED), create the payout
to the cleaner, then mark the job paid once PayPal confirms. It is safe to call repeatedly: the money
calls carry deterministic ids, so a retry can't charge or pay twice. PayPal is called outside any row
lock; transition() locks the job only for the write.
"""
import logging
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Job, JobStatus, Payout
from app.paypal.client import PayPalClient, PayPalError
from app.repositories import audit as audit_repo
from app.repositories import cleaners as cleaner_repo
from app.repositories import jobs as job_repo
from app.repositories import payments as payment_repo
from app.services.audit import append_audit
from app.services.errors import Conflict
from app.services.jobs import get_job_for_cleaner_action
from app.services.payout_status import PAYOUT_FAILED, PAYOUT_PENDING, PAYOUT_SUCCESS
from app.services.state_machine import InvalidTransition, transition

log = logging.getLogger(__name__)

PAYMENT_CAPTURED = "CAPTURED"


def retry_settlement(db: Session, job_id: uuid.UUID, paypal: PayPalClient) -> Job:
    """Retry the money steps (capture, payout, paid check) for a RELEASED or CAPTURED job.

    A PAID_OUT job has nothing left to do and is returned as is, so a double click or a stale retry button
    isn't an error. Unlike settle_after_release() this does not swallow failures: the person who clicked should
    see them.
    """
    job = get_job_for_cleaner_action(db, job_id)
    if job.status not in (JobStatus.RELEASED.value, JobStatus.CAPTURED.value, JobStatus.PAID_OUT.value):
        raise Conflict(f"Job is {job.status}; only a RELEASED, CAPTURED or PAID_OUT job can be settled")
    settle(db, job, paypal)
    db.refresh(job)
    db.expire(job, ["payout", "payment"])
    return job


def settle(db: Session, job: Job, paypal: PayPalClient) -> Job:
    """Do the next missing money step for the job, commit, and return the job (whatever its status)."""
    cleaner_repo.touch(db, job.cleaner_id)  # paying a cleaner counts as using them
    db.commit()
    status = JobStatus(job.status)
    if status is JobStatus.RELEASED:
        if not _capture(db, job, paypal):
            return job
        status = JobStatus.CAPTURED
    if status is JobStatus.CAPTURED:
        payout = payment_repo.get_payout(db, job.id)
        if payout is None:
            _create_payout(db, job, paypal)
        elif payout.status == PAYOUT_PENDING:
            _poll_payout(db, job, payout, paypal)
        elif payout.status == PAYOUT_FAILED:
            # Not retried automatically: the failure may be ambiguous (e.g. UNCLAIMED money can still
            # be claimed), and there is one payout per job. A human has to look.
            log.warning("Job %s payout batch %s is FAILED; not retrying", job.id, payout.batch_id)
    return job


def settle_after_release(db: Session, job: Job, paypal: PayPalClient) -> None:
    """Best-effort settle for the services that just released a job. A failure here must not turn the
    decision that already committed into an error response, so it is logged and swallowed; the job stays
    RELEASED/CAPTURED and POST /settle retries. The caller returns the job as it now stands."""
    try:
        settle(db, job, paypal)
    except Exception:
        log.exception("Settling job %s failed after release", job.id)
        db.rollback()
    db.refresh(job)
    db.expire(job, ["payout", "payment"])


def mark_paid(db: Session, payout: Payout) -> None:
    """The payout reached the cleaner: payout SUCCESS, job CAPTURED -> PAID_OUT. Does not commit."""
    job = job_repo.get(db, payout.job_id)
    cleaner_repo.touch(db, job.cleaner_id)
    transition(db, job, JobStatus.PAID_OUT, actor="paypal", event="PAYOUT_SUCCEEDED",
               payload={"payout_id": payout.id, "batch_id": payout.batch_id,
                        "item_id": payout.item_id, "amount": payout.amount})
    payout.status = PAYOUT_SUCCESS


def _audit_and_commit(db: Session, job: Job, event: str, payload: dict) -> None:
    """Write a system audit row and commit. Skips the write when the job's newest audit row is the same
    event with the same payload (ignoring PayPal's per-response debug_id), so repeated failing retries
    don't fill the log. The first row keeps its debug_id for support requests."""
    last = audit_repo.latest_for_job(db, job.id)
    if last is not None and last.event == event and _without_debug_id(last.payload) == \
            _without_debug_id(payload):
        return
    append_audit(db, job_id=job.id, actor="system", event=event, payload=payload)
    db.commit()


def _without_debug_id(payload: dict) -> dict:
    return {k: v for k, v in payload.items() if k != "debug_id"}


def _capture(db: Session, job: Job, paypal: PayPalClient) -> bool:
    """Capture the authorization. True when the job is now CAPTURED."""
    payment = payment_repo.get_payment(db, job.id)
    if payment is None or not payment.authorization_id:
        _audit_and_commit(db, job, "CAPTURE_ERROR", {"reason": "no authorization on record"})
        return False
    try:
        capture = paypal.capture_authorization(payment.authorization_id, job.amount, job.currency)
    except PayPalError as exc:
        _audit_and_commit(db, job, "CAPTURE_ERROR", {
            "authorization_id": payment.authorization_id,
            "http_status": exc.status_code, "debug_id": exc.debug_id,
        })
        return False
    if capture.status != "COMPLETED" or not capture.id:
        _audit_and_commit(db, job, "CAPTURE_ERROR", {
            "authorization_id": payment.authorization_id,
            "capture_status": capture.status, "debug_id": capture.debug_id,
        })
        return False

    try:
        transition(db, job, JobStatus.CAPTURED, actor="paypal", event="CAPTURE_COMPLETED",
                   payload={"authorization_id": payment.authorization_id, "capture_id": capture.id,
                            "amount": job.amount, "currency": job.currency,
                            "debug_id": capture.debug_id})
        payment.capture_id = capture.id
        payment.status = PAYMENT_CAPTURED
        db.commit()
    except InvalidTransition:
        # A concurrent settle already recorded this capture (PayPal returned the same capture to both).
        db.rollback()
        db.refresh(job)
        if JobStatus(job.status) not in (JobStatus.CAPTURED, JobStatus.PAID_OUT):
            log.error("Capture %s for job %s: unexpected status %s after a failed transition",
                      capture.id, job.id, job.status, exc_info=True)
            raise
    except Exception:
        # The customer was charged but we failed to record it. Log the ID so it can be recovered.
        log.error("Capture %s for job %s succeeded at PayPal but the DB write failed",
                  capture.id, job.id, exc_info=True)
        db.rollback()
        raise
    return True


def _resolve_payee(job: Job) -> tuple[str, str] | None:
    """(PayPal email, "cleaner" | "default") for the job's payout, or None if there is nowhere to send it.

    The booked cleaner is paid. If the job has none (an old job, or the cleaner's data was deleted after 24 hours),
    the default PAYPAL_CLEANER_EMAIL is paid instead.
    """
    if job.cleaner is not None:
        return job.cleaner.paypal_email, "cleaner"
    fallback = get_settings().paypal_cleaner_email.strip()
    return (fallback, "default") if fallback else None


def _create_payout(db: Session, job: Job, paypal: PayPalClient) -> None:
    payee = _resolve_payee(job)
    if payee is None:
        _audit_and_commit(db, job, "PAYOUT_ERROR",
                          {"reason": "The job has no cleaner and PAYPAL_CLEANER_EMAIL is not set"})
        return
    email, payee_kind = payee
    try:
        batch = paypal.create_payout(job.id, email, job.amount, job.currency)
    except PayPalError as exc:
        _audit_and_commit(db, job, "PAYOUT_ERROR",
                          {"http_status": exc.status_code, "debug_id": exc.debug_id})
        return
    try:
        payment_repo.add_payout(db, job_id=job.id, batch_id=batch.batch_id, amount=job.amount,
                                status=PAYOUT_PENDING)
        append_audit(db, job_id=job.id, actor="system", event="PAYOUT_CREATED",
                     # No email here: the log is append-only, so a cleaner's data could never be scrubbed from it.
                     payload={"batch_id": batch.batch_id, "payee": payee_kind,
                              "cleaner_id": job.cleaner.id if job.cleaner else None,
                              "amount": job.amount, "currency": job.currency})
        db.commit()
    except IntegrityError:
        # A concurrent settle already recorded the payout (one per job). PayPal's batch id is
        # deterministic, so both requests got the same batch; drop our duplicate rows.
        db.rollback()
        db.refresh(job)
    except Exception:
        # The cleaner may have been paid but we failed to record it. Log the ID so it can be recovered.
        log.error("Payout batch %s for job %s created at PayPal but the DB write failed",
                  batch.batch_id, job.id, exc_info=True)
        db.rollback()
        raise


def _poll_payout(db: Session, job: Job, payout: Payout, paypal: PayPalClient) -> None:
    """Fallback for when the webhook doesn't arrive: ask PayPal whether the item succeeded."""
    try:
        batch = paypal.get_payout_batch(payout.batch_id)
    except PayPalError as exc:
        log.warning("Polling payout batch %s failed: %r", payout.batch_id, exc)
        _audit_and_commit(db, job, "PAYOUT_POLL_ERROR", {
            "batch_id": payout.batch_id, "http_status": exc.status_code, "debug_id": exc.debug_id,
        })
        return
    if batch.item_status != "SUCCESS":
        return
    payout.item_id = batch.item_id or payout.item_id
    mark_paid(db, payout)
    db.commit()
