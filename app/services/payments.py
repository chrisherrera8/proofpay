"""The customer's payment: open a PayPal order for a booked job, then authorize (hold) the funds."""
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Job, JobStatus
from app.paypal.client import Authorization, PayPalClient, PayPalError
from app.repositories import jobs as job_repo
from app.repositories import payments as payment_repo
from app.services.audit import append_audit
from app.services.errors import Conflict, InvalidInput, NotFound, PaymentNotAuthorized, UpstreamError
from app.services.state_machine import InvalidTransition, transition

log = logging.getLogger(__name__)


def _get_job(db: Session, job_id: uuid.UUID) -> Job:
    job = job_repo.get(db, job_id)
    if job is None:
        raise NotFound("Job not found")
    return job


def _require_cleaner_still_free(db: Session, job: Job) -> None:
    """An unpaid job stops holding its cleaner after 30 minutes, so someone else may have booked the day since.
    Check before any PayPal call so this customer is never charged for a day that is gone."""
    if job_repo.day_is_claimed_by_another(db, job):
        raise Conflict("This cleaner was booked by someone else for that day. Please book again.")


def create_order(db: Session, job_id: uuid.UUID, paypal: PayPalClient) -> str:
    """The PayPal order id for the job; a repeat call returns the stored one."""
    job = _get_job(db, job_id)
    if job.status != JobStatus.BOOKED.value:
        raise Conflict(f"Job is {job.status}; an order can only be created for a BOOKED job")

    existing = payment_repo.get_payment(db, job.id)
    if existing:
        return existing.order_id
    _require_cleaner_still_free(db, job)

    try:
        order = paypal.create_order(job_id=job.id, amount=job.amount, currency=job.currency)
    except PayPalError as exc:
        raise UpstreamError(f"PayPal error (debug id {exc.debug_id})") from exc

    try:
        payment_repo.add_payment(db, job_id=job.id, order_id=order.id, status="ORDER_CREATED")
        # Inside the try: append_audit() flushes the payment, so a duplicate already fails here, not at commit.
        append_audit(
            db,
            job_id=job.id,
            actor="system",
            event="PAYPAL_ORDER_CREATED",
            payload={"order_id": order.id, "amount": job.amount, "currency": job.currency},
        )
        db.commit()
    except IntegrityError:
        # A concurrent request stored an order first. PayPal-Request-Id is derived from the job,
        # so both calls got the same order; return the stored one.
        db.rollback()
        existing = payment_repo.get_payment(db, job.id)
        if existing is None:
            raise
        return existing.order_id
    return order.id


def _authorization_problem(auth: Authorization, job: Job) -> str | None:
    """Why the authorization can't be accepted for this job, or None if the full amount is held."""
    if auth.id is None:
        return "PayPal returned no authorization"
    if auth.status != "CREATED":
        return f"Authorization status is {auth.status}"
    if auth.amount != job.amount or auth.currency != job.currency:
        return f"Authorized {auth.amount} {auth.currency}, expected {job.amount} {job.currency}"
    return None


def authorize_order(db: Session, job_id: uuid.UUID, order_id: str, paypal: PayPalClient) -> Job:
    """BOOKED -> AUTHORIZED, once PayPal holds the job's full amount."""
    job = _get_job(db, job_id)
    payment = payment_repo.get_payment(db, job.id)
    if payment is None:
        raise Conflict("No PayPal order exists for this job")
    if order_id != payment.order_id:
        raise InvalidInput("order_id does not match the order for this job")

    if job.status == JobStatus.AUTHORIZED.value and payment.authorization_id:
        return job  # repeat call: already done, don't call PayPal again
    if job.status != JobStatus.BOOKED.value:
        raise Conflict(f"Job is {job.status}; only a BOOKED job can be authorized")
    _require_cleaner_still_free(db, job)

    # The PayPal call runs outside any row lock; transition() locks the job only for the write.
    try:
        auth = paypal.authorize_order(payment.order_id)
    except PayPalError as exc:
        append_audit(
            db, job_id=job.id, actor="system", event="PAYPAL_AUTHORIZE_ERROR",
            payload={"order_id": payment.order_id, "http_status": exc.status_code, "debug_id": exc.debug_id},
        )
        db.commit()
        raise UpstreamError(f"PayPal error (debug id {exc.debug_id})") from exc

    problem = _authorization_problem(auth, job)
    if problem:
        append_audit(
            db, job_id=job.id, actor="system", event="PAYPAL_AUTHORIZE_REJECTED",
            payload={
                "order_id": payment.order_id, "authorization_id": auth.id,
                "authorization_status": auth.status, "reason": problem, "debug_id": auth.debug_id,
            },
        )
        db.commit()
        raise PaymentNotAuthorized(problem)

    try:
        transition(
            # The PayPal account that approved the order is recorded as the authorizing actor.
            db, job, JobStatus.AUTHORIZED, actor=auth.payer_email or "customer",
            event="PAYPAL_AUTHORIZED",
            payload={
                "order_id": payment.order_id, "authorization_id": auth.id,
                "amount": auth.amount, "currency": auth.currency, "debug_id": auth.debug_id,
                "payer_email": auth.payer_email, "payer_id": auth.payer_id,
            },
        )
        # After transition(): it refreshes the job row, which would discard earlier assignments.
        now = datetime.now(timezone.utc)
        job.authorized_at = now
        payment.authorization_id = auth.id
        payment.authorized_amount = auth.amount
        payment.authorized_at = now
        payment.status = "AUTHORIZED"
        db.commit()
    except InvalidTransition:
        # A concurrent request authorized this job first (same PayPal-Request-Id, same result).
        db.rollback()
        db.refresh(job)
        if job.status == JobStatus.AUTHORIZED.value:
            return job
        raise
    except Exception:
        # PayPal holds the funds but we failed to record it. Log the ID so it can be recovered.
        log.error("Authorization %s for job %s succeeded at PayPal but the DB write failed",
                  auth.id, job.id, exc_info=True)
        db.rollback()
        raise
    return job
