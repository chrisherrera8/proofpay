"""PayPal webhook receiver: checks the signature and the body, then hands the event to the service."""
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.paypal.client import PayPalClient, get_paypal_client
from app.services.webhooks import handle_paypal_event

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


@router.post("/paypal")
async def paypal_webhook(
    request: Request,
    db: Session = Depends(get_db),
    paypal: PayPalClient = Depends(get_paypal_client),
) -> dict[str, str]:
    if not get_settings().paypal_webhook_id:
        raise HTTPException(503, "PAYPAL_WEBHOOK_ID is not set")
    body = await request.body()  # the exact bytes PayPal signed
    if not paypal.verify_webhook(request.headers, body):
        raise HTTPException(400, "Invalid webhook signature")

    try:
        event = json.loads(body)
        event["event_type"]
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "Malformed webhook body") from None

    handle_paypal_event(db, event)
    return {"status": "ok"}
