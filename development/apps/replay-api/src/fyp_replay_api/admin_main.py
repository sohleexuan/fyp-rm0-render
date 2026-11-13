"""Auth-only factory. No database, replay storage, model or provider imports/startup."""
import json
import time
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from .admin_auth import (ABSOLUTE_SECONDS, COOKIE_NAME, COOKIE_PATH, AdminSettings, AuthService,
                         check_csrf, require_admin, require_identity, valid_username)
from .admin_data_sources import DataSourceService
from .source_availability import SourceAvailabilityService, SOURCES
from .admin_validation_warnings import ValidationWarningService
from .admin_model_versions import ModelVersionService
from .refresh_status import unavailable_status
from .current_validation import empty_status
from .controlled_models import ControlledModelService, VersionError, candidate_versions, identifier, sha
from .wdl_training import TrainingService, uuid as training_uuid
from .wdl_training_contract import TrainingError, selected_plan
from .ou_training import OuTrainingService
from .ou_training_contract import selected_plan as selected_ou_plan
from .poisson_training import PoissonTrainingService
from .poisson_training_contract import selected_plan as selected_poisson_plan
from .candidate_handoff import CandidateHandoffService


async def read_object(request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 2048:
            raise HTTPException(413, 'REQUEST_TOO_LARGE')
        body.extend(chunk)
    try:
        value = json.loads(body)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, UnicodeError):
        raise HTTPException(400, 'INVALID_REQUEST') from None


def cookie(response, settings, value='', *, delete=False):
    response.set_cookie(COOKIE_NAME, value, max_age=0 if delete else ABSOLUTE_SECONDS,
                        path=COOKIE_PATH, secure=not settings.loopback_http,
                        httponly=True, samesite='strict')


