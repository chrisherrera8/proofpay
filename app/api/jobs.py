import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Job, JobStatus
from app.schemas import JobCreate, JobOut
from app.services import jobs as job_service

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.post("", response_model=JobOut, status_code=201)
def create_job(body: JobCreate, db: Session = Depends(get_db)) -> Job:
    return job_service.book_job(db, body)


@router.get("", response_model=list[JobOut])
def list_jobs(
    cleaner_id: uuid.UUID,
    status: JobStatus | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> list[Job]:
    return job_service.list_cleaner_jobs(db, cleaner_id, status=status, limit=limit, offset=offset)


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: uuid.UUID, db: Session = Depends(get_db)) -> Job:
    return job_service.get_job(db, job_id)


@router.delete("/{job_id}", status_code=204)
def delete_job(job_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    """Delete a job and its photos, checks, payment, payout, approvals and checklist. The audit log keeps its
    rows (ids only, no foreign key) and gets a JOB_DELETED row."""
    job_service.delete_job(db, job_id)
    return Response(status_code=204)
