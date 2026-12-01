"""Explicit local development factory; real preview mode is OFF by default."""
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path

from .admin_main import create_app as admin_app
from .current_season import CurrentSeasonResults
from .development_preview import ObservedSchedule, PreviewService, router
from .local_history import LocalHistoryReader, LocalHistorySettings
from .prediction_preparation import PreparationService, registered_model_check, router as preparation_router
from .prediction_inference import router as closed_inference_router
from .upcoming import FootballDataClient, check_match_conditions, project, router as schedule_router, UpcomingFixture, utc_now
from .development_history import HistoryService,history_read_mode,router as history_router
from .development_history_db import configured_store
from .forecast_evaluation import router as evaluation_router
from .admin_calibration import CalibrationService,router as calibration_router
from .saved_shap import SavedShapService,router as saved_shap_router
from .public_predictions import (PublicPredictionService, PublicForecastService,
    router as public_predictions_router, forecast_router as public_forecast_router)


def create_app(settings=None, *, enabled=None, results=None, anchor=None,
               runner=None, clock=utc_now, local_history_settings=None, history_store=None,history_read_enabled=None,calibration_service=None,controlled_model_service=None,model_application=None,preview_max_runs=2,saved_shap_service=None,public_predictions_service=None,public_forecast_service=None,
               source_archive=None, strict_history_source=None, strict_input_cutoff_utc=None):
    if type(preview_max_runs) is not int or preview_max_runs not in (2,3):
        raise ValueError('INVALID_DEVELOPMENT_RUN_BUDGET')
    root=Path(__file__).resolve().parents[4]
    if enabled is None:
        flag=os.environ.get('FYP_DEVELOPMENT_PREVIEW_ENABLED','0')
        if flag not in ('0','1'): raise ValueError('INVALID_DEVELOPMENT_MODE')
        enabled=flag=='1'
    if type(enabled) is not bool: raise ValueError('INVALID_DEVELOPMENT_MODE')
    history_read_enabled=history_read_mode(enabled,history_read_enabled)
    if enabled and strict_history_source is not None and controlled_model_service is None and model_application is None:
        from .retained_model_control import build_retained_control
        controlled_model_service = build_retained_control(root)
    app=admin_app(settings,controlled_model_service=controlled_model_service,model_application=model_application)
    if (enabled or history_read_enabled) and not app.state.auth.settings.loopback_http: raise ValueError('LOCAL_DEVELOPMENT_ONLY')
    app.state.calibration=calibration_service if calibration_service is not None else CalibrationService(enabled=enabled)
    if not enabled:app.state.calibration.enabled=False
    offline_schedule = getattr(strict_history_source, 'offline_schedule', None)
    if callable(offline_schedule) and results is None:
        schedule = offline_schedule(clock=clock)
        reader = None
    else:
        if enabled and strict_history_source is not None and results is None:
            raise ValueError('STRICT_ARCHIVE_SCHEDULE_REQUIRED')
        if results is None:
            # One shared client, at most TWO GETs for this deliberately bounded run.
            results=CurrentSeasonResults(FootballDataClient(os.environ.get('FOOTBALL_DATA_API_KEY'),max_requests=2),
                root/'.runtime/fr3-current-season',clock)
        if anchor is None:
            raw=json.loads((results.directory/'season-2502.json').read_text(encoding='utf-8'))
            items,_=project(raw['payload'],results.aliases)
            # The cache anchors the supported season, never a permitted match ID.
            selected=next(f for f in items if f.season_id==2502)
            anchor=UpcomingFixture(**selected.model_dump(),condition_checks=check_match_conditions(selected,clock()))
        schedule=ObservedSchedule(results,anchor,clock)
        local_history_settings=local_history_settings or LocalHistorySettings(root/'apps/replay-api/config/provider-history-base.csv',
            root.parent/'fyp/data/processed/increment1-v1/configuration.json')
        reader=LocalHistoryReader(clock,local_history_settings,current_results=results,source_archive=source_archive)
    if enabled and runner is None:
        from .preview_process import PreviewProcess
        runner=PreviewProcess(root,candidate_policy=app.state.model_control.runtime_policy)
    if (getattr(app.state,'model_application',None) is not None and runner is not None
        and getattr(runner,'candidate_policy',None) is not app.state.model_control.runtime_policy):
        raise ValueError('MODEL_APPLICATION_SCOPE_MISMATCH')
    app.state.upcoming_service=schedule
    preparation_reader = reader
    if strict_history_source is not None:
        from .strict_history import StrictHistoryReader
        preparation_reader = StrictHistoryReader(clock, strict_history_source,
                                                input_cutoff_utc=strict_input_cutoff_utc)
    preparation=PreparationService(
        schedule, preparation_reader, prepared_input_enabled=enabled and strict_history_source is None,
        strict_schedule=strict_history_source is not None,
        model_check=registered_model_check(app.state.model_control, app.state.model_versions.root))
    app.state.preparation_service=preparation
    service=PreviewService(schedule,reader,enabled=enabled,runner=runner,model_control=app.state.model_control,
                           max_runs=preview_max_runs, strict_preflight=preparation.admit_local_strict
                           if strict_history_source is not None else None)
    app.state.development_preview=service
    app.state.development_history=HistoryService(enabled,
        history_store if history_store is not None else configured_store() if enabled or history_read_enabled else None,
        service,read_enabled=history_read_enabled)
    service.history_service=app.state.development_history
    app.state.saved_shap=saved_shap_service if saved_shap_service is not None else SavedShapService()
    app.state.public_predictions=public_predictions_service if public_predictions_service is not None else PublicPredictionService()
    app.state.public_forecasts=public_forecast_service if public_forecast_service is not None else PublicForecastService()
    from .league import router as league_router
    from .forecast_jobs import ForecastJobs, router as jobs_router
    app.include_router(league_router)
    app.include_router(jobs_router)
    app.state.forecast_jobs=ForecastJobs(service,preparation,app.state.development_history,app.state.public_predictions,enabled=False)
    parent_lifespan=app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(_app):
        async with parent_lifespan(_app):
            try:yield
            finally:
                service.close()
                app.state.saved_shap.close()
    app.router.lifespan_context=lifespan
    for routes in (schedule_router,preparation_router,closed_inference_router,router,history_router,evaluation_router,calibration_router,saved_shap_router,public_predictions_router,public_forecast_router): app.include_router(routes)
    return app
