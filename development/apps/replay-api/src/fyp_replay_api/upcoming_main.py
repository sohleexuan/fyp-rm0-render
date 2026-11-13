"""Schedule/preparation factory: no replay, PostgreSQL, models or startup work."""
from fastapi import FastAPI
from .upcoming import install_upcoming
from .prediction_preparation import PreparationService, router as preparation_router
from .prediction_inference import router as inference_router


def create_app(service=None, *, evidence_reader=None, local_history_settings=None, current_results=None):
    app = FastAPI(title="FYP EPL fixtures and preparation checks", version="0.1.0")
    install_upcoming(app, service)
    if evidence_reader is None and local_history_settings is not False:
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
    app.state.preparation_service = PreparationService(app.state.upcoming_service, evidence_reader)
    app.include_router(preparation_router)
    app.include_router(inference_router)

    @app.middleware("http")
    async def no_store(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    return app
