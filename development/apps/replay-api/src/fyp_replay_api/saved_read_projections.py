"""Pure positive saved read projections; original archive objects stay immutable."""
from copy import deepcopy
import json

from .saved_catalog_contracts import HISTORICAL_REPLAY_LABEL
from .saved_display_contracts import (SYNTHETIC_NOTICE, Envelope, SavedActualResultResponse, SavedFixtureSummary,
    SavedInputsResponse, SavedModelVersionResponse, SavedReplayResponse, _digest)

ENVELOPE=("catalog_id","catalog_revision","evidence_mode","final_test_authorized")


def _decode(schema,value):
    return schema.model_validate_json(json.dumps(value,allow_nan=False,ensure_ascii=False))


def read_envelope(context,administration):
    value={name:context[name] for name in ENVELOPE}
    synthetic=value["evidence_mode"]=="synthetic_validation"
    return dict(value,synthetic_authored=synthetic,evidence_label=SYNTHETIC_NOTICE if synthetic else HISTORICAL_REPLAY_LABEL,
                administration=deepcopy(administration))


def _resource(projection,administration,schema_version,keys,digest):
    if projection.get("schema_version")!=schema_version.removeprefix("saved-"):
        raise ValueError("Unsupported original projection schema")
    value=read_envelope(projection,administration)
    value.update(schema_version=schema_version,original_projection_sha256=digest)
    value.update({key:deepcopy(projection[key]) for key in keys})
    return value


def _market(value,wdl=False):
    if not wdl and any(key in value and (type(value[key]) not in (float,int) or value[key]!=expected) for key,expected in (("line",2.5),("classification_threshold",.5))):
        raise ValueError("Unsupported original market declaration")
    safe={key:deepcopy(value[key]) for key in ("labels","probabilities","source")}
    safe["predicted_label"]=safe["labels"][max(range(3),key=lambda index:safe["probabilities"][index])] if wdl else "Over" if safe["probabilities"][1]>=.5 else "Under"
    if not wdl: safe.update(line=2.5,classification_threshold=.5)
    return safe


def project_fixture(projection,associations,administration,*,original_projection_sha256):
    _decode(Envelope,read_envelope(projection,administration))
    _digest(original_projection_sha256)
    keys=("fixture_key","identity","legacy_fixture_id","home_team_name","away_team_name","match_date","kickoff_at_utc","time_precision","evidence_mode","saved_prediction_available","retained_inputs_available","actual_result_available")
    value={key:deepcopy(projection[key]) for key in keys}
    value.update({key:associations[key] for key in ("replay_record_id","input_snapshot_id","model_version_id")})
    return _decode(SavedFixtureSummary,value)


def project_replay(projection,administration,*,original_projection_sha256):
    keys=("fixture_key","replay_record_id","model_version_id","input_snapshot_id","mode","comparison","availability","reason_code","content_sha256","time","warnings")
    value=_resource(projection,administration,"saved-replay-record-v1",keys,original_projection_sha256)
    value["wdl"]=_market(projection["wdl"],True)
    value["ou"]=_market(projection["ou"])
    poisson=projection["poisson"]
    value["poisson"]={key:deepcopy(poisson[key]) for key in ("source","expected_home_goals","expected_away_goals","K","tail_mass","top_scorelines")}
    value["poisson"].update(wdl=_market(poisson["wdl"],True),ou=_market(poisson["ou"]))
    return _decode(SavedReplayResponse,value)


def project_inputs(projection,administration,*,original_projection_sha256):
    keys=("fixture_key","replay_record_id","input_snapshot_id","availability","reason_code","features","quality","quality_origin","warnings")
    return _decode(SavedInputsResponse,_resource(projection,administration,"saved-replay-inputs-v1",keys,original_projection_sha256))


def project_model(projection,administration,*,original_projection_sha256):
    keys=("model_version_id","bundle_id","artifact_verification","artifact_hashes","selection_manifest_sha256","components","limitations")
    return _decode(SavedModelVersionResponse,_resource(projection,administration,"saved-replay-model-version-v1",keys,original_projection_sha256))


def project_actual(projection,administration,*,original_projection_sha256):
    keys=("fixture_key","availability","reason_code","result")
    return _decode(SavedActualResultResponse,_resource(projection,administration,"saved-replay-actual-result-v1",keys,original_projection_sha256))
