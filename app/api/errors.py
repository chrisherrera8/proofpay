"""Turns service-layer errors into HTTP responses. The body is always {"detail": message}, like HTTPException's."""
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.services.errors import (Conflict, InvalidInput, MissingPhotos, NotFound, PaymentNotAuthorized, ServiceError,
                                 UpstreamError)
from app.services.state_machine import InvalidTransition
from app.vision import VisionError

STATUS_CODES: dict[type[ServiceError], int] = {
    InvalidInput: 400,
    PaymentNotAuthorized: 402,
    NotFound: 404,
    Conflict: 409,
    MissingPhotos: 422,
    UpstreamError: 502,
}


def _service_error(_: Request, exc: ServiceError) -> JSONResponse:
    return JSONResponse(status_code=STATUS_CODES[type(exc)], content={"detail": str(exc)})


def _invalid_transition(_: Request, exc: InvalidTransition) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


def _vision_error(_: Request, exc: VisionError) -> JSONResponse:
    # Raised when the provider can't even be built (e.g. no API key); runtime failures are handled in the service.
    return JSONResponse(status_code=503, content={"detail": f"Vision check unavailable: {exc}"})


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ServiceError, _service_error)
    app.add_exception_handler(InvalidTransition, _invalid_transition)
    app.add_exception_handler(VisionError, _vision_error)
