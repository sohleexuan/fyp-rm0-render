"""Read-only saved publication ownership, complete facets and bound pagination."""
import base64
from datetime import date
import json
import re

from .errors import ApiError
from .saved_catalog_contracts import strict_json
from .saved_display_contracts import SavedCatalogResponse,SavedExplanationsResponse,_uuid
from .saved_read_projections import read_envelope


def _invalid():
    raise ApiError("INVALID_RETAINED_EVIDENCE",500)


class SavedDisplayService:
    def __init__(self,replays,outcomes):
        self.replays=replays; self.outcomes=outcomes
        self.catalog_id=replays.catalog_id; self.catalog_revision=replays.catalog_revision
        _uuid(self.catalog_id); _uuid(self.catalog_revision)
        if self.catalog_id!=self.catalog_revision or (outcomes.catalog_id,outcomes.catalog_revision)!=(self.catalog_id,self.catalog_revision): _invalid()
        if replays.context!=outcomes.context or replays.administration!=outcomes.administration: _invalid()
        self.envelope=read_envelope(replays.context,replays.administration)

    def check_catalog(self,catalog_id=None,catalog_revision=None):
        for name,value in (("catalog_id",catalog_id),("catalog_revision",catalog_revision)):
            if value is not None:
                try: _uuid(value)
                except (ValueError,TypeError,AttributeError): raise ApiError("INVALID_QUERY",422,field=name) from None
                if value!=getattr(self,name): raise ApiError("CATALOG_CHANGED",409,field=name)
        if catalog_revision is not None and catalog_id is None: raise ApiError("INVALID_QUERY",422,field="catalog_id")

    def _context(self,value):
        if (value.catalog_id,value.catalog_revision,value.evidence_mode)!=(self.catalog_id,self.catalog_revision,self.envelope["evidence_mode"]) or value.administration.model_dump(mode="json")!=self.envelope["administration"]: _invalid()
        return value

    def _get(self,method,key):
        try: return method(key)
        except (KeyError,StopIteration): raise ApiError("NOT_FOUND",404) from None

    def _fixture_record(self,fixture_key,replay_record_id=None):
        fixture=self._get(self.replays.fixture,fixture_key)
        record=self._context(self._get(self.replays.replay,fixture_key))
        if fixture.fixture_key!=fixture_key or fixture.evidence_mode!=self.envelope["evidence_mode"] or (record.fixture_key,record.replay_record_id,record.input_snapshot_id,record.model_version_id)!=(fixture_key,fixture.replay_record_id,fixture.input_snapshot_id,fixture.model_version_id) or record.time.match_date!=fixture.match_date: _invalid()
        if replay_record_id is not None and replay_record_id!=record.replay_record_id: raise ApiError("INVALID_SCOPE",403,field="replay_record_id")
        return fixture,record

    def _model(self,record):
        model=self._context(self._get(self.replays.model,record.model_version_id))
        if model.model_version_id!=record.model_version_id or any(source.bundle_id!=model.bundle_id for source in (record.wdl.source,record.ou.source,record.poisson.source)): _invalid()
        return model

    def catalog(self,*,season=None,date_from=None,date_to=None,team_id=None,limit=20,cursor=None):
        if type(limit) is not int or not 1<=limit<=100: raise ApiError("INVALID_QUERY",422,field="limit")
        if season is not None and (type(season) is not str or re.fullmatch(r"[0-9]{4}/[0-9]{2}",season) is None or int(season[5:])!=(int(season[:4])+1)%100): raise ApiError("INVALID_QUERY",422,field="season")
        if team_id is not None and (type(team_id) is not str or re.fullmatch(r"[A-Za-z0-9_-]+",team_id) is None): raise ApiError("INVALID_QUERY",422,field="team_id")
        if date_from is not None and date_to is not None and date_from>date_to: raise ApiError("INVALID_QUERY",422,field="date_to")
        filters={"season":season,"date_from":date_from.isoformat() if date_from else None,"date_to":date_to.isoformat() if date_to else None,"team_id":team_id}
        all_rows=self.replays.fixtures()
        if not 1<=len(all_rows)<=184 or (self.envelope["evidence_mode"]=="development_validation" and len(all_rows)!=184): _invalid()
        for name in ("fixture_key","replay_record_id","input_snapshot_id"):
            if len({getattr(row,name) for row in all_rows})!=len(all_rows): _invalid()
        if any(row.evidence_mode!=self.envelope["evidence_mode"] for row in all_rows): _invalid()
        teams={}
        for row in all_rows:
            for identifier,name in ((row.identity.home_team_id,row.home_team_name),(row.identity.away_team_id,row.away_team_name)):
                if identifier in teams and teams[identifier]!=name: _invalid()
                teams[identifier]=name
        facets={"seasons":sorted({row.identity.season for row in all_rows}),"teams":[{"team_id":identifier,"name":teams[identifier]} for identifier in sorted(teams)]}
        rows=tuple(row for row in all_rows if (season is None or row.identity.season==season) and (date_from is None or date.fromisoformat(row.match_date)>=date_from) and (date_to is None or date.fromisoformat(row.match_date)<=date_to) and (team_id is None or team_id in (row.identity.home_team_id,row.identity.away_team_id)))
        offset=0
        if cursor is not None:
            try:
                if type(cursor) is not str or not 1<=len(cursor)<=2048 or re.fullmatch(r"[A-Za-z0-9_-]+",cursor) is None: raise ValueError
                raw=base64.b64decode(cursor+"="*(-len(cursor)%4),altchars=b"-_",validate=True)
                if base64.urlsafe_b64encode(raw).decode().rstrip("=")!=cursor: raise ValueError
                payload=strict_json(raw)
                if type(payload) is not dict or set(payload)!={"catalog_id","catalog_revision","offset","filters","limit"}: raise ValueError
                if (payload["catalog_id"],payload["catalog_revision"],payload["filters"])!=(self.catalog_id,self.catalog_revision,filters): raise ApiError("CATALOG_CHANGED",409,field="cursor")
                offset=payload["offset"]
                if type(offset) is not int or type(payload["limit"]) is not int or payload["limit"]!=limit or offset<=0 or offset%limit or offset>=len(rows): raise ValueError
            except ApiError: raise
            except (ValueError,TypeError,KeyError): raise ApiError("INVALID_QUERY",422,field="cursor") from None
        next_cursor=None
        if offset+limit<len(rows):
            payload=dict(catalog_id=self.catalog_id,catalog_revision=self.catalog_revision,offset=offset+limit,filters=filters,limit=limit)
            next_cursor=base64.urlsafe_b64encode(json.dumps(payload,sort_keys=True,separators=(",",":")).encode()).decode().rstrip("=")
        value=dict(self.envelope,schema_version="saved-replay-catalog-v1",manifest_sha256=self.replays.manifest_sha256,items=[row.model_dump(mode="json") for row in rows[offset:offset+limit]],next_cursor=next_cursor,total=len(rows),facets=facets)
        return SavedCatalogResponse.model_validate_json(json.dumps(value,allow_nan=False))

    def replay(self,fixture_key,replay_record_id=None):
        _,record=self._fixture_record(fixture_key,replay_record_id); self._model(record)
        return record

    def inputs(self,fixture_key,replay_record_id=None):
        fixture,record=self._fixture_record(fixture_key,replay_record_id); self._model(record)
        inputs=self._context(self._get(self.replays.inputs,fixture_key))
        if (inputs.fixture_key,inputs.replay_record_id,inputs.input_snapshot_id)!=(fixture.fixture_key,record.replay_record_id,record.input_snapshot_id): _invalid()
        if inputs.quality is not None and any(value is not None and value>=fixture.match_date for value in (inputs.quality.home_max_history_date,inputs.quality.away_max_history_date)): _invalid()
        return inputs

    def actual(self,fixture_key,result_revision_id=None):
        fixture=self._get(self.replays.fixture,fixture_key)
        if fixture.fixture_key!=fixture_key or fixture.evidence_mode!=self.envelope["evidence_mode"]: _invalid()
        result=self._context(self._get(self.outcomes.actual_result,fixture_key))
        if result.fixture_key!=fixture_key or result.result.match_date!=fixture.match_date or result.result.source_reference!="saved-development-selection-label:"+fixture.legacy_fixture_id: _invalid()
        if result_revision_id is not None and result.result.revision_id!=result_revision_id: raise ApiError("INVALID_SCOPE",403,field="result_revision_id")
        return result

    def model(self,model_version_id):
        model=self._context(self._get(self.replays.model,model_version_id))
        if model.model_version_id!=model_version_id: _invalid()
        return model

    def explanations(self,replay_record_id,component_id=None):
        fixture_key=self._get(self.replays.fixture_for_record,replay_record_id)
        _,record=self._fixture_record(fixture_key,replay_record_id); model=self._model(record)
        if component_id is not None and component_id not in {component.component_id for component in model.components}: raise ApiError("INVALID_SCOPE",403,field="component_id")
        methods=[dict(method=method,availability="not_implemented",reason_code=reason,implementation_status="not_implemented",operand_retention="not_retained",artifact=None) for method,reason in (("linear_score_contributions","EXACT_OPERANDS_NOT_RETAINED"),("shap","SHAP_NOT_IMPLEMENTED"))]
        return SavedExplanationsResponse.model_validate_json(json.dumps(dict(self.envelope,schema_version="saved-replay-explanations-v1",replay_record_id=replay_record_id,component_id=component_id,methods=methods)))
