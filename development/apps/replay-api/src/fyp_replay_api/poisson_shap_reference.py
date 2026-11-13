"""Derive CS25 only from authenticated retained bytes. No new capture/labels."""
import csv
import io
import math
from pathlib import Path

from .ou_shap_worker import reference as verify_retained_c_reference,CAPTURE_SHA
from .wdl_shap_capture import N,SEASONS,MANIFEST_SHA,FEATURE_SHA,DOCUMENT_SHA,bounded,strict_json,check,sha,digest,write_json,utc

MODEL_ID='poisson_goals_CS_raw'
MODEL_SHA='e4b7ebc2e69931867a8bc6fefe1a06cf6b881098f2f15d55c1646bc3765ffca7'
MODEL_PATH='artifacts/increment2-v1/validation-selection-v1-review/goals.joblib'
TARGETS=('home_goals','away_goals')
SHOTS=['home_shots_avg_5','away_shots_avg_5','home_shots_on_target_avg_5','away_shots_on_target_avg_5']


def columns(spec):
    names=spec['feature_sets']['CS']
    check(names==spec['feature_sets']['C']+SHOTS and len(names)==len(set(names))==25
        and spec['transformed_columns']['CS']==names+[n+'__missing' for n in names],'CS_ORDER_INVALID')
    return names


def project_values(names,values,required):
    check(len(names)==len(values)==len(set(names)) and set(required)<=set(names),'CS_INPUT_COLUMNS_MISSING_OR_DUPLICATE')
    check(all(v is None or type(v)in(int,float) and math.isfinite(v) for v in values),'CS_INPUT_NONFINITE')
    lookup=dict(zip(names,values,strict=True));return [lookup[n] for n in required]


def derive(root,original):
    # Reuse the existing complete eight-member/C21/roster/saved-record verifier;
    # this invokes no OU/WDL artifact load or computation.
    manifest,spec,provenance,roster,c_operands,local,capture=verify_retained_c_reference(root,original)
    names=columns(spec);selection=manifest['selected_components']['goals']
    check(selection['id']==MODEL_ID and selection['feature_set']=='CS' and selection['variant']=='raw'
        and selection['family']=='poisson' and selection['task']=='goals' and selection['feature_count']==25
        and manifest['artifact_hashes']['goals']==MODEL_SHA and manifest['feature_columns']['goals']==names
        and manifest['output_orders']['goals']==list(TARGETS),'POISSON_SELECTION_MISMATCH')
    directory=root/'.runtime/wdl-shap-20261023/evidence/training-reference-v2'
    reader=csv.DictReader(io.StringIO(bounded(directory/'features-prefix.csv',2*1024*1024).decode('utf-8-sig')))
    check(len(reader.fieldnames)==len(set(reader.fieldnames)) and set(names)<=set(reader.fieldnames),'CS_PREFIX_COLUMNS')
    values=[]
    for row,identity,c_values in zip(reader,roster['items'],c_operands['values'],strict=True):
        check(all(row[k]==identity[k] for k in ('match_id','season','match_date')),'CS_PREFIX_ALIGNMENT')
        projected=[None if row[n]=='' else float(row[n]) for n in names]
        check(all(v is None or math.isfinite(v) for v in projected) and projected[:21]==c_values,'CS_PREFIX_VALUES')
        values.append(projected)
    check(len(values)==N,'CS_PREFIX_COUNT')
    operands={'schema_version':'poisson-cs-training-operands-v1','rows':N,'seasons':list(SEASONS),'feature_names':names,
        'match_ids':c_operands['match_ids'],'values':values,'missing_representation':None}
    doc=strict_json(bounded(directory/'saved-server-document.json'))
    check(doc['models']['goals']=={'model_id':MODEL_ID,'artifact_sha256':MODEL_SHA,'artifact_evidence':'authenticated_at_execution',
        'processing':'raw','source':'poisson_and_poisson_derived'},'POISSON_SAVED_MODEL_BINDING')
    task=doc['preview']['tasks']['goals'];out=task['output']
    check(task['status']=='computed' and task['model_id']==MODEL_ID and task['processing']=='raw'
        and out['origin']=='selected_poisson_role' and out['calibration']=='none'
        and out['derived_wdl_origin']==out['derived_ou_origin']=='poisson_derived','POISSON_SAVED_OUTPUT_BINDING')
    rates=[out['expected_'+t] for t in TARGETS]
    check(all(type(v)in(int,float) and math.isfinite(v) and v>0 for v in rates),'POISSON_SAVED_RATES')
    local={k:v for k,v in local.items() if k!='saved_probabilities'}
    local.update(cs_feature_names=names,cs_feature_values=project_values(local['feature_names'],local['feature_values'],names),
        saved_rates=rates,saved_goals_output=out,saved_goals_output_sha256=digest(out),target_order=list(TARGETS))
    check(local['cs_feature_values'][-4:]==[None]*4,'LOCAL_SHOT_MISSINGNESS_CHANGED')
    return manifest,spec,provenance,roster,operands,local,capture


def write_reference(root,original,directory):
    checked=derive(root,original);_,_,provenance,roster,operands,local,capture=checked
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=False)
    write_json(directory/'training-operands.json',operands);write_json(directory/'local-binding.json',local)
    write_json(directory/'training-roster.json',roster)
    info={'schema_version':'poisson-cs-derived-reference-v1','state':'derived','derived_at_utc':utc(),'rows':N,'seasons':list(SEASONS),
        'source_capture_manifest_sha256':CAPTURE_SHA,'source_member_hashes':capture['files'],
        'source_c_operands_sha256':provenance['operands_sha256'],'roster_sha256':provenance['roster_sha256'],
        'cs_operands_sha256':digest(operands),'selection_manifest_sha256':MANIFEST_SHA,'feature_config_sha256':FEATURE_SHA,
        'saved_document_sha256':DOCUMENT_SHA,'projection':'Exact configured CS names from retained full rows; C21 values/nulls verified unchanged.',
        'new_capture':False,'labels_opened':False,'later_rows_opened':False,'whole_source_hash_reverified':False,
        'membership_basis':provenance['membership_basis'],'files':{name:sha(bounded(directory/name,8*1024*1024)) for name in
            ('training-operands.json','training-roster.json','local-binding.json')}}
    write_json(directory/'reference-manifest.json',info);return info


def verify_reference(root,original,directory,expected):
    raw=bounded(directory/'reference-manifest.json');check(sha(raw)==expected,'CS_REFERENCE_MANIFEST_CHANGED');saved=strict_json(raw)
    checked=derive(root,original);_,_,provenance,roster,operands,local,capture=checked
    check(saved['state']=='derived' and saved['source_capture_manifest_sha256']==CAPTURE_SHA and saved['source_member_hashes']==capture['files']
        and saved['cs_operands_sha256']==digest(operands) and saved['roster_sha256']==provenance['roster_sha256'],'CS_REFERENCE_BINDING')
    for name,value in [('training-operands.json',operands),('training-roster.json',roster),('local-binding.json',local)]:
        raw=bounded(directory/name,8*1024*1024)
        check(sha(raw)==saved['files'][name] and strict_json(raw)==value,'CS_REFERENCE_CONTENT_CHANGED')
    return checked,saved
