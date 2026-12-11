"""Explicit HTTPS composition for the retained three-model development demo.

The host uses Secure cookies and the original authentication, CSRF, model,
input, result and explanation validators. It replaces only the local-only
factory composition policy. Outputs retain their original development scope.
"""
from contextlib import asynccontextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import time

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

import fyp_replay_api
from fyp_replay_api.admin_auth import (
    AdminSettings, AuthService, COOKIE_NAME, check_csrf, require_admin, require_identity,
    valid_username,
)
from fyp_replay_api.admin_main import cookie, read_object
from fyp_replay_api.admin_data_sources import DataSourceService
from fyp_replay_api.admin_model_versions import ModelVersionService
from fyp_replay_api.admin_validation_warnings import ValidationWarningService
from fyp_replay_api.source_availability import SourceAvailabilityService, SOURCES
from fyp_replay_api.refresh_status import unavailable_status
from fyp_replay_api.current_validation import empty_status
from fyp_replay_api.controlled_models import (
    VersionError, identifier, sha,
)
from fyp_replay_api.wdl_training import TrainingService, uuid as training_uuid
from fyp_replay_api.wdl_training_contract import TrainingError, selected_plan
from fyp_replay_api.ou_training import OuTrainingService
from fyp_replay_api.ou_training_contract import selected_plan as selected_ou_plan
from fyp_replay_api.poisson_training import PoissonTrainingService
from fyp_replay_api.poisson_training_contract import selected_plan as selected_poisson_plan
from fyp_replay_api.candidate_handoff import CandidateHandoffService

from cloud_db import LOCAL_HISTORY_CONFIG_ENV, configured_store
from cloud_shap import NeonSavedShapService
from cloud_strict_bundle import restore_strict_bundle
from cloud_workers import build_retained_control, CloudPreviewProcess, CloudSavedShapProcess

DEVELOPMENT = Path(fyp_replay_api.__file__).resolve().parents[4]
ORIGINAL = DEVELOPMENT.parent / 'fyp'


def cgroup_stats():
    """Read this container's CPU and memory accounting without exposing paths."""
    root = Path('/sys/fs/cgroup')

    def read(name):
        try:
            return (root / name).read_text(encoding='ascii').strip()
        except (OSError, UnicodeError):
            return ''

    def integer(value):
        try:
            return int(value)
        except ValueError:
            return None

    def values(name):
        return dict(line.split(None, 1) for line in read(name).splitlines() if ' ' in line)

    v2_cpu = read('cpu.max').split()
    if len(v2_cpu) == 2:
        cpu_stat = values('cpu.stat')
        memory = {key: integer(read('memory.' + file)) for key, file in (
            ('current_bytes', 'current'), ('peak_bytes', 'peak'), ('limit_bytes', 'max'),
        )}
        cpu = {
            'quota_us': integer(v2_cpu[0]), 'period_us': integer(v2_cpu[1]),
            'usage_us': integer(cpu_stat.get('usage_usec', '')),
            'throttled_us': integer(cpu_stat.get('throttled_usec', '')),
        }
        return {'cgroup_version': 2, 'cpu': cpu, 'memory': memory}

    quota = integer(read('cpu/cpu.cfs_quota_us'))
    if quota is None:
        return {'cgroup_version': None, 'cpu': None, 'memory': None}
    cpu_stat = values('cpu/cpu.stat')
    usage_ns = integer(read('cpuacct/cpuacct.usage') or read('cpu/cpuacct.usage'))
    throttled_ns = integer(cpu_stat.get('throttled_time', ''))
    cpu = {
        'quota_us': quota if quota >= 0 else None,
        'period_us': integer(read('cpu/cpu.cfs_period_us')),
        'usage_us': usage_ns // 1000 if usage_ns is not None else None,
        'throttled_us': throttled_ns // 1000 if throttled_ns is not None else None,
    }
    memory = {key: integer(read('memory/memory.' + file)) for key, file in (
        ('current_bytes', 'usage_in_bytes'), ('peak_bytes', 'max_usage_in_bytes'),
        ('limit_bytes', 'limit_in_bytes'),
    )}
    return {'cgroup_version': 1, 'cpu': cpu, 'memory': memory}


