"""Six GET-only saved display operations; query context precedes outcome reveal."""
from datetime import date
import re

from fastapi import APIRouter,Depends,Query,Request
from sqlalchemy.exc import DBAPIError,TimeoutError

from .errors import ApiError
from .saved_display_contracts import (SavedActualResultResponse,SavedCatalogResponse,SavedExplanationsResponse,SavedInputsResponse,SavedModelVersionResponse,SavedReplayResponse,_uuid)
from .saved_services import SavedDisplayService

router=APIRouter(prefix="/api/v1")
CONTEXT={"catalog_id","catalog_revision"}


def _query(request,allowed,*,uuid_paths=()):
    pairs=list(request.query_params.multi_items())
    if any(key not in allowed for key,_ in pairs) or len({key for key,_ in pairs})!=len(pairs): raise ApiError("INVALID_QUERY",422)
    values=dict(pairs)
    for name in CONTEXT|{"replay_record_id","result_revision_id"}:
        if name in values:
            try: _uuid(values[name])
            except (ValueError,TypeError,AttributeError): raise ApiError("INVALID_QUERY",422,field=name) from None
    for name in uuid_paths:
        try: _uuid(request.path_params[name])
        except (ValueError,TypeError,AttributeError): raise ApiError("INVALID_QUERY",422,field=name) from None
    return values


def display_service(request:Request):
    try:
        with request.app.state.request_provider.request_repositories() as (replays,outcomes):
            service=SavedDisplayService(replays,outcomes)
            # A deployment is pinned to the operator's explicitly selected catalog.
            service.check_catalog(request.app.state.saved_settings.catalog_id)
            if service.envelope["synthetic_authored"] and not request.app.state.saved_settings.allow_synthetic_test_catalog: raise ApiError("INVALID_RETAINED_EVIDENCE",500)
            yield service
    except ApiError: raise
    except (DBAPIError,TimeoutError,OSError): raise ApiError("DATABASE_UNAVAILABLE",503,retryable=True) from None


def _context(service,values):
    service.check_catalog(values.get("catalog_id"),values.get("catalog_revision"))
    return service


@router.get("/fixtures",response_model=SavedCatalogResponse)
def fixtures(request:Request,catalog_id:str|None=Query(None),catalog_revision:str|None=Query(None),season:str|None=Query(None),date_from:str|None=Query(None),date_to:str|None=Query(None),team_id:str|None=Query(None),limit:int=Query(20,ge=1,le=100),cursor:str|None=Query(None),service=Depends(display_service)):
    values=_query(request,CONTEXT|{"season","date_from","date_to","team_id","limit","cursor"})
    _context(service,values)
    limit=values.get("limit","20")
    if re.fullmatch(r"[1-9][0-9]{0,2}",limit) is None or int(limit)>100: raise ApiError("INVALID_QUERY",422,field="limit")
    dates={}
    for name in ("date_from","date_to"):
        if name in values:
            try:
                parsed=date.fromisoformat(values[name])
                if parsed.isoformat()!=values[name]: raise ValueError
                dates[name]=parsed
            except ValueError: raise ApiError("INVALID_QUERY",422,field=name) from None
    return service.catalog(season=values.get("season"),team_id=values.get("team_id"),limit=int(limit),cursor=values.get("cursor"),**dates)


@router.get("/fixtures/{fixture_key}/replay",response_model=SavedReplayResponse)
def replay(fixture_key:str,request:Request,catalog_id:str|None=Query(None),catalog_revision:str|None=Query(None),replay_record_id:str|None=Query(None),service=Depends(display_service)):
    values=_query(request,CONTEXT|{"replay_record_id"},uuid_paths=("fixture_key",))
    return _context(service,values).replay(fixture_key,values.get("replay_record_id"))


@router.get("/fixtures/{fixture_key}/inputs",response_model=SavedInputsResponse)
def inputs(fixture_key:str,request:Request,catalog_id:str|None=Query(None),catalog_revision:str|None=Query(None),replay_record_id:str|None=Query(None),service=Depends(display_service)):
    values=_query(request,CONTEXT|{"replay_record_id"},uuid_paths=("fixture_key",))
    return _context(service,values).inputs(fixture_key,values.get("replay_record_id"))


@router.get("/fixtures/{fixture_key}/actual-result",response_model=SavedActualResultResponse)
def actual_result(fixture_key:str,request:Request,catalog_id:str|None=Query(None),catalog_revision:str|None=Query(None),result_revision_id:str|None=Query(None),service=Depends(display_service)):
    values=_query(request,CONTEXT|{"result_revision_id"},uuid_paths=("fixture_key",))
    return _context(service,values).actual(fixture_key,values.get("result_revision_id"))


@router.get("/model-versions/{model_version_id}",response_model=SavedModelVersionResponse)
def model(model_version_id:str,request:Request,catalog_id:str|None=Query(None),catalog_revision:str|None=Query(None),service=Depends(display_service)):
    values=_query(request,CONTEXT,uuid_paths=("model_version_id",))
    return _context(service,values).model(model_version_id)


@router.get("/replay-records/{replay_record_id}/explanations",response_model=SavedExplanationsResponse)
def explanations(replay_record_id:str,request:Request,catalog_id:str|None=Query(None),catalog_revision:str|None=Query(None),component_id:str|None=Query(None),service=Depends(display_service)):
    values=_query(request,CONTEXT|{"component_id"},uuid_paths=("replay_record_id",))
    return _context(service,values).explanations(replay_record_id,values.get("component_id"))
