"""Six public GET operations; no reconstruction/inference or outcome prefetch."""
from datetime import date

from fastapi import APIRouter, Depends, Query, Request

from .errors import ApiError
from .schemas import ActualResultResponse, CatalogResponse, ErrorResponse, ExplanationsResponse, InputsResponse, ModelVersionResponse, ReplayResponse
from .services import DisplayService

router = APIRouter(prefix="/api/v1", responses={
    status: {"model": ErrorResponse, "description": "Safe structured display error"}
    for status in (403, 404, 405, 409, 422, 500, 503)
})


def display_service(request: Request):
    database = request.app.state.runtime_database
    if database is None:
        yield request.app.state.display_service
    else:
        with database.request_repositories() as (replays, outcomes):
            yield DisplayService(replays, outcomes)


def _service(request: Request, allowed: set[str], catalog_id, service):
    seen = set()
    for name, value in request.query_params.multi_items():
        if name not in allowed or name in seen:
            raise ApiError("INVALID_QUERY", 422, field=name if name in allowed else "query")
        seen.add(name)
        if name in {"date_from", "date_to"}:
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                raise ApiError("INVALID_QUERY", 422, field=name) from None
    service.check_catalog(catalog_id)
    return service


@router.get("/fixtures", response_model=CatalogResponse)
def fixtures(request: Request, catalog_id: str | None = None, season: str | None = Query(None, pattern=r"^[0-9]{4}/[0-9]{2}$"),
    date_from: date | None = None, date_to: date | None = None, team_id: str | None = Query(None, pattern=r"^[A-Za-z0-9_-]+$"),
    limit: int = Query(20, ge=1, le=100), cursor: str | None = Query(None, max_length=2000), service=Depends(display_service)):
    service = _service(request, {"catalog_id", "season", "date_from", "date_to", "team_id", "limit", "cursor"}, catalog_id, service)
    return service.catalog(season=season, date_from=date_from, date_to=date_to, team_id=team_id, limit=limit, cursor=cursor)


@router.get("/fixtures/{fixture_key}/replay", response_model=ReplayResponse)
def replay(fixture_key: str, request: Request, catalog_id: str | None = None, replay_record_id: str | None = None, service=Depends(display_service)):
    return _service(request, {"catalog_id", "replay_record_id"}, catalog_id, service).replay(fixture_key, replay_record_id)


@router.get("/fixtures/{fixture_key}/inputs", response_model=InputsResponse)
def inputs(fixture_key: str, request: Request, catalog_id: str | None = None, replay_record_id: str | None = None, service=Depends(display_service)):
    return _service(request, {"catalog_id", "replay_record_id"}, catalog_id, service).inputs(fixture_key, replay_record_id)


@router.get("/fixtures/{fixture_key}/actual-result", response_model=ActualResultResponse)
def actual_result(fixture_key: str, request: Request, catalog_id: str | None = None, result_revision_id: str | None = None, service=Depends(display_service)):
    return _service(request, {"catalog_id", "result_revision_id"}, catalog_id, service).actual(fixture_key, result_revision_id)


@router.get("/replay-records/{replay_record_id}/explanations", response_model=ExplanationsResponse)
def explanations(replay_record_id: str, request: Request, catalog_id: str | None = None, component_id: str | None = None, service=Depends(display_service)):
    return _service(request, {"catalog_id", "component_id"}, catalog_id, service).explanations(replay_record_id, component_id)


@router.get("/model-versions/{model_version_id}", response_model=ModelVersionResponse)
def model_version(model_version_id: str, request: Request, catalog_id: str | None = None, service=Depends(display_service)):
    return _service(request, {"catalog_id"}, catalog_id, service).model(model_version_id)
