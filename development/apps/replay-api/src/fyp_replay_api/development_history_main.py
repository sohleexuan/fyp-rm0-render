"""Read-only restart entry: no fixtures, feature reader, provider or model."""
import os
from contextlib import asynccontextmanager
from .admin_main import create_app as admin_app
from .development_history import HistoryService,history_read_mode,router
from .development_history_db import configured_store
from .forecast_evaluation import router as evaluation_router
from .admin_calibration import CalibrationService,router as calibration_router
from .wdl_shap_display import ShapDisplayService,router as shap_router
from .ou_shap_display import OuShapDisplayService,router as ou_shap_router
from .poisson_shap_display import PoissonShapDisplayService,router as poisson_shap_router
from .saved_shap import SavedShapService,router as saved_shap_router
from .public_predictions import (PublicPredictionService, PublicForecastService,
    router as public_predictions_router, forecast_router as public_forecast_router)


def create_app(settings=None,*,enabled=None,store=None,history_read_enabled=None,result_linking_enabled=None,result_reader=None,calibration_service=None,shap_service=None,ou_shap_service=None,poisson_shap_service=None,saved_shap_service=None,public_predictions_service=None,public_forecast_service=None):
    if enabled is None:enabled=os.environ.get('FYP_DEVELOPMENT_PREVIEW_ENABLED','0')=='1'
    if type(enabled)is not bool:raise ValueError('INVALID_DEVELOPMENT_MODE')
    history_read_enabled=history_read_mode(enabled,history_read_enabled)
    app=admin_app(settings)
    if (enabled or history_read_enabled) and not app.state.auth.settings.loopback_http:raise ValueError('LOCAL_DEVELOPMENT_ONLY')
    app.state.calibration=calibration_service if calibration_service is not None else CalibrationService(enabled=enabled)
    if not enabled:app.state.calibration.enabled=False
    app.state.development_history=HistoryService(enabled,
        store if store is not None else configured_store() if enabled or history_read_enabled else None,
        read_enabled=history_read_enabled)
    app.state.wdl_shap_display=shap_service if shap_service is not None else ShapDisplayService()
    app.state.ou_shap_display=ou_shap_service if ou_shap_service is not None else OuShapDisplayService()
    app.state.poisson_shap_display=poisson_shap_service if poisson_shap_service is not None else PoissonShapDisplayService()
    app.state.saved_shap=saved_shap_service if saved_shap_service is not None else SavedShapService()
    app.state.public_predictions=public_predictions_service if public_predictions_service is not None else PublicPredictionService()
    app.state.public_forecasts=public_forecast_service if public_forecast_service is not None else PublicForecastService()
    parent_lifespan=app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(_app):
        async with parent_lifespan(_app):
            try:yield
            finally:app.state.saved_shap.close()
    app.router.lifespan_context=lifespan
    if result_linking_enabled is None:result_linking_enabled=os.environ.get('FYP_RESULT_LINKING_ENABLED','0')=='1'
    if type(result_linking_enabled)is not bool:raise ValueError('INVALID_RESULT_LINKING_MODE')
    if enabled and result_linking_enabled and app.state.development_history.store is not None:
        from .result_linking import CachedFinalResults,ResultLinkService
        app.state.result_linking=ResultLinkService(app.state.development_history.store,result_reader or CachedFinalResults())
    app.include_router(router)
    app.include_router(evaluation_router)
    app.include_router(calibration_router)
    app.include_router(shap_router)
    app.include_router(ou_shap_router)
    app.include_router(poisson_shap_router)
    app.include_router(saved_shap_router)
    app.include_router(public_predictions_router)
    app.include_router(public_forecast_router)
    return app
