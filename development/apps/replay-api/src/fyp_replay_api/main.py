"""Injected data-only app factory, with no startup writes or automatic activation."""
from contextlib import asynccontextmanager
import os
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from .errors import ApiError, public_error
from .routes import router
from .services import DisplayService
from .settings import Settings
from .synthetic_repository import SyntheticOutcomeRepository, SyntheticReplayRepository


def create_app(settings: Settings | None = None, replay_repository=None, outcome_repository=None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    if type(settings) is not Settings or settings.profile != "synthetic" or settings.final_test_authorized is not False:
        raise ValueError("SYNTHETIC_SETTINGS_REQUIRED")
    if settings.migration_database_url is not None or any(key.startswith("FYP_REPLAY_TEST_") for key in os.environ):
        raise ValueError("TOOL_SETTINGS_FORBIDDEN_AT_RUNTIME")
    database = None
    service = None
    if settings.backend == "memory":
        replays = replay_repository if replay_repository is not None else SyntheticReplayRepository(settings)
        outcomes = outcome_repository if outcome_repository is not None else SyntheticOutcomeRepository(settings)
        service = DisplayService(replays, outcomes)
    else:
        if replay_repository is not None or outcome_repository is not None:
            raise ValueError("POSTGRES_REQUEST_PROVIDER_REQUIRED")
        from .db import RuntimeDatabase
        database = RuntimeDatabase(settings)

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            if database is not None:
                database.dispose()

    app = FastAPI(title="FYP synthetic saved-result replay", version="0.1.0", lifespan=lifespan,
        description="Synthetic demonstration only. Saved display; no model loading, reconstruction or inference.")
    app.state.display_service = service
    app.state.runtime_database = database

    @app.middleware("http")
    async def request_identity(request: Request, call_next):
        request.state.request_id = str(uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ApiError)
    async def domain_error(request: Request, error: ApiError):
        return JSONResponse(status_code=error.status, content=public_error(error, request.state.request_id).model_dump(mode="json"))

    @app.exception_handler(RequestValidationError)
    async def query_error(request: Request, error: RequestValidationError):
        return JSONResponse(status_code=422, content=public_error(ApiError("INVALID_QUERY", 422), request.state.request_id).model_dump(mode="json"))

    @app.exception_handler(HTTPException)
    async def transport_error(request: Request, error: HTTPException):
        code = "NOT_FOUND" if error.status_code == 404 else "METHOD_NOT_ALLOWED" if error.status_code == 405 else "REQUEST_REJECTED"
        return JSONResponse(status_code=error.status_code, content=public_error(ApiError(code, error.status_code), request.state.request_id).model_dump(mode="json"),
            headers={"Allow": "GET"} if error.status_code == 405 else {})

    @app.exception_handler(ValidationError)
    @app.exception_handler(ResponseValidationError)
    async def evidence_error(request: Request, error: ValidationError):
        return JSONResponse(status_code=500, content=public_error(ApiError("INVALID_RETAINED_EVIDENCE", 500), request.state.request_id).model_dump(mode="json"),
            headers={"Cache-Control": "no-store", "X-Request-ID": request.state.request_id})

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, error: Exception):
        return JSONResponse(status_code=500, content=public_error(ApiError("SERVICE_FAILURE", 500), request.state.request_id).model_dump(mode="json"),
            headers={"Cache-Control": "no-store", "X-Request-ID": request.state.request_id})

    app.include_router(router)
    return app
