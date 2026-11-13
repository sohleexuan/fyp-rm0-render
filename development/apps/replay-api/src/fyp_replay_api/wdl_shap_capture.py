"""Bounded training-prefix and retained-record capture. No mixed-season loader."""
import csv
from datetime import date,datetime,timezone
import hashlib
import json
import math
import os
from pathlib import Path

N=3040
SEASONS=tuple(f'{y}/{str(y+1)[-2:]}' for y in range(2015,2023))
MANIFEST='reports/increment2-v1/published/selection_manifest-v1.json'
MANIFEST_SHA='ab5965ecca7c2db7f4e807a76e7b412f7c0dc9ea0d40b91a882f08701f082973'
FEATURE_CONFIG='config/experiments/feature_sets-v1.json'
FEATURE_SHA='50cfacef928c1cb188ff467a0fd2be40dd38ebd8100573a23dfdf6be5b78800a'
WDL_PATH='artifacts/increment2-v1/validation-selection-v1-review/wdl.joblib'
WDL_SHA='9f649f2102727bf7ce6d3df7e79df2ea1e580e8c47abc240ac7dc67c87b274a2'
MODEL_ID='lr_wdl_C_raw'
RECORD_ID='0e518674-423a-45b4-9a5c-7214062a82d8'
EXECUTION_ID='7bb73712-24e1-4ad0-9301-2645e932bf82'
DOCUMENT_SHA='80bb0d4c1742643c8bc1ea4e34026ceae416b9ced9724df0e01e5469b0ad63b8'
SPLIT_FIELDS=('match_id','season','match_date','split','split_status')
MAX_LINE=8192
MAX_PREFIX=4*1024*1024


def check(value,reason):
    if not value:raise ValueError(reason)


