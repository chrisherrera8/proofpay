import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Job
from app.paypal.client import PayPalClient, get_paypal_client
from app.schemas import ApprovalDecisionIn, JobOut
from app.services import approvals as approval_service

router = APIRouter(prefix="/api/jobs/{job_id}", tags=["approvals"])


@router.post("/approval", response_model=JobOut)
def decide_approval(
    job_id: uuid.UUID,
    body: ApprovalDecisionIn,
    db: Session = Depends(get_db),
    paypal: PayPalClient = Depends(get_paypal_client),
) -> Job:
    """approve: PENDING_APPROVAL -> RELEASED, then capture and payout (best effort; /settle retries). deny: PENDING_APPROVAL -> REJECTED (the cleaner can re-clean).

    No auth in the demo; decided_by is free text, so the audit actor is the fixed "admin" and the name goes in the payload.
    """
    return approval_service.decide_approval(
        db, job_id, paypal, approve=body.decision == "approve", decided_by=body.decided_by, reason=body.reason
    )
