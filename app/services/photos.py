"""The before/after photos a cleaner attaches to a job."""
import uuid

from sqlalchemy.orm import Session

from app.models import JobStatus, Photo
from app.repositories import photos as photo_repo
from app.services.audit import append_audit
from app.services.errors import Conflict, NotFound
from app.services.jobs import get_job_for_cleaner_action

MAX_PHOTOS_PER_KIND = 4
# The cleaner can change photos and submit the job only in these statuses.
EDITABLE = {JobStatus.AUTHORIZED.value, JobStatus.REJECTED.value}


def list_photos(db: Session, job_id: uuid.UUID) -> list[Photo]:
    get_job_for_cleaner_action(db, job_id)
    return photo_repo.list_for_job(db, job_id)


def get_photo(db: Session, job_id: uuid.UUID, photo_id: int) -> Photo:
    photo = photo_repo.get(db, job_id, photo_id)
    if photo is None:
        raise NotFound("Photo not found")
    return photo


def add_photo(db: Session, job_id: uuid.UUID, *, kind: str, data: bytes, content_type: str) -> Photo:
    job = get_job_for_cleaner_action(db, job_id)
    if job.status not in EDITABLE:
        raise Conflict(f"Job is {job.status}; photos can only be added to an AUTHORIZED or REJECTED job")
    if photo_repo.count(db, job.id, kind) >= MAX_PHOTOS_PER_KIND:
        raise Conflict(f"At most {MAX_PHOTOS_PER_KIND} {kind} photos per job")

    photo = photo_repo.add(db, job_id=job.id, kind=kind, data=data, content_type=content_type)
    append_audit(db, job_id=job.id, actor="cleaner", event="PHOTO_UPLOADED",
                 payload={"photo_id": photo.id, "kind": kind, "bytes": len(data)})
    db.commit()
    return photo


def delete_photo(db: Session, job_id: uuid.UUID, photo_id: int) -> None:
    job = get_job_for_cleaner_action(db, job_id)
    if job.status not in EDITABLE:
        raise Conflict(f"Job is {job.status}; photos can no longer be changed")
    photo = get_photo(db, job_id, photo_id)
    photo_repo.delete(db, photo)
    append_audit(db, job_id=job.id, actor="cleaner", event="PHOTO_DELETED",
                 payload={"photo_id": photo_id, "kind": photo.kind})
    db.commit()
