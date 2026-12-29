"""Cleaner side: the before/after photos of a job."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Photo
from app.schemas import PhotoOut
from app.services import photos as photo_service

router = APIRouter(prefix="/api/jobs/{job_id}/photos", tags=["cleaner"])

MAX_PHOTO_BYTES = 3 * 1024 * 1024  # the site resizes to ~1024px (a few hundred KB); this is a safety cap


def _sniff(data: bytes) -> str | None:
    """Image type from the file's magic bytes; the Content-Type header is not trusted."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def _raw_body(request: Request) -> bytes:
    # Async only to read the body; no DB work here, so the event loop is never blocked on I/O.
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_PHOTO_BYTES:
        raise HTTPException(413, "Photo is too large")
    return await request.body()


@router.get("", response_model=list[PhotoOut])
def list_photos(job_id: uuid.UUID, db: Session = Depends(get_db)) -> list[Photo]:
    return photo_service.list_photos(db, job_id)


@router.post("", response_model=PhotoOut, status_code=201)
def upload_photo(
    job_id: uuid.UUID,
    kind: str = Query(pattern="^(before|after)$"),
    data: bytes = Depends(_raw_body),
    db: Session = Depends(get_db),
) -> Photo:
    """The request body is the raw image bytes (the site sends the resized JPEG blob)."""
    if not data:
        raise HTTPException(400, "Empty upload")
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(413, "Photo is too large")
    content_type = _sniff(data)
    if content_type is None:
        raise HTTPException(415, "Only JPEG, PNG or WebP photos are accepted")
    return photo_service.add_photo(db, job_id, kind=kind, data=data, content_type=content_type)


@router.get("/{photo_id}")
def get_photo(job_id: uuid.UUID, photo_id: int, db: Session = Depends(get_db)) -> Response:
    photo = photo_service.get_photo(db, job_id, photo_id)
    return Response(photo.data, media_type=photo.content_type,
                    headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/{photo_id}", status_code=204)
def delete_photo(job_id: uuid.UUID, photo_id: int, db: Session = Depends(get_db)) -> Response:
    photo_service.delete_photo(db, job_id, photo_id)
    return Response(status_code=204)