def canonical(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode('utf-8')


def sha(raw):return hashlib.sha256(raw).hexdigest()


def digest(value):return sha(canonical(value))


def utc():return datetime.now(timezone.utc).isoformat().replace('+00:00','Z')


def unique(pairs):
    d={}
    for k,v in pairs:
        check(k not in d,'DUPLICATE_JSON_KEY');d[k]=v
    return d


def reject(_):raise ValueError('NONFINITE_JSON')


def strict_json(raw):
    result=json.loads(raw.decode('utf-8'),object_pairs_hook=unique,parse_constant=reject)
    def visit(value):
        if type(value)is float:check(math.isfinite(value),'NONFINITE_JSON')
        elif isinstance(value,dict):
            for item in value.values():visit(item)
        elif isinstance(value,list):
            for item in value:visit(item)
    visit(result);return result


def bounded(path,limit=262144):
    with Path(path).open('rb') as stream:raw=stream.read(limit+1)
    check(len(raw)<=limit,'METADATA_TOO_LARGE')
    return raw


def metadata(original):
    raw=bounded(original/MANIFEST);check(sha(raw)==MANIFEST_SHA,'SELECTION_DIGEST_MISMATCH')
    manifest=strict_json(raw)
    raw_features=bounded(original/FEATURE_CONFIG);check(sha(raw_features)==FEATURE_SHA,'FEATURE_CONFIG_MISMATCH')
    spec=strict_json(raw_features);names=spec['feature_sets']['C']
    check(names==spec['core'] and len(names)==21 and len(set(names))==21,'C_COLUMNS_INVALID')
    check(spec['transformed_columns']['C']==names+[n+'__missing' for n in names],'TRANSFORM_COLUMNS_INVALID')
    selected=manifest['selected_components']['wdl']
    check(selected['id']==MODEL_ID and selected['variant']=='raw' and selected['feature_set']=='C'
        and selected['family']=='lr' and manifest['artifact_hashes']['wdl']==WDL_SHA
        and manifest['feature_columns']['wdl']==names and manifest['output_orders']['wdl']==['H','D','A'],'WDL_IDENTITY_MISMATCH')
    for relative in (FEATURE_CONFIG,'src/epl_models/features.py','src/epl_models/preprocessing.py'):
        check(sha(bounded(original/relative))==manifest['provenance']['source_and_config_hashes'][relative],'PREPROCESS_SOURCE_MISMATCH')
    recorded=strict_json(bounded(original/'data/processed/increment1-v1/artifact_hashes.json'))
    for name in ('features.csv','splits.csv'):
        check(recorded[name]==manifest['provenance']['dataset_artifact_hashes'][name],'RECORDED_DATASET_HASH_MISMATCH')
    return manifest,spec,recorded


def _line(stream,captured):
    line=bytearray()
    while True:
        # Deliberately unbuffered one-byte reads: never prefetch a later row.
        byte=stream.read(1)
        check(bool(byte),'TRUNCATED_TRAINING_PREFIX')
        line.extend(byte);captured.extend(byte)
        check(len(line)<=MAX_LINE and len(captured)<=MAX_PREFIX,'PREFIX_READ_LIMIT')
        if byte==b'\n':break
    check(b'\x00' not in line,'INVALID_CSV_LINE')
    fields=next(csv.reader([line.decode('utf-8-sig').rstrip('\r\n')],strict=True))
    check(all('\n' not in item and '\r' not in item for item in fields),'MULTILINE_CSV_FORBIDDEN')
    return fields


def _identity(row):
    identity=row['match_id'];season=row['season'];day=row['match_date']
    check(type(identity)is str and identity.strip()==identity and identity!='','INVALID_TRAINING_ID')
    check(season in SEASONS,'NONTRAINING_ROW_IN_PREFIX')
    parsed=date.fromisoformat(day);year=int(season[:4])
    check(parsed.isoformat()==day and date(year,7,1)<=parsed<=date(year+1,8,31),'INVALID_TRAINING_DATE')
    return identity,season,day


def read_prefix(path,header,*,count=N,per_season=380):
    """Generic testable reader; production capture always supplies fixed 3040/380."""
    check(type(count)is int and 0<count<=N and type(per_season)is int and per_season>0,'INVALID_PREFIX_COUNT')
    captured=bytearray();rows=[];seen=set();counts=dict.fromkeys(SEASONS,0);previous=None
    started=utc()
    with Path(path).open('rb',buffering=0) as stream:
        before=os.fstat(stream.fileno())
        check(tuple(_line(stream,captured))==tuple(header),'PREFIX_HEADER_MISMATCH')
        for _ in range(count):
            values=_line(stream,captured);check(len(values)==len(header),'PREFIX_COLUMN_COUNT')
            row=dict(zip(header,values,strict=True));identity,season,day=_identity(row)
            key=(season,day,identity)
            check(identity not in seen and (previous is None or key>previous),'PREFIX_ORDER_OR_DUPLICATE')
            if 'split' in row:check(row['split']=='train','NONTRAINING_SPLIT')
            seen.add(identity);previous=key;counts[season]+=1;rows.append(row)
        after=os.fstat(stream.fileno())
        consumed=stream.tell()
    stable=lambda info:(info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)
    check(stable(before)==stable(after),'PREFIX_SOURCE_CHANGED')
    check(consumed==len(captured),'PREFIX_OFFSET_MISMATCH')
    check(all(n==per_season for n in counts.values()) and sum(counts.values())==count,'TRAINING_SEASON_COUNTS')
    return rows,bytes(captured),{'read_started_at_utc':started,'read_completed_at_utc':utc(),
        'prefix_bytes_read':consumed,'prefix_sha256':sha(captured),'rows':count,'season_counts':counts,
        'source_size_metadata':before.st_size,'source_mtime_ns_metadata':before.st_mtime_ns,
        'source_file_id_metadata':[before.st_dev,before.st_ino],'within_read_stable':True,
        'read_ahead_bytes':0,'later_rows_read':0,'whole_file_hash_reverified':False}


def capture_reference(original,output,manifest,spec,recorded):
    from epl_pipeline.features import FEATURE_FIELDS
    source=original/'data/processed/increment1-v1'
    splits,split_bytes,split_info=read_prefix(source/'splits.csv',SPLIT_FIELDS)
    rows,feature_bytes,feature_info=read_prefix(source/'features.csv',FEATURE_FIELDS)
    roster=[];operands=[]
    for s,f in zip(splits,rows,strict=True):
        check(_identity(s)==_identity(f),'TRAINING_PREFIX_ALIGNMENT')
        check(f['feature_as_of']==f"{f['match_date']} start-of-date; source calendar"
            and f['availability_basis']=='reconstructed_prior_date_not_publication_verified','FEATURE_AS_OF_MISMATCH')
        for side in ('home','away'):
            check(not f[side+'_max_history_date'] or f[side+'_max_history_date']<f['match_date'],'FEATURE_HISTORY_CUTOFF')
        values=[]
        for name in spec['feature_sets']['C']:
            value=None if f[name]=='' else float(f[name])
            check(value is None or math.isfinite(value),'INVALID_TRAINING_FEATURE')
            values.append(value)
        roster.append({k:s[k] for k in ('match_id','season','match_date','split')})
        operands.append(values)
    for name,raw in [('splits-prefix.csv',split_bytes),('features-prefix.csv',feature_bytes)]:
        (output/name).write_bytes(raw)
    roster_data={'schema_version':'wdl-training-roster-v1','rows':N,'seasons':list(SEASONS),'items':roster}
    operand_data={'schema_version':'wdl-training-operands-v1','rows':N,'feature_names':spec['feature_sets']['C'],
        'match_ids':[r['match_id'] for r in roster],'values':operands,'missing_representation':None}
    write_json(output/'training-roster.json',roster_data);write_json(output/'training-operands.json',operand_data)
    provenance={'schema_version':'wdl-training-prefix-capture-v1','dataset_version':'increment1-v1',
        'scope':'training_only_2015_16_to_2022_23','rows':N,'seasons':list(SEASONS),
        'selection_manifest_sha256':MANIFEST_SHA,'recorded_code_commit':manifest['provenance']['code_commit'],
        'recorded_working_tree_dirty':manifest['provenance']['working_tree_dirty'],
        'feature_config_sha256':FEATURE_SHA,'roster_sha256':digest(roster_data),'operands_sha256':digest(operand_data),
        'sources':{'splits':{**split_info,'relative_path':'data/processed/increment1-v1/splits.csv','recorded_whole_file_sha256':recorded['splits.csv']},
            'features':{**feature_info,'relative_path':'data/processed/increment1-v1/features.csv','recorded_whole_file_sha256':recorded['features.csv']}},
        'membership_basis':'Captured ordered prefixes, aligned IDs/seasons and retained selection metadata; not independent authentication of original training membership.',
        'labels_opened':False,'mixed_season_loader_called':False}
    write_json(output/'training-capture.json',provenance)
    return provenance


def write_json(path,value):
    # Ordinary immutable evidence, exclusive creation; never overwrite prior output.
    with Path(path).open('xb') as stream:stream.write(canonical(value)+b'\n')


def bind_document(document,envelope,spec,configuration_sha):
    check(envelope['record_id']==RECORD_ID and envelope['execution_id']==EXECUTION_ID
        and envelope['content_sha256']==DOCUMENT_SHA and digest(document)==DOCUMENT_SHA
        and envelope['document']==document,'SAVED_DOCUMENT_BINDING_MISMATCH')
    check(document['schema_version']=='development-preview-record-v1'
        and document['evidence_kind']=='selected_model_execution' and document['execution_id']==EXECUTION_ID
        and document['mode']=='development_preview' and document['publishable'] is False
        and document['predictions_available'] is False and document['strict_snapshot_passed'] is False,'SAVED_RECORD_KIND_INVALID')
    preview=document['preview'];source=document['input'];policy=document['application_policy']
    expected=spec['feature_sets']['C']+[
        'home_shots_avg_5','home_shots_on_target_avg_5','home_opponent_adjusted_ppg_5',
        'away_shots_avg_5','away_shots_on_target_avg_5','away_opponent_adjusted_ppg_5']
    check(source['feature_names']==expected and len(source['feature_values'])==27,'SAVED_INPUT_COLUMNS')
    check(all(v is None or type(v)in(int,float) and math.isfinite(v) for v in source['feature_values']),'SAVED_INPUT_VALUES')
    check(source['missing_features']==[n for n,v in zip(expected,source['feature_values'],strict=True) if v is None],'SAVED_INPUT_MISSINGNESS')
    check(preview['execution_id']==EXECUTION_ID and preview['input_revision']==source['revision']
        and preview['fixture']==document['fixture'] and preview['provider_match_id']==envelope['provider_match_id']
        and envelope['provider_match_id']==document['fixture']['provider_match_id'],'SAVED_EXECUTION_IDENTITY')
    check(source['configuration_version']=='increment-1-v1' and policy==preview['application_policy']
        and policy['configuration_sha256']==configuration_sha and policy['snapshot_sha256']==source['feature_snapshot_sha256'],'SAVED_FEATURE_CONFIG_BINDING')
    model=document['models']['wdl'];task=preview['tasks']['wdl']
    check(model=={'model_id':MODEL_ID,'artifact_sha256':WDL_SHA,'artifact_evidence':'authenticated_at_execution',
        'processing':'raw','source':'selected_classifier'} and task['status']=='computed'
        and task['model_id']==MODEL_ID and task['processing']=='raw','SAVED_WDL_BINDING')
    from .forecast_metrics import probabilities
    result=task['output']
    check(result['labels']==['H','D','A'] and result['task']=='wdl' and result['origin']=='selected_classifier_role'
        and result['calibration']=='none' and result['component_ids']==[MODEL_ID],'SAVED_WDL_OUTPUT_BINDING')
    probabilities(result['probabilities'],3)
    return {'record_id':RECORD_ID,'execution_id':EXECUTION_ID,'document_sha256':DOCUMENT_SHA,
        'match_id':document['fixture']['provider_match_id'],'input_revision':source['revision'],
        'recorded_feature_snapshot_sha256':source['feature_snapshot_sha256'],'raw_input_sha256':digest(source),
        'feature_config_sha256':FEATURE_SHA,'feature_names':source['feature_names'],'feature_values':source['feature_values'],
        'missing_features':source['missing_features'],'configuration_version':source['configuration_version'],
        'dataset_version':source['dataset_version'],'saved_probabilities':result['probabilities'],
        'original_generated_at_utc':preview['completed_at_utc'],'original_saved_at_utc':envelope['saved_at_utc'],
        'snapshot_binding_limit':'Recorded snapshot digest bound by canonical document; full strict snapshot not independently reconstructed.'}


def capture_local(root,original,output,spec,recorded):
    directory=root/'.fr3-selected-preview'
    doc_bytes=bounded(directory/'live-1-server-document.json')
    envelope_bytes=bounded(directory/'live-1-record-before.json')
    receipt=strict_json(bounded(directory/'record-verification.json'))
    check(receipt['new_record_id']==RECORD_ID and receipt['execution_id']==EXECUTION_ID
        and receipt['content_sha256']==DOCUMENT_SHA,'RECORDED_RECEIPT_MISMATCH')
    configuration=bounded(original/'data/processed/increment1-v1/configuration.json')
    check(sha(configuration)==recorded['configuration.json'],'CONFIGURATION_DIGEST_MISMATCH')
    bound=bind_document(strict_json(doc_bytes),strict_json(envelope_bytes),spec,sha(configuration))
    bound['source_files']={'server_document_sha256':sha(doc_bytes),'record_envelope_sha256':sha(envelope_bytes),
        'directory':'.fr3-selected-preview'}
    (output/'saved-server-document.json').write_bytes(doc_bytes)
    (output/'saved-record-envelope.json').write_bytes(envelope_bytes)
    write_json(output/'local-binding.json',bound);return bound
