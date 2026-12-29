"""Cleaner sign-up and the roster a customer picks from when booking."""
import datetime as dt
import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Cleaner
from app.schemas import CleanerAvailability, CleanerCreate, CleanerOut
from app.services import cleaners as cleaner_service

router = APIRouter(prefix="/api/cleaners", tags=["cleaners"])


@router.post("", response_model=CleanerOut, status_code=201)
def sign_up(body: CleanerCreate, response: Response, db: Session = Depends(get_db)) -> Cleaner:
    """Create a cleaner, or sign back in to the active one with the same PayPal email (200, name unchanged) when
    this browser already holds it or `confirmed` is set; otherwise 409. Either way the 24-hour clock restarts."""
    cleaner, created = cleaner_service.sign_up_or_resume(
        db, body.name, body.paypal_email, confirmed=body.confirmed, known_id=body.known_id
    )
    if not created:
        response.status_code = 200
    return cleaner


@router.get("", response_model=list[CleanerAvailability])
def roster(
    date: dt.date,
    available: bool = Query(False, description="Only cleaners who are free that day"),
    db: Session = Depends(get_db),
) -> list[dict]:
    """Active cleaners with `available` for `date`. Also purges expired cleaners (at most once a minute) and
    (re)creates the default cleaner if it is missing."""
    return [
        {"id": c.id, "name": c.name, "is_seed": c.is_seed, "created_at": c.created_at, "available": free}
        for c, free in cleaner_service.get_roster(db, date, only_available=available)
    ]


@router.get("/{cleaner_id}", response_model=CleanerOut)
def get_cleaner(cleaner_id: uuid.UUID, db: Session = Depends(get_db)) -> Cleaner:
    return cleaner_service.get_cleaner(db, cleaner_id)
