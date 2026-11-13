"""SELECT-only saved adapters; original hashes are stored byte identities."""
from datetime import datetime,timezone
import json

from sqlalchemy import text

from .errors import ApiError
from .saved_display_contracts import Envelope,_digest,_instant,_uuid
from .saved_read_projections import project_actual,project_fixture,project_inputs,project_model,project_replay,read_envelope


def _imported_at(value):
    try:
        if type(value) is str:
            _instant(value)
            value=datetime.fromisoformat(value.replace("Z","+00:00"))
        if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None: raise ValueError
        return value.astimezone(timezone.utc).isoformat()
    except (ValueError,TypeError,OverflowError):
        raise ApiError("INVALID_RETAINED_EVIDENCE",500) from None


class _Context:
    def __init__(self,session,context,administration,manifest_sha256):
        self.session=session; self.context=context; self.administration=administration
        self.catalog_id=context["catalog_id"]; self.catalog_revision=context["catalog_revision"]
        self.manifest_sha256=manifest_sha256

    def _rows(self,view,where="",parameters=None):
        # view names are internal fixed constants; every user value is bound.
        query=text(f"SELECT * FROM replay.{view} WHERE catalog_id=:catalog_id"+where)
        return self.session.execute(query,dict(parameters or {},catalog_id=self.catalog_id)).mappings()

    def _one(self,view,where,parameters):
        row=self._rows(view,where,parameters).one_or_none()
        if row is None: raise ApiError("NOT_FOUND",404)
        return row

    def _projection(self,row):
        value=row["projection"]
        if type(value) is not dict or any(value.get(name)!=item or type(value.get(name)) is not type(item) for name,item in self.context.items()):
            raise ApiError("INVALID_RETAINED_EVIDENCE",500)
        if str(row.get("catalog_id"))!=self.catalog_id or str(row.get("catalog_revision"))!=self.catalog_revision or _imported_at(row.get("imported_at_utc"))!=self.administration["imported_at_utc"]:
            raise ApiError("INVALID_RETAINED_EVIDENCE",500)
        return value

    def _project(self,row,mapper):
        return mapper(self._projection(row),self.administration,original_projection_sha256=row["projection_sha256"])


class SavedPostgresReplayRepository(_Context):
    def _fixture(self,row):
        associations={name:str(row[name]) for name in ("replay_record_id","input_snapshot_id","model_version_id")}
        projection=self._projection(row)
        if projection["fixture_key"]!=str(row["fixture_key"]): raise ApiError("INVALID_RETAINED_EVIDENCE",500)
        return project_fixture(projection,associations,self.administration,original_projection_sha256=row["projection_sha256"])

    def fixtures(self):
        rows=list(self._rows("api_saved_fixtures"," ORDER BY ordinal,fixture_key"))
        if any(type(row["ordinal"]) is not int for row in rows) or [row["ordinal"] for row in rows]!=list(range(1,len(rows)+1)): raise ApiError("INVALID_RETAINED_EVIDENCE",500)
        return tuple(self._fixture(row) for row in rows)

    def fixture(self,fixture_key):
        return self._fixture(self._one("api_saved_fixtures"," AND fixture_key=:fixture_key",{"fixture_key":fixture_key}))

    def replay(self,fixture_key):
        row=self._one("api_saved_replays"," AND fixture_key=:fixture_key",{"fixture_key":fixture_key})
        value=self._project(row,project_replay)
        if (value.fixture_key,value.replay_record_id,value.input_snapshot_id,value.model_version_id)!=tuple(str(row[name]) for name in ("fixture_key","replay_record_id","input_snapshot_id","model_version_id")):
            raise ApiError("INVALID_RETAINED_EVIDENCE",500)
        return value

    def inputs(self,fixture_key):
        row=self._one("api_saved_inputs"," AND fixture_key=:fixture_key",{"fixture_key":fixture_key})
        value=self._project(row,project_inputs)
        if (value.fixture_key,value.replay_record_id,value.input_snapshot_id)!=tuple(str(row[name]) for name in ("fixture_key","replay_record_id","input_snapshot_id")):
            raise ApiError("INVALID_RETAINED_EVIDENCE",500)
        return value

    def model(self,model_version_id):
        row=self._one("api_saved_models"," AND model_version_id=:model_version_id",{"model_version_id":model_version_id})
        value=self._project(row,project_model)
        if value.model_version_id!=str(row["model_version_id"]): raise ApiError("INVALID_RETAINED_EVIDENCE",500)
        return value

    def fixture_for_record(self,replay_record_id):
        row=self._one("api_saved_replays"," AND replay_record_id=:replay_record_id",{"replay_record_id":replay_record_id})
        self._projection(row)
        return str(row["fixture_key"])


class SavedPostgresOutcomeRepository(_Context):
    def actual_result(self,fixture_key):
        row=self._one("api_saved_actual_results"," AND fixture_key=:fixture_key",{"fixture_key":fixture_key})
        value=self._project(row,project_actual)
        if value.fixture_key!=str(row["fixture_key"]): raise ApiError("INVALID_RETAINED_EVIDENCE",500)
        return value


def repositories_for_session(session,*,allow_synthetic_test_catalog=False):
    row=session.execute(text("SELECT catalog_id,catalog_revision,evidence_mode,manifest_sha256,imported_at_utc,synthetic_authored FROM replay.api_saved_catalog")).mappings().one_or_none()
    if row is None: raise ApiError("CATALOG_UNAVAILABLE",503,retryable=False)
    catalog_id=str(row["catalog_id"]); revision=str(row["catalog_revision"])
    _uuid(catalog_id); _uuid(revision); _digest(row["manifest_sha256"])
    synthetic=row["evidence_mode"]=="synthetic_validation"
    if row["synthetic_authored"] is not synthetic or synthetic and not allow_synthetic_test_catalog:
        raise ApiError("INVALID_RETAINED_EVIDENCE",500)
    administration={"imported_at_utc":_imported_at(row["imported_at_utc"])}
    context=dict(catalog_id=catalog_id,catalog_revision=revision,evidence_mode=row["evidence_mode"],final_test_authorized=False)
    Envelope.model_validate_json(json.dumps(read_envelope(context,administration)))
    args=(session,context,administration,row["manifest_sha256"])
    return SavedPostgresReplayRepository(*args),SavedPostgresOutcomeRepository(*args)
