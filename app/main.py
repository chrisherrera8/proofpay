import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import approvals, cleaners, jobs, maintenance, payments, photos, verification, webhooks
from app.api.errors import register_error_handlers
from app.config import get_settings
from app.db import SessionLocal
from app.services.cleaners import ensure_default_cleaner

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Best effort: the roster endpoint also creates the default cleaner if this fails.
    try:
        with SessionLocal() as db:
            ensure_default_cleaner(db)
    except Exception:
        log.exception("Could not create the default cleaner at startup")
    yield


app = FastAPI(title="ProofPay", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(jobs.router)
app.include_router(payments.router)
app.include_router(photos.router)
app.include_router(verification.router)
app.include_router(cleaners.router)
app.include_router(maintenance.router)
app.include_router(approvals.router)
app.include_router(webhooks.router)
register_error_handlers(app)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