def hosted_admin(settings, control, *, local_isolated=False, archive_mode=False):
    """Original admin handlers under the explicit hosted composition policy."""
    if type(settings) is not AdminSettings or settings.loopback_http != local_isolated:
        raise ValueError('CLOUD_HTTPS_AUTHENTICATION_REQUIRED')
    settings.validate()
    if (not control.enabled or control.activation_authorized or not control.execution_authorized
            or control.candidate_store is not None):
        raise ValueError('CLOUD_RETAINED_CONTROL_SCOPE_REQUIRED')
    versions = control.versions()
    if len(versions) != 3 or any('training' in version['content'] for version in versions):
        raise ValueError('CLOUD_RETAINED_CONTROL_SCOPE_REQUIRED')

    @asynccontextmanager
    async def lifespan(application):
        yield
        await run_in_threadpool(application.state.wdl_training.close)
        await run_in_threadpool(application.state.ou_training.close)
        await run_in_threadpool(application.state.poisson_training.close)

    app = FastAPI(title='FYP retained development demonstration', version='0.1.0',
                  docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.auth = AuthService(settings, time.monotonic)
    app.state.data_sources = DataSourceService(ORIGINAL)
    def archived_probe(_requested):
        return 'unknown', 'NOT_CONFIGURED', None

    app.state.source_availability = SourceAvailabilityService(
        probes=dict.fromkeys(SOURCES, archived_probe) if archive_mode else None)
    app.state.validation_warnings = ValidationWarningService(ORIGINAL)
    app.state.model_versions = ModelVersionService(ORIGINAL)
    app.state.model_application = None
    app.state.model_control = control
    app.state.wdl_training = TrainingService(lambda: selected_plan(app.state.model_versions))
    app.state.ou_training = OuTrainingService(lambda: selected_ou_plan(app.state.model_versions))
    app.state.poisson_training = PoissonTrainingService(lambda: selected_poisson_plan(app.state.model_versions))
    app.state.candidate_handoff = CandidateHandoffService(dict(
        wdl=app.state.wdl_training, ou=app.state.ou_training, goals=app.state.poisson_training,
    ))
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

    @admin.get('/runtime-stats')
    def runtime_stats():
        stats = cgroup_stats()
        probes = app.state.source_availability.status()['sources']
        probe_requests = sum(probe['requests_made'] for probe in probes)
        if archive_mode:
            provider = app.state.upcoming_service.provider
            stats.update(source_mode='archive', archive_reads=provider.local_reads,
                         provider_requests=probe_requests)
        else:
            client = app.state.upcoming_service.results.client
            stats.update(source_mode='provider', schedule_api_requests=client.request_count,
                         schedule_csv_requests=client.csv_request_count,
                         provider_requests=client.request_count + client.csv_request_count + probe_requests)
        prepared = getattr(app.state.preparation_service.evidence_reader, 'prepared_store', None)
        if prepared is not None:
            stats['strict_preparation_provider_requests'] = prepared.provider_requests
            stats['provider_requests'] += stats['strict_preparation_provider_requests']
        return stats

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



def background_references():
    """Relocate the three pinned background files while preserving their bytes."""
    from fyp_replay_api.retained_shap_backgrounds import background_references as retained_background_references
    return retained_background_references(DEVELOPMENT)


class HistoricalReplayRouter:
    """Route the original synthetic catalogue through its own unchanged app."""

    prefixes = ('/api/v1/fixtures', '/api/v1/replay-records', '/api/v1/model-versions')

    def __init__(self, app, replay):
        self.app = app
        self.replay = replay

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http' and any(
            scope['path'] == prefix or scope['path'].startswith(prefix + '/')
            for prefix in self.prefixes
        ):
            clean_scope = dict(scope, headers=[
                (name, value) for name, value in scope['headers'] if name.lower() != b'cookie'
            ])
            return await self.replay(clean_scope, receive, send)
        return await self.app(scope, receive, send)


