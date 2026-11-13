"""Reusable loopback display composition; no worker, refresh or business write.

Only existing saved values are admitted. Old acceptance executable recipes and
control files are never imported. Missing retained evidence remains unavailable.
"""
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import re

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import JSONResponse

from .admin_auth import AdminSettings, require_admin
from .admin_main import create_app as admin_app
from .admin_calibration import CalibrationService, router as calibration_router
from .controlled_models import ControlledModelService, digest
from .current_season import CurrentSeasonResults
from .development_history import HistoryService, router as history_router
from .development_history_db import HistoryError, HistoryDatabase, PreviewStore
from .development_preview import ObservedSchedule
from .forecast_evaluation import router as evaluation_router
from .local_readonly_config import ReadonlyConfig, load_config, validate_config
from .prediction_inference import router as closed_inference_router
from .prediction_preparation import PreparationService, router as preparation_router
from .public_predictions import (PublicPredictionService, PublicForecastService,
    router as public_router, forecast_router, record_binding)
from .saved_shap import SavedShapService, BackgroundReference, router as saved_shap_router
from .wdl_shap_display import ShapDisplayService, router as wdl_shap_router
from .ou_shap_display import OuShapDisplayService, router as ou_shap_router
from .poisson_shap_display import PoissonShapDisplayService, router as goals_shap_router
from .upcoming import (router as schedule_router, project, UpcomingFixture, UpcomingResponse,
                       check_match_conditions, utc_now)


class ReadOnlyStore:
    def __init__(self, reader, admitted):
        self._reader, self.database, self._admitted = reader, reader.database, admitted

    def detail(self, record_id):
        record = self._reader.detail(record_id)
        expected = self._admitted.get(record_id)
        if expected is not None:
            doc = record['document']
            valid = (record['content_sha256'] == expected['content_sha256'] == digest(doc)
                     and doc.get('version_association', {}).get('pin_sha256') == expected['pin_sha256'])
            if not valid or any(record_binding(record, task, '0'*64)['artifact_sha256'] != expected['artifact_sha256'][task]
                                for task in ('wdl', 'ou', 'goals')):
                raise HistoryError('SAVED_RECORD_BINDING_MISMATCH')
        return record

    def listing(self, *args, **kwargs):
        return self._reader.listing(*args, **kwargs)

    def save(self, *args, **kwargs):
        raise HistoryError('LOCAL_READONLY_OPERATION_DISABLED', 403)

    execution = save


class NoSourceClient:
    request_count = 0
    halted = False

    def fetch_season_matches(self, *args, **kwargs):
        raise RuntimeError('LOCAL_READONLY_SOURCE_DISABLED')

    fetch_matches = fetch_season_matches


class UnavailableSchedule:
    clock = staticmethod(utc_now)

    def fixtures(self, query=''):
        now = self.clock()
        return UpcomingResponse(state='unavailable', issue='CACHE_EMPTY', retrieved_at_utc=None,
            checked_at_utc=now, next_refresh_at_utc=now, window_start_date=now.date(),
            window_end_date_exclusive=now.date()+timedelta(days=14), cached=True, warnings=[], items=[])

    cached_fixtures = fixtures


def build_schedule(config):
    results = CurrentSeasonResults(NoSourceClient(), config.path(config.value['schedule_cache']), utc_now,
                                   refresh_on_read=False)
    try:
        raw = json.loads((results.directory/'season-2502.json').read_bytes())
        items, _ = project(raw['payload'], results.aliases)
        anchor = next(item for item in items if item.season_id == 2502)
        anchor = UpcomingFixture(**anchor.model_dump(), condition_checks=check_match_conditions(anchor, utc_now()))
        return ObservedSchedule(results, anchor, utc_now)
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return UnavailableSchedule()


