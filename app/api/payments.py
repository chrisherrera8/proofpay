"""Money in (the customer's PayPal order and authorization) and the manual retry for money out."""
import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Job
from app.paypal.client import PayPalClient, get_paypal_client
from app.schemas import AuthorizeIn, JobOut, OrderOut
from app.services import payments as payment_service
from app.services import settlement as settlement_service

router = APIRouter(prefix="/api/jobs/{job_id}")


@router.post("/paypal/order", response_model=OrderOut, tags=["paypal"])
def create_order(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    paypal: PayPalClient = Depends(get_paypal_client),
) -> OrderOut:
    return OrderOut(order_id=payment_service.create_order(db, job_id, paypal))


@router.post("/paypal/authorize", response_model=JobOut, tags=["paypal"])
def authorize(
    job_id: uuid.UUID,
    body: AuthorizeIn,
    db: Session = Depends(get_db),
    paypal: PayPalClient = Depends(get_paypal_client),
) -> Job:
    return payment_service.authorize_order(db, job_id, body.order_id, paypal)


@router.post("/settle", response_model=JobOut, tags=["cleaner"])
def settle_job(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    paypal: PayPalClient = Depends(get_paypal_client),
) -> Job:
    """Retry the money steps (capture, payout, paid check) for a RELEASED or CAPTURED job.

    A PAID_OUT job has nothing left to do and is returned as is, so a double click or a stale retry button
    isn't an error. Unlike the automatic call this does not swallow failures: the person who clicked should
    see them.
    """
    return settlement_service.retry_settlement(db, job_id, paypal)