def mount_frontend(app):
    legacy_directory = Path(os.environ.get(
        'FYP_CLOUD_WEB_DIST', str(DEVELOPMENT / 'apps/replay-web/dist')
    ))
    if not legacy_directory.is_absolute() or not (legacy_directory / 'index.html').is_file():
        raise ValueError('CLOUD_COMPILED_FRONTEND_REQUIRED')
    matchmind_dist = os.environ.get('FYP_MATCHMIND_WEB_DIST')
    if not matchmind_dist:
        app.mount('/', StaticFiles(directory=legacy_directory, html=True), name='compiled-frontend')
        return

    directory = Path(matchmind_dist)
    index = directory / 'index.html'
    if not directory.is_absolute() or not index.is_file():
        raise ValueError('MATCHMIND_COMPILED_FRONTEND_REQUIRED')

    @app.api_route('/', methods=['GET', 'HEAD'], include_in_schema=False)
    def home(request: Request):
        if len(request.query_params) == 1:
            view = request.query_params.get('view')
            if view in ('league', 'upcoming'):
                return RedirectResponse('/')
            if view == 'replay':
                return RedirectResponse('/replay')
            if view in {'admin', 'development-history', 'forecast-evaluation',
                        'saved-predictions', 'public-forecast-evaluation'}:
                return RedirectResponse(f'/legacy/?view={view}')
        return FileResponse(index, media_type='text/html')

    def matchmind_page():
        return FileResponse(index, media_type='text/html')

    for path in ('/table', '/stats', '/performance', '/performance/importance', '/replay'):
        app.add_api_route(path, matchmind_page, methods=['GET', 'HEAD'], include_in_schema=False)

    @app.api_route('/admin', methods=['GET', 'HEAD'], include_in_schema=False)
    @app.api_route('/admin/{page:path}', methods=['GET', 'HEAD'], include_in_schema=False)
    def admin_page():
        return RedirectResponse('/legacy/?view=admin')

    app.mount('/legacy', StaticFiles(directory=legacy_directory, html=True), name='legacy-frontend')
    app.mount('/', StaticFiles(directory=directory), name='matchmind-static')


