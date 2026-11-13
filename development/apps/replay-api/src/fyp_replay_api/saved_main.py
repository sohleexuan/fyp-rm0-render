"""Dedicated saved application; startup never imports, migrates or publishes."""
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI,Request
from fastapi.exceptions import RequestValidationError,ResponseValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from .errors import ApiError,public_error
from .saved_routes import router
from .saved_settings import SavedSettings


def create_app(settings=None,*,request_provider=None):
    settings=SavedSettings() if settings is None else settings
    if type(settings) is not SavedSettings or settings.profile!="saved_evidence" or settings.final_test_authorized is not False: raise ValueError("SAVED_SETTINGS_REQUIRED")
    if request_provider is not None:
        if not settings.allow_synthetic_test_catalog or not settings.database_url.get_secret_value().endswith("/fyp_replay_test"): raise ValueError("FICTIONAL_TEST_PROVIDER_REQUIRED")
        provider=request_provider
    else:
        from .saved_db import SavedRuntimeDatabase
        provider=SavedRuntimeDatabase(settings)

    @asynccontextmanager
    async def lifespan(app):
        try: yield
        finally: provider.dispose()

    app=FastAPI(title="FYP saved-evidence historical replay",version="0.1.0",lifespan=lifespan,
                description="Historical replay of retained values. Reconstructed inputs and unverified historical receipts; no predictive execution.")
    app.state.request_provider=provider; app.state.saved_settings=settings

    @app.middleware("http")
    async def identity(request:Request,call_next):
        request.state.request_id=str(uuid4())
        response=await call_next(request)
        response.headers["X-Request-ID"]=request.state.request_id; response.headers["Cache-Control"]="no-store"
        return response

    def response(request,error):
        value=public_error(error,request.state.request_id).model_dump(mode="json")
        if error.code=="NOT_FOUND": value["error"]["message"]="The selected saved catalog item is unavailable."
        if error.code=="CATALOG_UNAVAILABLE": value["error"]["message"]="No saved catalog is active."
        return JSONResponse(status_code=error.status,content=value,headers={"Cache-Control":"no-store","X-Request-ID":request.state.request_id})

    @app.exception_handler(ApiError)
    async def domain(request,error): return response(request,error)

    @app.exception_handler(RequestValidationError)
    async def query(request,error): return response(request,ApiError("INVALID_QUERY",422))

    @app.exception_handler(ValidationError)
    @app.exception_handler(ResponseValidationError)
    async def evidence(request,error): return response(request,ApiError("INVALID_RETAINED_EVIDENCE",500))

    @app.exception_handler(HTTPException)
    async def transport(request,error):
        code="NOT_FOUND" if error.status_code==404 else "METHOD_NOT_ALLOWED" if error.status_code==405 else "REQUEST_REJECTED"
        result=response(request,ApiError(code,error.status_code))
        if error.status_code==405: result.headers["Allow"]="GET"
        return result

    @app.exception_handler(Exception)
    async def unexpected(request,error): return response(request,ApiError("SERVICE_FAILURE",500))

    app.include_router(router)
    return app
