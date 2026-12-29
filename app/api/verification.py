"""Cleaner side: submit the finished job and run the vision check."""
import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Job
from app.paypal.client import PayPalClient, get_paypal_client
from app.schemas import JobOut
from app.services import verification as verification_service
from app.vision import VisionProvider, get_vision_provider

router = APIRouter(prefix="/api/jobs/{job_id}", tags=["cleaner"])


@router.post("/submit", response_model=JobOut)
def submit(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    vision: VisionProvider = Depends(get_vision_provider),
    paypal: PayPalClient = Depends(get_paypal_client),
) -> Job:
    """AUTHORIZED (or REJECTED, for a re-clean) -> SUBMITTED, then the vision check -> VERIFIED -> the policy decision."""
    return verification_service.submit_job(db, job_id, vision, paypal)


@router.post("/verify", response_model=JobOut)
def verify(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    vision: VisionProvider = Depends(get_vision_provider),
    paypal: PayPalClient = Depends(get_paypal_client),
) -> Job:
    """Retry the vision check for a job stuck in SUBMITTED (the provider failed on submit)."""
    return verification_service.retry_verification(db, job_id, vision, paypal)