def create_app():
    """Create the HTTPS host using real retained models and the original services."""
    from fyp_replay_api.admin_calibration import CalibrationService, router as calibration_router
    from fyp_replay_api.current_season import CurrentSeasonResults
    from fyp_replay_api.development_history import HistoryService, router as history_router
    from fyp_replay_api.development_preview import ObservedSchedule, PreviewService, router as preview_router
    from fyp_replay_api.forecast_evaluation import router as evaluation_router
    from fyp_replay_api.local_history import LocalHistoryReader, LocalHistorySettings
    from fyp_replay_api.local_readonly_config import load_config
    from fyp_replay_api.main import create_app as synthetic_replay_app
    from fyp_replay_api.ou_shap_display import OuShapDisplayService, router as ou_shap_router
    from fyp_replay_api.poisson_shap_display import PoissonShapDisplayService, router as goals_shap_router
    from fyp_replay_api.prediction_inference import router as closed_inference_router
    from fyp_replay_api.prediction_preparation import (
        PreparationService, registered_model_check, router as preparation_router, strict_admin_router,
    )
    from fyp_replay_api.public_predictions import (
        PublicPredictionService, PublicForecastService, router as public_router, forecast_router,
    )
    from fyp_replay_api.saved_shap import router as saved_shap_router
    from fyp_replay_api.result_linking import CachedFinalResults, ResultLinkService
    from fyp_replay_api.strict_history import StrictHistoryReader
    from fyp_replay_api.strict_release_config import configured_strict_source
    from fyp_replay_api.upcoming import (
        FootballDataClient, router as schedule_router, utc_now,
    )
    from fyp_replay_api.wdl_shap_display import ShapDisplayService, router as wdl_shap_router

    state_directory = Path(os.environ.get('FYP_CLOUD_STATE_DIR', '/tmp/fyp-cloud'))
    if not state_directory.is_absolute():
        raise ValueError('CLOUD_STATE_DIRECTORY_MUST_BE_ABSOLUTE')
    if restore_strict_bundle(state_directory) is None:
        strict = configured_strict_source()
    else:
        strict = configured_strict_source(require_external_transport=True)
    settings = AdminSettings.from_environment()
    local_isolated = bool(os.environ.get(LOCAL_HISTORY_CONFIG_ENV))
    if local_isolated and (strict is None or not settings.loopback_http):
        raise ValueError('CLOUD_LOCAL_DATABASE_REQUIRES_STRICT_LOOPBACK')
    offline_flag = os.environ.get('FYP_STRICT_FORECAST_OFFLINE_SCHEDULE', '0')
    if offline_flag not in ('0', '1'):
        raise ValueError('INVALID_STRICT_OFFLINE_SCHEDULE_MODE')
    offline_schedule = offline_flag == '1'
    if offline_schedule and (strict is None or not local_isolated):
        raise ValueError('STRICT_OFFLINE_SCHEDULE_REQUIRES_LOCAL_HISTORY')
    control = build_retained_control(DEVELOPMENT)
    app = hosted_admin(settings, control, local_isolated=local_isolated, archive_mode=offline_schedule)
    config = load_config()
    schedule_directory = state_directory / 'schedule'
    schedule_directory.mkdir(parents=True, exist_ok=True)
    history_store = configured_store()
    if offline_schedule:
        schedule = strict.offline_schedule(clock=utc_now)
    else:
        original_cache = DEVELOPMENT / config.value['schedule_cache']
        from cloud_schedule import PostgresScheduleSnapshots, ScheduleSnapshotError
        from fyp_replay_api.source_archive import ArchivedSeasonClient, PostgresSourceArchive

        snapshots = PostgresScheduleSnapshots(history_store.database, clock=utc_now)
        source_archive = PostgresSourceArchive(history_store.database, clock=utc_now)
        client = ArchivedSeasonClient(
            FootballDataClient(os.environ.get('FOOTBALL_DATA_API_KEY'), max_requests=2),
            source_archive, clock=utc_now,
        )
        results = CurrentSeasonResults(client, schedule_directory, utc_now, refresh_on_read=False,
                                       snapshot_store=snapshots)
        # Only the separately recorded accepted inventory can replace the packaged fallback.
        try:
            capture = snapshots.latest(2502, now=utc_now(), aliases=results.aliases)
        except ScheduleSnapshotError as error:
            logging.getLogger('uvicorn.error').warning('Cached schedule fallback at startup (%s)', error)
            capture = None
        if capture is None:
            capture = json.loads((original_cache / 'season-2502.json').read_bytes())
            log = schedule_directory / 'fetch-log.jsonl'
            if not log.exists() and (original_cache / 'fetch-log.jsonl').is_file():
                shutil.copyfile(original_cache / 'fetch-log.jsonl', log)
        anchor = results.restore(capture).summary
        schedule = ObservedSchedule(results, anchor, utc_now)
    if strict is None:
        reader = LocalHistoryReader(
            utc_now,
            LocalHistorySettings(
                DEVELOPMENT / 'apps/replay-api/config/provider-history-base.csv',
                ORIGINAL / 'data/processed/increment1-v1/configuration.json',
            ),
            current_results=results,
            source_archive=source_archive,
        )
    else:
        from fyp_replay_api.collected_history import CollectedHistorySource
        from fyp_replay_api.prepared_fixture_store import PreparedFixtureStore
        from fyp_replay_api.strict_season_archive import StrictSeasonArchives, SeasonArchiveSchedule
        from cloud_strict_bundle import BUNDLE_SHA256_ENV
        season_archives = None
        if all(isinstance(selection.source, CollectedHistorySource) for selection in strict.selections.values()):
            muse_capture_file = os.environ.get('FYP_STRICT_MUSE_CAPTURE_PUBLIC_KEY_FILE')
            muse_capture_path = (Path(muse_capture_file) if muse_capture_file
                                 else Path(__file__).with_name('muse-capture-public.pem'))
            if not muse_capture_path.is_absolute():
                raise ValueError('MUSE_CAPTURE_PUBLIC_KEY_PATH_MUST_BE_ABSOLUTE')
            muse_capture_key = muse_capture_path.read_bytes() if muse_capture_file or muse_capture_path.is_file() else None
            season_archives = StrictSeasonArchives(
                strict, history_store.database, state_directory / 'accepted-seasons',
                additional_public_key=Path(__file__).with_name('muse-collector-public.pem').read_bytes(),
                muse_capture_public_key=muse_capture_key)
            app.state.season_archives = season_archives
            for selection in strict.selections.values():
                selection.source.accepted_season_archives = season_archives
            schedule = SeasonArchiveSchedule(season_archives, schedule)
        prepared_path = os.environ.get('FYP_STRICT_PREPARED_DIRECTORY')
        if prepared_path is None and os.environ.get(BUNDLE_SHA256_ENV):
            prepared_path = str(state_directory / 'prepared-fixture-cache')
        prepared_store = None
        if prepared_path is not None:
            durable = Path(prepared_path)
            release_digest = os.environ.get(BUNDLE_SHA256_ENV)
            if not release_digest or not durable.is_absolute():
                raise ValueError('STRICT_DURABLE_PREPARATION_DIRECTORY_REQUIRED')
            prepared_store = PreparedFixtureStore(durable, release_digest, strict, history_store.database,
                                                 postgres=True, archive_service=season_archives)
        reader = StrictHistoryReader(utc_now, strict, prepared_store=prepared_store)
    preparation = PreparationService(schedule, reader, prepared_input_enabled=strict is None,
                                     strict_schedule=strict is not None,
                                     model_check=registered_model_check(control, ORIGINAL))
    runner = CloudPreviewProcess(DEVELOPMENT, work_directory=state_directory / 'workers')
    preview = PreviewService(
        schedule, reader, enabled=True, runner=runner, model_control=control, max_runs=2,
        per_fixture_limit=getattr(reader, 'prepared_store', None) is not None,
        strict_preflight=preparation.admit_local_strict if strict is not None else None,
    )
    history = HistoryService(True, history_store, preview, read_enabled=True)
    preview.history_service = history
    saved_shap = NeonSavedShapService(
        DEVELOPMENT, database=history_store.database, directory=state_directory / 'saved-shap-results',
        backgrounds=background_references(), enabled=True, authorized=True,
        runner_factory=lambda root: CloudSavedShapProcess(root, work_directory=state_directory / 'workers'),
    )
    calibration = CalibrationService(root=ORIGINAL, enabled=True)
    app.state.upcoming_service = schedule
    app.state.preparation_service = preparation
    app.state.development_preview = preview
    app.state.development_history = history
    app.state.result_linking = ResultLinkService(history_store, CachedFinalResults(schedule_directory))
    app.state.saved_shap = saved_shap
    app.state.calibration = calibration
    app.state.wdl_shap_display = ShapDisplayService()
    app.state.ou_shap_display = OuShapDisplayService()
    app.state.poisson_shap_display = PoissonShapDisplayService()
    app.state.public_predictions = PublicPredictionService(
        allowed_records={key: record['content_sha256'] for key, record in config.public_predictions.items()},
        admission_store=history_store if strict is not None else None,
        calibration_service=calibration,
    )
    app.state.public_forecasts = PublicForecastService(allowed_records=config.public_forecasts)
    for router in (
        schedule_router, preparation_router, closed_inference_router, preview_router,
        history_router, evaluation_router, calibration_router, public_router, forecast_router,
        saved_shap_router, wdl_shap_router, ou_shap_router, goals_shap_router,
    ):
        app.include_router(router)
    if getattr(reader, 'prepared_store', None) is not None:
        app.include_router(strict_admin_router)
    if getattr(app.state, 'season_archives', None) is not None:
        from fyp_replay_api.admin_strict_import import router as strict_import_router
        app.include_router(strict_import_router)

    from fyp_replay_api.league import router as league_router
    from fyp_replay_api.forecast_jobs import ForecastJobs, router as jobs_router
    from matchmind_matchdays import router as matchmind_matchdays_router
    app.include_router(league_router)
    app.include_router(jobs_router)
    app.include_router(matchmind_matchdays_router)
    app.state.forecast_jobs = ForecastJobs(preview,preparation,history,app.state.public_predictions,
        enabled=strict is not None and not local_isolated and os.getenv(
            'FYP_AUTO_FORECAST','1' if os.getenv('RENDER_EXTERNAL_URL') else '0')=='1')
    replay = synthetic_replay_app()
    admin_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with admin_lifespan(application):
            async with replay.router.lifespan_context(replay):
                application.state.forecast_jobs.start()
                try:
                    yield
                finally:
                    await run_in_threadpool(application.state.forecast_jobs.close)
                    await run_in_threadpool(preview.close)
                    await run_in_threadpool(saved_shap.close)

    app.router.lifespan_context = lifespan
    app.add_middleware(HistoricalReplayRouter, replay=replay)

    @app.get('/healthz')
    def health():
        return {'status': 'ok'}

    mount_frontend(app)
    return app
