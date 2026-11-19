"""Schedule and read-only preparation checks with lazy model-registry access."""
from fastapi import FastAPI
from .upcoming import install_upcoming
from .prediction_preparation import PreparationService, registered_model_check, router as preparation_router
from .prediction_inference import router as inference_router


def create_app(service=None, *, evidence_reader=None, local_history_settings=None, current_results=None,
               strict_history_source=None, strict_input_cutoff_utc=None,
               controlled_model_service=None, model_artifact_root=None):
    """Opt into strict input using a local callable returning StrictHistoryEvidence."""
    app = FastAPI(title="FYP EPL fixtures and preparation checks", version="0.1.0")
    if service is None and callable(getattr(strict_history_source, 'offline_schedule', None)):
        service = strict_history_source.offline_schedule()
    install_upcoming(app, service)
    if strict_history_source is not None:
        from .strict_history import StrictHistoryReader
        if evidence_reader is not None:
            raise ValueError('MULTIPLE_PREPARATION_EVIDENCE_READERS')
        evidence_reader = StrictHistoryReader(app.state.upcoming_service.clock, strict_history_source,
                                              input_cutoff_utc=strict_input_cutoff_utc)
    elif evidence_reader is None and local_history_settings is not False:
        from .local_history import LocalHistoryReader
        upcoming = app.state.upcoming_service
        if current_results is None and hasattr(upcoming.provider, 'fetch_season_matches'):
            from pathlib import Path
            from .current_season import CurrentSeasonResults
            current_results = CurrentSeasonResults(upcoming.provider,
                Path(__file__).resolve().parents[4] / '.runtime' / 'fr3-current-season', upcoming.clock, aliases=upcoming.aliases)
        evidence_reader = LocalHistoryReader(upcoming.clock, local_history_settings,
            current_results=None if current_results is False else current_results)
    app.state.current_results = current_results
    app.state.preparation_service = PreparationService(
        app.state.upcoming_service, evidence_reader,
        strict_schedule=strict_history_source is not None,
        model_check=registered_model_check(controlled_model_service, model_artifact_root))
    app.include_router(preparation_router)
    app.include_router(inference_router)

    @app.middleware("http")
    async def no_store(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    return app
