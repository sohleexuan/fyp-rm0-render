"""Readiness evidence only. No final-test evaluation capability or authorization."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
from .git_metadata import MetadataError, selection_is_ancestor, selection_tracked_names, staged_names

import joblib
import pandas as pd

from .resolutions import (COMMIT,PUB,MANIFEST,ROSTER,build_ledger,validate_ledger,
                          read_evidence,digest,evidence_hash,repo_path,
                          CANDIDATE_EVIDENCE,validate_relative,CandidateEvidenceId)
from .frozen_evidence import ProtectedFileId, candidate_bytes, protected_bytes
from .security_amendment import (
    AMENDMENT,
    IMPLEMENTATION_FILES,
    load_amendment,
    validate_semantics,
)
from .features import ROOT,feature_columns,select_features
from .data import _hash,_truth
from .splits import validate_split_row
from .validation_data import Partition,require_partition
from .validation import artifact_prediction,_score
from .metrics import ORDERS,GOAL_COLUMNS
from .core_experiments import deterministic_json

MANIFEST_HASH='ab5965ecca7c2db7f4e807a76e7b412f7c0dc9ea0d40b91a882f08701f082973'
RUNS=('validation-selection-v1-a','validation-selection-v1-b','validation-selection-v1-review')
LEDGER='candidate_resolutions-v1.json'
MATCH_ROSTER='final_test_match_metadata_roster-v1.json'
FREEZE='selection_review_freeze-v1.json'
REPORT='final_test_readiness-v2.json'


def reject_evaluation(authorization=None,loader=None):
    raise ValueError('Separate human authorization is absent; evaluation is not implemented')


def check_protected():
    if not selection_is_ancestor():raise ValueError('Selection commit is not an ancestor')
    names=selection_tracked_names()
    names=[p for p in names if p.startswith(('src/','config/','reports/increment2-v1/published/','tests/'))
           or p in ('requirements.lock','pyproject.toml','.python-version','docs/increment2_protocol.md','docs/increment2_validation_selection.md')]
    amendment=load_amendment()
    hashes={}
    staged=set(staged_names())
    if staged&set(names):raise ValueError('Protected selection file has staged changes')
    for name in names:
        domain=CANDIDATE_EVIDENCE if name in CANDIDATE_EVIDENCE else frozenset(m.value for m in ProtectedFileId)
        actual=repo_path(name,domain,ROOT).read_bytes()
        expected=candidate_bytes(CandidateEvidenceId(name)) if name in CANDIDATE_EVIDENCE else protected_bytes(ProtectedFileId(name))
        if actual.replace(b'\r\n',b'\n')!=expected.replace(b'\r\n',b'\n'):
            change=amendment['protected_changes'].get(name)
            if change!={'before_sha256':digest(expected),'after_sha256':digest(actual)}:
                raise ValueError('Protected selection file changed: '+name)
        hashes[name]=digest(actual)
    # Catch added modeling modules as well as modifications, while allowing this
    # explicitly scoped readiness implementation and its own tests/publications.
    current={p.relative_to(ROOT).as_posix() for p in (ROOT/'src/epl_models').rglob('*.py')}
    if current-set(names)-set(IMPLEMENTATION_FILES):
        raise ValueError('Unreviewed modeling source added')
    if digest(repo_path(MANIFEST,CANDIDATE_EVIDENCE,ROOT).read_bytes())!=MANIFEST_HASH:raise ValueError('Original selection manifest changed')
    return hashes


def split_metadata(folder,expected_hash):
    path=Path(folder)/'splits.csv'
    if _hash(path)!=expected_hash:raise ValueError('Split hash mismatch')
    with path.open(encoding='utf-8-sig',newline='') as stream:
        reader=csv.DictReader(stream)
        if set(reader.fieldnames or [])!={'match_id','season','match_date','split','split_status'}:raise ValueError('Unexpected split metadata fields')
        rows=list(reader)
    ids=[r['match_id'] for r in rows]
    if len(ids)!=len(set(ids)) or any(not i for i in ids):raise ValueError('Duplicate/empty split ID')
    for row in rows:validate_split_row(row)
    return rows


def build_match_roster(routes,split_hash):
    matches=sorted([{k:r[k] for k in ('match_id','season','split')} for r in routes if r['split']=='test'],key=lambda r:r['match_id'])
    ids=[r['match_id'] for r in matches]
    counts=Counter(r['season'] for r in matches)
    if len(ids)!=760 or len(set(ids))!=760 or counts!={'2024/25':380,'2025/26':380}:raise ValueError('Expected 760 unique test IDs, 380 per season')
    return dict(schema_version='final-test-match-metadata-roster-v1',source_split_sha256=split_hash,
                source='data/processed/increment1-v1/splits.csv',count=760,season_counts=dict(sorted(counts.items())),matches=matches)


def validate_match_roster(record,routes,split_hash):
    if record!=build_match_roster(routes,split_hash):raise ValueError('Match metadata roster differs from frozen split IDs or contains forbidden fields')
    return True


def _selection_authority():
    manifest=read_evidence(CandidateEvidenceId.MANIFEST)
    expected=manifest['provenance']['dataset_artifact_hashes']
    if manifest['status']!='review_pending' or digest(candidate_bytes(CandidateEvidenceId.MANIFEST))!=MANIFEST_HASH:
        raise ValueError('Selection commit/manifest binding mismatch')
    folder=repo_path('data/processed/increment1-v1',{'data/processed/increment1-v1'},ROOT)
    repo_path('data/processed/increment1-v1/splits.csv',{'data/processed/increment1-v1/splits.csv'},ROOT)
    routes=split_metadata(folder,expected['splits.csv'])
    allowed={r['match_id'] for r in routes if r['split']=='validation' and r['season']=='2023/24' and r['match_date']>='2024-01-01'}
    if len(allowed)!=184:raise ValueError('Expected 184 frozen selection IDs')
    return expected,allowed,{r['match_id'] for r in routes}


def selection_rows(table,requested_ids=None,all_ids=None):
    """Decode only selection rows of the frozen, single-line UTF-8 CSV format.

    Mixed-file bytes pass through checksum/I/O, but excluded payload bytes are
    discarded before CSV parsing/decoding. This is an application boundary,
    not an OS sandbox. Embedded newlines/quoted IDs are rejected, not guessed.
    """
    # Table identifiers select fixed paths; caller ID collections only constrain
    # the internally derived authority and can never grant permission.
    if table not in ('matches','features','labels'):raise ValueError('Unknown selection table ID')
    expected,allowed,frozen_ids=_selection_authority()
    if requested_ids is not None:
        requested=list(requested_ids)
        if len(requested)!=184 or len(set(requested))!=184 or set(requested)!=allowed:
            raise ValueError('Requested IDs must equal all 184 frozen validation-selection IDs')
    if all_ids is not None and (len(list(all_ids))!=len(frozen_ids) or set(all_ids)!=frozen_ids):
        raise ValueError('Caller routing IDs differ from frozen metadata')
    all_ids=frozen_ids
    relative='data/processed/increment1-v1/'+table+'.csv'
    path=repo_path(relative,{'data/processed/increment1-v1/'+n+'.csv' for n in ('matches','features','labels')},ROOT)
    if _hash(path)!=expected[table+'.csv']:raise ValueError('Selection payload dataset hash mismatch')
    retained={};seen=set()
    with path.open('rb') as stream:
        header=stream.readline().decode('utf-8-sig').rstrip('\r\n')
        fields=next(csv.reader([header]))
        if not fields or fields[0]!='match_id' or len(fields)!=len(set(fields)):raise ValueError('Expected unique header with first-column match_id')
        for line in stream:
            envelope,separator,_=line.partition(b',')
            if not separator or b'"' in envelope:raise ValueError('Unsupported ID envelope')
            identity=envelope.decode('ascii')
            if identity not in all_ids or identity in seen:raise ValueError('Dataset ID envelope mismatch')
            seen.add(identity)
            if identity not in allowed:continue
            values=next(csv.reader([line.decode('utf-8').rstrip('\r\n')],strict=True))
            if len(values)!=len(fields):raise ValueError('Invalid selected row')
            retained[identity]=dict(zip(fields,values,strict=True))
    if seen!=all_ids or set(retained)!=allowed:raise ValueError('Missing dataset IDs')
    if _hash(path)!=expected[table+'.csv']:raise ValueError('Selection payload changed during decoding')
    return retained


def replay_partition(folder,routes,audit):
    routing={r['match_id']:r for r in routes};allowed={i for i,r in routing.items() if r['split']=='validation' and r['match_date']>='2024-01-01'}
    if len(allowed)!=184:raise ValueError('Expected exactly 184 selection rows')
    tables={name:selection_rows(name,allowed,set(routing)) for name in ('matches','features','labels')}
    audit.update(decoded_roles=['validation_selection'],decoded_rows_per_table={k:len(v) for k,v in tables.items()},final_test_payload_rows_decoded=0)
    ids=sorted(allowed,key=lambda i:(routing[i]['match_date'],i));truth=[];features=[];metadata=[]
    for identity in ids:
        route=routing[identity];match=tables['matches'][identity];feat=tables['features'][identity]
        for row in (match,feat):
            if any(row.get(k)!=route[k] for k in ('season','match_date')):raise ValueError('Selection metadata mismatch')
        value=_truth(tables['labels'][identity])
        if value!=_truth(match):raise ValueError('Selection label mismatch')
        truth.append(value);features.append(feat);metadata.append({k:route[k] for k in ('season','match_date')})
    index=pd.Index(ids,name='match_id')
    part=Partition('validation_selection',select_features(pd.DataFrame(features,index=index),'CSO'),
                   pd.DataFrame(truth,index=index),pd.DataFrame(metadata,index=index))
    require_partition(part,'validation_selection')
    return part


def check_artifact(artifact,role,manifest):
    selected=manifest['selected_components'][role];c=artifact['candidate']
    if c['id']+'_'+artifact['variant']!=selected['id']:raise ValueError('Artifact selected identity mismatch')
    for key in ('task','family','feature_set','parameters','feature_count'):
        if c[key]!=selected[key]:raise ValueError('Artifact candidate metadata mismatch: '+key)
    if artifact['feature_columns']!=manifest['feature_columns'][role]:raise ValueError('Artifact ordered feature list mismatch')
    if artifact['output_order']!=manifest['output_orders'][role]:raise ValueError('Artifact class/output order mismatch')
    if artifact['feature_columns']!=feature_columns(c['feature_set']):raise ValueError('Feature configuration mismatch')
    pipelines=artifact['models'] if role=='goals' else {role:artifact.get('base_pipeline',artifact['model'])}
    if role=='goals' and list(pipelines)!=GOAL_COLUMNS:raise ValueError('Goal model column order mismatch')
    expected=manifest['preprocessing_metadata'][role]
    if set(pipelines)!=set(expected):raise ValueError('Preprocessing target mismatch')
    for target,pipeline in pipelines.items():
        if pipeline.named_steps['preprocess'].summary()!=expected[target]:raise ValueError('Fitted preprocessing mismatch')
    if role!='goals' and artifact['model'].classes_.tolist()!=list(range(len(ORDERS[role]))):raise ValueError('Encoded class order mismatch')


def verify_artifacts(manifest,partition):
    results={};first={}
    for run in RUNS:
        results[run]={}
        for role,expected_hash in manifest['artifact_hashes'].items():
            relative=f'artifacts/increment2-v1/{run}/{role}.joblib'
            path=repo_path(relative,{f'artifacts/increment2-v1/{r}/{k}.joblib' for r in RUNS for k in ('goals','wdl','ou')},ROOT)
            if path.is_symlink() or digest(path.read_bytes())!=expected_hash:raise ValueError('Artifact hash mismatch')
            artifact=joblib.load(path);check_artifact(artifact,role,manifest)
            prediction=artifact_prediction(artifact,partition);metrics=_score(partition,prediction,role)
            if metrics!=manifest['selected_components'][role]['metrics']:raise ValueError('Validation replay metric mismatch')
            if role in first:pd.testing.assert_frame_equal(first[role],prediction,check_exact=True)
            else:first[role]=prediction
            results[run][role]=dict(sha256=expected_hash,metadata_verified=True,metrics=metrics,reload_exact=True)
    return results


def freeze_evidence(ledger,replay):
    manifest=read_evidence(CandidateEvidenceId.MANIFEST)
    return dict(schema_version='selection-review-freeze-v1',status='selection_frozen',
                selection_commit=COMMIT,selection_manifest_sha256=MANIFEST_HASH,
                review=dict(passed=True,actionable_critical=0,actionable_important=0,actionable_minor=0,
                            evidence='Independent validation review and conditional local commit approved in this project conversation; commit f69a3f2 records the reviewed change set'),
                selected_components={k:v['id'] for k,v in manifest['selected_components'].items()},
                artifact_hashes=manifest['artifact_hashes'],candidate_resolution_ledger_sha256=digest(deterministic_json(ledger)),
                candidate_coverage=55,unresolved=0,validation_replay_sha256=digest(deterministic_json(replay)),
                final_test_authorized=False,final_test_unopened=True)


def validate_freeze(record,expected):
    if not isinstance(record,dict) or record.get('status')!='selection_frozen' or record!=expected:
        raise ValueError('Missing, malformed, stale or forged review/freeze evidence')


def read_freeze_file(value):
    validate_relative(value)
    # Enumerated exact file names, never a caller-defined containment prefix.
    base='reports/increment2-v1/'
    runs=repo_path(base+'runs',{base+'runs'},ROOT)
    allowlist={base+'published/'+FREEZE}
    for child in runs.iterdir():
        if child.name and all(c.isascii() and (c.isalnum() or c in '-_') for c in child.name):
            allowlist.add(base+'runs/'+child.name+'/'+FREEZE)
    return json.loads(repo_path(value,allowlist,ROOT).read_text(encoding='utf-8'))


def ensure_authorization_absent():
    for directory in ('config','reports','artifacts'):
        for path in (ROOT/directory).rglob('*.json'):
            if not any(word in path.name for word in ('authorization','manifest','freeze','readiness')):continue
            value=json.loads(path.read_text(encoding='utf-8'))
            if value.get('final_test_authorized') is True or value.get('test_evaluation_started') is True:
                raise ValueError('Unexpected authorization or test evaluation record')
            if 'authorization' in path.name:raise ValueError('Unknown authorization record')


def run_readiness(freeze=None,*,create_attestation=False):
    if not create_attestation and (not isinstance(freeze,dict) or freeze.get('status')!='selection_frozen'):
        raise ValueError('Missing or malformed review/freeze evidence')
    protected=check_protected();ensure_authorization_absent()
    manifest=read_evidence(CandidateEvidenceId.MANIFEST)
    ledger=build_ledger();validate_ledger(ledger)
    if not create_attestation:
        expected_freeze=freeze_evidence(ledger,{})
        for key,value in expected_freeze.items():
            if key!='validation_replay_sha256' and freeze.get(key)!=value:raise ValueError('Stale or forged review evidence')
        if set(freeze)!=set(expected_freeze):raise ValueError('Unknown review evidence fields')
    expected=manifest['provenance']['dataset_artifact_hashes'];folder=ROOT/'data/processed/increment1-v1'
    for name,value in expected.items():
        if name not in ('matches.csv','features.csv','labels.csv','splits.csv'):raise ValueError('Unexpected dataset path')
        relative='data/processed/increment1-v1/'+name
        path=repo_path(relative,{'data/processed/increment1-v1/'+n for n in ('matches.csv','features.csv','labels.csv','splits.csv')},ROOT)
        if _hash(path)!=value:raise ValueError('Dataset hash mismatch')
    routes=split_metadata(folder,expected['splits.csv']);roster=build_match_roster(routes,expected['splits.csv'])
    validate_semantics(deterministic_json(ledger),deterministic_json(roster))
    audit={};part=replay_partition(folder,routes,audit);replay=verify_artifacts(manifest,part)
    for name,value in expected.items():
        if _hash(folder/name)!=value:raise ValueError('Dataset changed during replay')
    check_protected()
    attestation=freeze_evidence(ledger,replay)
    if create_attestation:
        # Explicit checkpoint approval permits recording the already completed
        # review. This flag cannot create evaluation authorization.
        freeze=attestation
    validate_freeze(freeze,attestation)
    report=dict(schema_version='final-test-readiness-v2',selection_commit=COMMIT,selection_manifest_sha256=MANIFEST_HASH,
                selection_review_passed=True,selection_frozen=True,readiness_checks_passed=False,
                readiness_state='security_review_pending',semantic_invariants_passed=True,
                security_amendment_sha256=digest(repo_path(AMENDMENT,{AMENDMENT},ROOT).read_bytes()),
                ready_for_separate_human_authorization=False,final_test_authorized=False,final_test_unopened=True,
                review_freeze_sha256=digest(deterministic_json(freeze)),candidate_resolution_ledger_sha256=digest(deterministic_json(ledger)),
                candidate_roster_sha256=evidence_hash(CandidateEvidenceId.ROSTER),match_metadata_roster_sha256=digest(deterministic_json(roster)),
                dataset_hashes=expected,protected_file_hashes=protected,selected_components=freeze['selected_components'],
                artifact_hashes=manifest['artifact_hashes'],validation_replay=replay,payload_access_audit=audit,
                candidate_resolution_counts=ledger['counts'],
                readiness_source_hashes={name:digest((ROOT/name).read_bytes()) for name in
                                        ('src/epl_models/readiness.py','src/epl_models/resolutions.py','src/epl_models/frozen_evidence.py','src/epl_models/security_amendment.py','src/epl_models/git_metadata.py')})
    return {LEDGER:ledger,MATCH_ROSTER:roster,FREEZE:freeze,REPORT:report}


def main(argv=None):
    parser=argparse.ArgumentParser(description='Readiness only; cannot authorize or evaluate final test')
    parser.add_argument('--run-id',required=True);parser.add_argument('--scope',default='readiness')
    parser.add_argument('--record-approved-review',action='store_true');parser.add_argument('--freeze-evidence')
    args=parser.parse_args(argv)
    try:
        if args.scope!='readiness':reject_evaluation()
        if not args.run_id or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.run_id):raise ValueError('Invalid run ID')
        target=ROOT/'reports/increment2-v1/runs'/args.run_id
        if target.exists():raise ValueError('Run exists')
        freeze=read_freeze_file(args.freeze_evidence) if args.freeze_evidence else None
        if freeze is None and not args.record_approved_review:raise ValueError('Missing review/freeze evidence')
        payloads=run_readiness(freeze,create_attestation=args.record_approved_review)
        target.mkdir(parents=True)
        for name,record in payloads.items():(target/name).write_bytes(deterministic_json(record))
        print(json.dumps(dict(readiness_checks_passed=False,readiness_state='security_review_pending',semantic_invariants_passed=True,final_test_authorized=False,run_id=args.run_id)))
        return 0
    except (ValueError,KeyError,TypeError,OSError,AssertionError,MetadataError) as exc:
        print(json.dumps(dict(readiness_checks_passed=False,final_test_authorized=False,error_type=type(exc).__name__)))
        return 2


if __name__=='__main__':raise SystemExit(main())