def create_app(settings=None, *, clock=time.monotonic, data_source_service=None, source_availability_service=None, validation_warning_service=None, model_version_service=None, controlled_model_service=None, training_service=None, ou_training_service=None, poisson_training_service=None, candidate_handoff_service=None, wdl_review_resolver=None, model_application=None):
    settings = AdminSettings.from_environment() if settings is None else settings
    if type(settings) is not AdminSettings:
        raise ValueError('ADMIN_CONFIGURATION_INVALID')
    settings.validate()
    from .model_application import ApplicationModels,configured_application
    if settings.loopback_http and model_application is None and controlled_model_service is None:
        model_application = configured_application()
    if model_application is not None:
        if (type(model_application) is not ApplicationModels or controlled_model_service is not None
            or wdl_review_resolver is not None or candidate_handoff_service is not None
            or model_version_service is not None and model_version_service is not model_application.reader):
            raise ValueError('MODEL_APPLICATION_SCOPE_MISMATCH')
        model_version_service=model_application.reader
        controlled_model_service=model_application.service()
    @asynccontextmanager
    async def lifespan(application):
        yield
        await run_in_threadpool(application.state.wdl_training.close)
        await run_in_threadpool(application.state.ou_training.close)
        await run_in_threadpool(application.state.poisson_training.close)
    app = FastAPI(title='FYP administrator authentication', version='0.1.0',
                  docs_url=None, redoc_url=None, openapi_url=None,lifespan=lifespan)
    app.state.auth = AuthService(settings, clock)
    app.state.data_sources = DataSourceService() if data_source_service is None else data_source_service
    app.state.source_availability = SourceAvailabilityService() if source_availability_service is None else source_availability_service
    app.state.validation_warnings = ValidationWarningService() if validation_warning_service is None else validation_warning_service
    app.state.model_versions = ModelVersionService() if model_version_service is None else model_version_service
    app.state.model_application=model_application
    app.state.model_control = controlled_model_service if controlled_model_service is not None else ControlledModelService(
        lambda: candidate_versions(app.state.model_versions),review_resolver=wdl_review_resolver)
    if controlled_model_service is not None and wdl_review_resolver is not None:
        if app.state.model_control.review_resolver is not None and app.state.model_control.review_resolver is not wdl_review_resolver:raise ValueError('WDL_REVIEW_SCOPE_MISMATCH')
        app.state.model_control.review_resolver=wdl_review_resolver
    if app.state.model_control.enabled and not settings.loopback_http: raise ValueError('LOCAL_DEVELOPMENT_ONLY')
    app.state.wdl_training = training_service if training_service is not None else TrainingService(lambda:selected_plan(app.state.model_versions))
    if app.state.wdl_training.enabled and not settings.loopback_http: raise ValueError('LOCAL_DEVELOPMENT_ONLY')
    app.state.ou_training = ou_training_service if ou_training_service is not None else OuTrainingService(lambda:selected_ou_plan(app.state.model_versions))
    if app.state.ou_training.enabled and not settings.loopback_http: raise ValueError('LOCAL_DEVELOPMENT_ONLY')
    app.state.poisson_training = poisson_training_service if poisson_training_service is not None else PoissonTrainingService(lambda:selected_poisson_plan(app.state.model_versions))
    if app.state.poisson_training.enabled and not settings.loopback_http: raise ValueError('LOCAL_DEVELOPMENT_ONLY')
    stores=[s.store for s in (app.state.wdl_training,app.state.ou_training,app.state.poisson_training) if s.store is not None]
    if len({s.file.path.resolve() for s in stores})>1:
        raise ValueError('TRAINING_ADMISSION_SCOPE_MISMATCH')
    app.state.candidate_handoff = candidate_handoff_service if candidate_handoff_service is not None else CandidateHandoffService(
        dict(wdl=app.state.wdl_training,ou=app.state.ou_training,goals=app.state.poisson_training),
        store=model_application.candidates if model_application is not None else None)
    handoff=app.state.candidate_handoff
    if handoff.enabled and not settings.loopback_http:raise ValueError('LOCAL_DEVELOPMENT_ONLY')
    if app.state.model_control.candidate_store is not None and app.state.model_control.candidate_store is not handoff.store:raise ValueError('CANDIDATE_CATALOGUE_SCOPE_MISMATCH')
    app.state.model_control.candidate_store=handoff.store

    @app.middleware('http')
    async def no_store(request, call_next):
        try:
            response = await call_next(request)
        except Exception:
            response = JSONResponse({'error': 'SERVICE_UNAVAILABLE'}, status_code=500)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.exception_handler(StarletteHTTPException)
    async def rejected(request, error):
        safe_codes = {'INVALID_CREDENTIALS', 'RATE_LIMITED', 'REQUEST_REJECTED', 'REQUEST_TOO_LARGE',
                      'INVALID_REQUEST', 'AUTHENTICATION_REQUIRED', 'ADMIN_REQUIRED'}
        code = error.detail if isinstance(error.detail, str) and error.detail in safe_codes else 'REQUEST_REJECTED'
        headers = {'Retry-After': error.headers['Retry-After']} if error.status_code == 429 and error.headers else {}
        return JSONResponse({'error': code}, status_code=error.status_code, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, error):
        return JSONResponse({'error': 'INVALID_REQUEST'}, status_code=400)

    auth = APIRouter(prefix='/api/v1/auth')

    @auth.post('/login', dependencies=[Depends(check_csrf)])
    async def login(request: Request):
        value = await read_object(request)
        if (set(value) != {'username', 'password'} or not valid_username(value.get('username'))
                or not isinstance(value.get('password'), str) or not 1 <= len(value['password']) <= 128):
            raise HTTPException(400, 'INVALID_REQUEST')
        # Uvicorn launcher disables proxy headers; forwarded headers never supply the rate-limit key.
        ip = request.client.host if request.client else 'unknown-peer'
        identity = await run_in_threadpool(app.state.auth.authenticate, ip, value['username'], value['password'])
        app.state.auth.sessions.revoke(request.cookies.get(COOKIE_NAME))
        session_id = app.state.auth.sessions.create(identity)
        response = JSONResponse(identity.public())
        cookie(response, settings, session_id)
        return response

    @auth.get('/session')
    def session(identity=Depends(require_identity)):
        return identity.public()

    @auth.post('/logout', status_code=204, dependencies=[Depends(check_csrf)])
    async def logout(request: Request):
        value = await read_object(request)
        if value:
            raise HTTPException(400, 'INVALID_REQUEST')
        app.state.auth.sessions.revoke(request.cookies.get(COOKIE_NAME))
        response = Response(status_code=204)
        cookie(response, settings, delete=True)
        return response

    admin = APIRouter(prefix='/api/v1/admin', dependencies=[Depends(require_admin)])

    @admin.get('/status')
    def status(identity=Depends(require_admin)):
        return identity.public()

    @admin.get('/data-sources')
    def data_sources(request: Request):
        if request.query_params:
            raise HTTPException(400, 'INVALID_REQUEST')
        return app.state.data_sources.status()

    @admin.get('/data-refresh')
    def data_refresh(request: Request):
        if request.query_params:
            raise HTTPException(400, 'INVALID_REQUEST')
        service = getattr(app.state, 'development_preview', None)
        return service.refresh_status() if service is not None else unavailable_status()

    @admin.get('/source-availability')
    def source_availability(request: Request):
        if request.query_params:
            raise HTTPException(400, 'INVALID_REQUEST')
        return app.state.source_availability.status()

    @admin.post('/source-availability/{source_id}/check', dependencies=[Depends(check_csrf)])
    async def check_source_availability(request: Request, source_id: str):
        if request.query_params or source_id not in SOURCES or await read_object(request):
            raise HTTPException(400, 'INVALID_REQUEST')
        return await run_in_threadpool(app.state.source_availability.check, source_id)

    @admin.get('/validation-warnings')
    def validation_warnings(request: Request):
        if request.query_params:
            raise HTTPException(400, 'INVALID_REQUEST')
        return app.state.validation_warnings.status()

    @admin.get('/current-validation-warnings')
    def current_validation_warnings(request: Request):
        if request.query_params:
            raise HTTPException(400, 'INVALID_REQUEST')
        service = getattr(app.state, 'development_preview', None)
        return service.validation_warnings() if service is not None else empty_status()

    @admin.get('/model-versions')
    def model_versions(request: Request):
        if request.query_params:
            raise HTTPException(400, 'INVALID_REQUEST')
        return app.state.model_versions.status()

    @admin.get('/model-control')
    def model_control(request: Request):
        if request.query_params: raise HTTPException(400, 'INVALID_REQUEST')
        try: return app.state.model_control.status()
        except VersionError as error:
            return JSONResponse({'error':error.code,'committed':False},status_code=error.status)

    @admin.post('/model-control/{task}/activate')
    async def activate_model(request: Request, task: str, identity=Depends(require_admin)):
        if request.query_params or task not in ('wdl','ou','goals'): raise HTTPException(400, 'INVALID_REQUEST')
        value = await read_object(request)
        if set(value) != {'version_id','expected_revision'} or not identifier(value.get('version_id')) or not sha(value.get('expected_revision')):
            raise HTTPException(400, 'INVALID_REQUEST')
        try:
            return await run_in_threadpool(app.state.model_control.activate,task,value['version_id'],value['expected_revision'],identity.username)
        except VersionError as error:
            return JSONResponse({'error':error.code,'committed':False,'blocking_reasons':error.reasons},status_code=error.status)

    @admin.get('/candidate-handoff')
    def candidate_handoff_status(request: Request):
        if request.query_params:raise HTTPException(400,'INVALID_REQUEST')
        try:return app.state.candidate_handoff.status()
        except VersionError as error:return JSONResponse({'error':error.code,'committed':False},status_code=error.status)

    @admin.post('/candidate-handoff/{task}')
    async def retain_candidate(request: Request,task: str,identity=Depends(require_admin)):
        if request.query_params or task not in ('wdl','ou','goals'):raise HTTPException(400,'INVALID_REQUEST')
        value=await read_object(request)
        if (set(value)!={'job_id','artifact_id','evaluation_id'} or not training_uuid(value.get('job_id'))
            or any(not identifier(value.get(k)) for k in ('artifact_id','evaluation_id'))):raise HTTPException(400,'INVALID_REQUEST')
        try:return await run_in_threadpool(app.state.candidate_handoff.retain,task,value['job_id'],value['artifact_id'],value['evaluation_id'],identity.username)
        except VersionError as error:return JSONResponse({'error':error.code,'committed':False},status_code=error.status)

    def training_routes(task):
        routes=APIRouter(prefix='/'+task+'-training')
        def service():return getattr(app.state,task+'_training')
        @routes.get('')
        def training_status(request: Request):
            if request.query_params: raise HTTPException(400, 'INVALID_REQUEST')
            try: return service().status()
            except TrainingError as error: return JSONResponse({'error':error.code,'accepted':False},status_code=error.status)

        @routes.post('/jobs')
        async def start_training(request: Request, identity=Depends(require_admin)):
            if request.query_params: raise HTTPException(400, 'INVALID_REQUEST')
            value = await read_object(request)
            if (set(value)!={'plan_id','dataset_snapshot_id','configuration_id','plan_sha256','request_id'}
                or any(not identifier(value.get(k)) for k in ('plan_id','dataset_snapshot_id','configuration_id'))
                or not sha(value.get('plan_sha256')) or not training_uuid(value.get('request_id'))): raise HTTPException(400,'INVALID_REQUEST')
            try: return await run_in_threadpool(service().start,value,identity.username)
            except TrainingError as error: return JSONResponse({'error':error.code,'accepted':False},status_code=error.status)

        @routes.post('/jobs/{job_id}/interrupt')
        async def interrupt_training(request: Request, job_id: str):
            if request.query_params or not training_uuid(job_id) or await read_object(request): raise HTTPException(400,'INVALID_REQUEST')
            try: return await run_in_threadpool(service().interrupt,job_id)
            except TrainingError as error: return JSONResponse({'error':error.code,'accepted':False},status_code=error.status)
        admin.include_router(routes)
    training_routes('wdl');training_routes('ou');training_routes('poisson')

    app.include_router(auth)
    app.include_router(admin)
    return app
