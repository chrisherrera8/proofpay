import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Photo


def list_for_job(db: Session, job_id: uuid.UUID) -> list[Photo]:
    return list(db.scalars(select(Photo).where(Photo.job_id == job_id).order_by(Photo.id)))


def get(db: Session, job_id: uuid.UUID, photo_id: int) -> Photo | None:
    return db.scalar(select(Photo).where(Photo.id == photo_id, Photo.job_id == job_id))


def count(db: Session, job_id: uuid.UUID, kind: str) -> int:
    return db.scalar(select(func.count()).select_from(Photo).where(Photo.job_id == job_id, Photo.kind == kind))


def kinds(db: Session, job_id: uuid.UUID) -> set[str]:
    return set(db.scalars(select(Photo.kind).where(Photo.job_id == job_id)))


def add(db: Session, *, job_id: uuid.UUID, kind: str, data: bytes, content_type: str) -> Photo:
    photo = Photo(job_id=job_id, kind=kind, data=data, content_type=content_type)
    db.add(photo)
    db.flush()  # assigns photo.id
    return photo


def delete(db: Session, photo: Photo) -> None:
    db.delete(photo)