def build_saved_shap(config):
    saved = config.value['saved_shap']
    backgrounds = {}
    try:
        raw = config.path(saved['background_inventory']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != saved['inventory_sha256']:
            raise ValueError('BACKGROUND_INVENTORY_CHANGED')
        entries = json.loads(raw)['composition_entries']
        selected = set()
        for entry in entries:
            if entry['key'] not in saved['keys']:
                continue
            values = dict(entry['BackgroundReference'])
            for field in ('path', 'operands_path', 'roster_path'):
                path = Path(values[field])
                if not path.is_absolute():
                    path = config.root / path
                if not path.resolve().is_relative_to(config.path(saved['background_inventory']).parent.parent.resolve()):
                    raise ValueError('BACKGROUND_PATH_CHANGED')
                values[field] = path
            backgrounds[(entry['task'], entry['version_content_sha256'])] = BackgroundReference(**values)
            selected.add(entry['key'])
        if selected != set(saved['keys']) or len(backgrounds) != 3:
            raise ValueError('BACKGROUND_SCOPE_CHANGED')
    except (OSError, ValueError, KeyError, TypeError):
        backgrounds = {}  # Existing status() returns bounded unavailable, never recomputes.
    def no_runner(_):
        raise RuntimeError('LOCAL_READONLY_WORKER_DISABLED')
    return SavedShapService(config.root, directory=config.path(saved['directory']), backgrounds=backgrounds,
                            enabled=True, authorized=False, runner_factory=no_runner)


class ReadonlyBoundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        method, path = scope['method'], scope['path']
        allowed_auth = method == 'POST' and path in ('/api/v1/auth/login', '/api/v1/auth/logout')
        closed_inference = method == 'POST' and re.fullmatch(r'/api/v1/upcoming-fixtures/[0-9]+/inference', path)
        if method not in ('GET', 'HEAD', 'OPTIONS') and not allowed_auth and not closed_inference:
            try:
                require_admin(Request(scope, receive))  # Preserve original identity/CSRF rejection.
            except HTTPException as error:
                return await JSONResponse({'error': error.detail}, status_code=error.status_code)(scope, receive, send)
            return await JSONResponse({'error': 'LOCAL_READONLY_OPERATION_DISABLED'}, status_code=403)(scope, receive, send)
        return await self.app(scope, receive, send)


def create_app(settings=None, *, config=None, store=None, schedule=None,
               saved_shap_service=None, public_calibration=None):
    config = load_config() if config is None else config
    if type(config) is not ReadonlyConfig:
        raise ValueError('LOCAL_READONLY_CONFIGURATION_INVALID')
    config = validate_config(config.value, config.root)
    settings = AdminSettings.from_environment() if settings is None else settings
    if not settings.loopback_http or settings.frontend_origin != 'http://127.0.0.1:5173':
        raise ValueError('LOCAL_READONLY_LOOPBACK_REQUIRED')
    # Explicit disabled dependency: read display never resolves/loads active model
    # application authority and never changes its on-disk flags or activation log.
    control = ControlledModelService(lambda: [], enabled=False, activation_authorized=False, execution_authorized=False)
    app = admin_app(settings, controlled_model_service=control)
    for name in ('wdl_training', 'ou_training', 'poisson_training'):
        getattr(app.state, name).enabled = False
        getattr(app.state, name).execution_authorized = False
    app.state.candidate_handoff.enabled = False
    app.state.candidate_handoff.authorized = False
    reader = PreviewStore(HistoryDatabase.load(config.path(config.value['history_config']))) if store is None else store
    if reader is None:
        raise ValueError('LOCAL_READONLY_HISTORY_CONFIGURATION_REQUIRED')
    history = HistoryService(False, ReadOnlyStore(reader, config.public_predictions), read_enabled=True)
    saved = build_saved_shap(config) if saved_shap_service is None else saved_shap_service
    if saved.authorized or saved.runner is not None:
        raise ValueError('LOCAL_READONLY_SHAP_EXECUTION_FORBIDDEN')
    calibration = CalibrationService(root=config.root.parent/'fyp', enabled=True) if public_calibration is None else public_calibration
    app.state.development_history = history
    app.state.saved_shap = saved
    app.state.wdl_shap_display = ShapDisplayService()
    app.state.ou_shap_display = OuShapDisplayService()
    app.state.poisson_shap_display = PoissonShapDisplayService()
    app.state.calibration = calibration
    app.state.public_predictions = PublicPredictionService(allowed_records={key: item['content_sha256']
        for key, item in config.public_predictions.items()}, calibration_service=calibration)
    app.state.public_forecasts = PublicForecastService(allowed_records=config.public_forecasts)
    app.state.upcoming_service = build_schedule(config) if schedule is None else schedule
    app.state.preparation_service = PreparationService(app.state.upcoming_service, prepared_input_enabled=False)
    app.state.local_readonly_closed = False
    parent = app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(current):
        try:
            async with parent(current):
                yield
        finally:
            saved.close()
            app.state.local_readonly_closed = True
    app.router.lifespan_context = lifespan
    metadata = APIRouter()
    @metadata.get('/api/v1/local-readonly')
    def status():
        return {'schema_version': 'local-readonly-status-v1', 'mode': 'local_readonly',
            'execution': deepcopy(config.value['execution']), 'public_prediction_count': 1,
            'public_forecast_count': 2, 'historical_replay': deepcopy(config.value['historical_replay'])}
    for routes in (metadata, schedule_router, preparation_router, closed_inference_router,
                   history_router, evaluation_router, calibration_router, public_router, forecast_router,
                   saved_shap_router, wdl_shap_router, ou_shap_router, goals_shap_router):
        app.include_router(routes)
    app.add_middleware(ReadonlyBoundary)
    return app
