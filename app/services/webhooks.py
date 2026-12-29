"""PayPal webhook events. The only one that moves a job is the payout item result:
SUCCEEDED -> job PAID_OUT; a failed outcome marks the payout FAILED for a human to look at.
Everything else is ignored."""
import logging

from sqlalchemy.orm import Session

from app.models import JobStatus, Payout
from app.repositories import jobs as job_repo
from app.repositories import payments as payment_repo
from app.services.audit import append_audit
from app.services.errors import NotFound
from app.services.payout_status import PAYOUT_FAILED, PAYOUT_SUCCESS
from app.services.settlement import mark_paid
from app.services.state_machine import InvalidTransition

log = logging.getLogger(__name__)

ITEM_SUCCEEDED = "PAYMENT.PAYOUTS-ITEM.SUCCEEDED"
ITEM_FAILED_EVENTS = {
    "PAYMENT.PAYOUTS-ITEM.FAILED",
    "PAYMENT.PAYOUTS-ITEM.UNCLAIMED",
    "PAYMENT.PAYOUTS-ITEM.RETURNED",
    "PAYMENT.PAYOUTS-ITEM.BLOCKED",
}


def handle_paypal_event(db: Session, event: dict) -> None:
    """`event` must already be verified as sent by PayPal."""
    event_type = event["event_type"]
    if event_type != ITEM_SUCCEEDED and event_type not in ITEM_FAILED_EVENTS:
        return
    resource = event.get("resource") or {}
    batch_id = resource.get("payout_batch_id")
    payout = payment_repo.get_payout_by_batch(db, batch_id) if batch_id else None
    if payout is None:
        # Maybe the webhook beat our own commit of the payout row. A non-2xx makes PayPal
        # redeliver, and /settle's polling covers the case where it never matches.
        log.warning("Webhook %s for unknown payout batch %s", event_type, batch_id)
        raise NotFound("Unknown payout batch")
    if event_type == ITEM_SUCCEEDED:
        _item_succeeded(db, payout, resource)
    else:
        _item_failed(db, payout, event_type, resource)


def _item_succeeded(db: Session, payout: Payout, resource: dict) -> None:
    if payout.status == PAYOUT_SUCCESS:
        return  # a redelivery, or /settle's polling got there first
    try:
        payout.item_id = resource.get("payout_item_id") or payout.item_id
        mark_paid(db, payout)
        db.commit()
    except InvalidTransition:
        # Polling marked it paid between our read and write.
        db.rollback()
        job = job_repo.get(db, payout.job_id)
        if JobStatus(job.status) is not JobStatus.PAID_OUT:
            raise
    except Exception:
        db.rollback()
        raise


def _item_failed(db: Session, payout: Payout, event_type: str, resource: dict) -> None:
    if payout.status == PAYOUT_FAILED:
        return  # redelivery
    payout.status = PAYOUT_FAILED
    payout.item_id = resource.get("payout_item_id") or payout.item_id
    append_audit(db, job_id=payout.job_id, actor="paypal", event="PAYOUT_FAILED", payload={
        "event_type": event_type, "payout_id": payout.id, "batch_id": payout.batch_id,
        "item_id": payout.item_id, "transaction_status": resource.get("transaction_status"),
        "errors": resource.get("errors"),
    })
    db.commit()
