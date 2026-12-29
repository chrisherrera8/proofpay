"""Submitting a finished job: the vision check, then the policy engine, then (if released) settlement."""
import uuid
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import Job, JobStatus
from app.paypal.client import PayPalClient
from app.repositories import decisions as decision_repo
from app.repositories import photos as photo_repo
from app.services.audit import append_audit
from app.services.errors import Conflict, MissingPhotos, UpstreamError
from app.services.jobs import get_job_for_cleaner_action
from app.services.photos import EDITABLE
from app.services.policy import decide
from app.services.settlement import settle_after_release
from app.services.state_machine import transition
from app.vision import ImageInput, VisionError, VisionProvider


def submit_job(db: Session, job_id: uuid.UUID, vision: VisionProvider, paypal: PayPalClient) -> Job:
    """AUTHORIZED (or REJECTED, for a re-clean) -> SUBMITTED, then the vision check -> VERIFIED -> the policy decision."""
    job = get_job_for_cleaner_action(db, job_id)
    if job.status not in EDITABLE:
        raise Conflict(f"Job is {job.status}; only an AUTHORIZED or REJECTED job can be submitted")
    if photo_repo.kinds(db, job.id) != {"before", "after"}:
        raise MissingPhotos("Upload at least one before photo and one after photo first")

    transition(db, job, JobStatus.SUBMITTED, actor="cleaner", event="JOB_SUBMITTED")
    db.commit()
    return _run_verification(db, job, vision, paypal)


def retry_verification(db: Session, job_id: uuid.UUID, vision: VisionProvider, paypal: PayPalClient) -> Job:
    """For a job stuck in SUBMITTED (the provider failed on submit)."""
    job = get_job_for_cleaner_action(db, job_id)
    if job.status != JobStatus.SUBMITTED.value:
        raise Conflict(f"Job is {job.status}; only a SUBMITTED job can be verified")
    return _run_verification(db, job, vision, paypal)


def _run_verification(db: Session, job: Job, vision: VisionProvider, paypal: PayPalClient) -> Job:
    """SUBMITTED -> VERIFIED -> the policy engine's decision.

    The provider call runs outside any row lock; a failure leaves the job SUBMITTED. VERIFIED is committed
    before the engine runs, so if decide() raises the job stays VERIFIED. A RELEASED job then goes straight on
    to capture and payout; if PayPal fails the decision still stands and /settle retries.
    """
    photos = photo_repo.list_for_job(db, job.id)
    before = [ImageInput(p.data, p.content_type) for p in photos if p.kind == "before"]
    after = [ImageInput(p.data, p.content_type) for p in photos if p.kind == "after"]
    checklist = [i.label for i in job.checklist_items]
    try:
        result = vision.verify(before, after, checklist, strict=job.strict_check)
    except VisionError as exc:
        append_audit(db, job_id=job.id, actor="system", event="VERIFICATION_ERROR",
                     payload={"error": str(exc)})
        db.commit()
        raise UpstreamError(f"Vision check failed: {exc}. The job is still SUBMITTED; retry verification.") from exc

    decision_repo.add_verification(
        db,
        job_id=job.id,
        score=Decimal(str(result.score)),
        results={
            "overall_pass": result.overall_pass,
            "items": [i.as_dict() for i in result.items],
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
        },
        model=result.model,
    )
    transition(
        db, job, JobStatus.VERIFIED, actor="vision", event="VERIFICATION_COMPLETED",
        payload={"model": result.model, "score": result.score, "overall_pass": result.overall_pass,
                 "strict_check": job.strict_check,
                 "failed_items": [i.item for i in result.items if not i.passed]},
    )
    db.commit()
    try:
        decide(db, job)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(job)
    if job.status == JobStatus.RELEASED.value:
        settle_after_release(db, job, paypal)
    return job
