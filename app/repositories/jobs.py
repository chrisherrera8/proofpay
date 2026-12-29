import datetime as dt
import uuid

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy import delete as sql_delete
from sqlalchemy.orm import Session, selectinload

from app.models import Approval, ChecklistItem, Job, JobStatus, Payment, Payout, Photo, Verification

# A job that never got authorized stops holding its cleaner for the day after this long.
UNPAID_HOLD = dt.timedelta(minutes=30)

# Everything JobOut shows, so serializing a job (or a list of them) needs no per-job query.
_WITH_DETAILS = (selectinload(Job.checklist_items), selectinload(Job.payment), selectinload(Job.verification),
                 selectinload(Job.decision_event), selectinload(Job.payout), selectinload(Job.cleaner))


def get(db: Session, job_id: uuid.UUID) -> Job | None:
    return db.get(Job, job_id)


def get_with_details(db: Session, job_id: uuid.UUID) -> Job | None:
    return db.scalar(select(Job).options(*_WITH_DETAILS).where(Job.id == job_id))


def get_for_update(db: Session, job_id: uuid.UUID) -> Job | None:
    """Locks the row until the transaction ends."""
    return db.scalar(select(Job).where(Job.id == job_id).with_for_update())


def list_for_cleaner(
    db: Session, cleaner_id: uuid.UUID, *, status: JobStatus | None, limit: int, offset: int
) -> list[Job]:
    stmt = (
        select(Job).options(*_WITH_DETAILS).where(Job.cleaner_id == cleaner_id)
        .order_by(Job.created_at.desc(), Job.id).limit(limit).offset(offset)
    )
    if status:
        stmt = stmt.where(Job.status == status.value)
    return list(db.scalars(stmt))


def add(db: Session, job: Job) -> None:
    db.add(job)
    db.flush()  # assigns job.id


def _still_holds_the_day():
    """SQL condition on Job: the job still keeps its cleaner busy for its day.

    Anything past BOOKED counts, and a BOOKED job counts for UNPAID_HOLD. PAID_OUT does not: the work is done and
    paid, so the cleaner can be booked again that day. REJECTED counts on purpose: it can be re-cleaned."""
    return and_(Job.status != JobStatus.PAID_OUT.value,
                or_(Job.status != JobStatus.BOOKED.value, Job.created_at > func.now() - UNPAID_HOLD))


def cleaner_is_booked(cleaner_id, date: dt.date):
    """SQL condition: this cleaner (an id or a column) has a job that day that still holds the day."""
    return exists().where(and_(Job.cleaner_id == cleaner_id, Job.service_date == date, _still_holds_the_day()))


def is_cleaner_booked(db: Session, cleaner_id: uuid.UUID, date: dt.date) -> bool:
    return bool(db.scalar(select(cleaner_is_booked(cleaner_id, date))))


def day_is_claimed_by_another(db: Session, job: Job) -> bool:
    """True if a different job already holds this job's cleaner for its day (jobs with no cleaner never conflict)."""
    if job.cleaner_id is None or job.service_date is None:
        return False
    holds = and_(Job.cleaner_id == job.cleaner_id, Job.service_date == job.service_date, Job.id != job.id,
                 _still_holds_the_day())
    return bool(db.scalar(select(exists().where(holds))))


def delete(db: Session, job_id: uuid.UUID) -> None:
    delete_with_children(db, [job_id])
    db.expire_all()  # the bulk deletes bypass the ORM's view of the job and its relationships


def delete_with_children(db: Session, job_ids) -> dict[str, int]:
    """Delete the jobs whose ids are in `job_ids` (a list or a subquery) and every row that belongs to them, except
    the audit log. Returns how many jobs and photos went."""
    photos = db.execute(sql_delete(Photo).where(Photo.job_id.in_(job_ids))).rowcount
    for child in (Verification, Payout, Approval, Payment, ChecklistItem):
        db.execute(sql_delete(child).where(child.job_id.in_(job_ids)))
    jobs = db.execute(sql_delete(Job).where(Job.id.in_(job_ids))).rowcount
    return {"jobs": jobs, "photos": photos}
