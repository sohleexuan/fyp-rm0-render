"""Checkpoint-specific routing: train/calibration/selection only, final test disabled."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from .git_metadata import current_branch, head_commit, tracked_changed_names

from .frozen_evidence import path_for, validation_bytes
from .frozen_evidence import ValidationEvidenceId

import pandas as pd

from .data import _rows, _hash, _truth, _load_development
from .features import ROOT, feature_columns, select_features
from .splits import TRAIN_SEASONS, validate_split_row
from .candidates import _index_contract

BASE_COMMIT='af1b18e787063996482bb1d385a68e8641ace45f'
PROTOCOL='config/experiments/increment2-v1.json'
FREEZE='reports/increment2-v1/published/core_hyperparameters-v1.json'
FEATURES='config/experiments/feature_sets-v1.json'
SHORTLIST='reports/increment2-v1/published/experimental_validation_shortlist-v1.json'
INPUTS=(PROTOCOL,FREEZE,FEATURES,SHORTLIST)
COUNTS={'train':3040,'validation_calibration':196,'validation_selection':184}


def _working_bytes(path):return (ROOT/path).read_bytes()


def verify_committed_inputs():
    result={}
    for identifier in ValidationEvidenceId:
        path=path_for(identifier)
        actual=_working_bytes(path)
        if actual.replace(b'\r\n',b'\n')!=validation_bytes(identifier).replace(b'\r\n',b'\n'):
            raise ValueError(f'Input differs from committed version: {path}')
        result[path]=hashlib.sha256(actual).hexdigest()
    return result


def validation_roster():
    verify_committed_inputs()
    freeze=json.loads(_working_bytes(FREEZE));shortlist=json.loads(_working_bytes(SHORTLIST))
    expected={('lr','wdl'):['C'],('rf','wdl'):['C','CS'],('xgb','wdl'):['C','CS','CSO'],
              ('lr','ou'):['C'],('rf','ou'):['C'],('xgb','ou'):['C'],('poisson','goals'):['C','CS','CSO']}
    actual={(u['family'],u['task']):u['feature_sets'] for u in shortlist['units']}
    if actual!=expected or len(shortlist['units'])!=7:raise ValueError('Validation roster differs from approval')
    result=[]
    for (family,task),sets in expected.items():
        selected=next(s for s in freeze['selected'] if (s['family'],s['task'])==(family,task))
        for features in sets:
            result.append(dict(id=f'{family}_{task}_{features}',family=family,task=task,feature_set=features,
                               feature_count=len(feature_columns(features)),parameters=selected['parameters']))
    result.append(dict(id='mean_goal_poisson_goals',family='mean_goal_poisson',task='goals',
                       feature_set=None,feature_count=0,parameters={'floor':1e-12}))
    for task in ('wdl','ou'):
        result.append(dict(id=f'frequency_{task}',family='frequency',task=task,feature_set=None,
                           feature_count=0,parameters={'alpha':1.0}))
    if len(result)!=15 or len({r['id'] for r in result})!=15:raise ValueError('Expected 15 base configurations')
    return result


def verify_no_authorization():
    for directory in ('config','reports','artifacts'):
        folder=ROOT/directory
        if not folder.exists():continue
        for path in folder.rglob('*.json'):
            if 'manifest' not in path.name and 'authorization' not in path.name:continue
            record=json.loads(path.read_text(encoding='utf-8'))
            if record.get('status')=='selection_frozen' or record.get('final_test_authorized') is True:
                raise ValueError('Final-test authorization unexpectedly exists')


def reject_final_test(manifest=None):
    raise ValueError('Final test remains prohibited; this checkpoint cannot authorize or load it')


def preflight(folder):
    hashes=verify_committed_inputs()
    if head_commit()!=BASE_COMMIT:
        raise ValueError('Unexpected validation starting HEAD')
    if tracked_changed_names():
        raise ValueError('Committed source/configuration was modified before validation')
    if current_branch()!='feature/increment2-modeling':
        raise ValueError('Unexpected branch')
    verify_no_authorization();validation_roster()
    folder=Path(folder);routing={};counts=dict.fromkeys(COUNTS,0)
    # Routing metadata only. No matches/features/labels are opened before this count gate.
    for row in _rows(folder/'splits.csv'):
        validate_split_row(row)
        identity=row['match_id']
        if not identity or identity in routing:raise ValueError('Duplicate or missing routing ID')
        role='train' if row['split']=='train' else (
            'validation_calibration' if row['split']=='validation' and row['match_date']<'2024-01-01'
            else 'validation_selection' if row['split']=='validation' else 'excluded')
        routing[identity]={**row,'role':role}
        if role in counts:counts[role]+=1
    if counts!=COUNTS:raise ValueError(f'Partition count mismatch: expected {COUNTS}; actual {counts}')
    expected=json.loads(_working_bytes(FREEZE))['provenance']['dataset_artifact_hashes']
    recorded=json.loads((folder/'artifact_hashes.json').read_text())
    if any(recorded.get(k)!=v for k,v in expected.items()):raise ValueError('Dataset manifest hash mismatch')
    observed={name:_hash(folder/name) for name in expected}
    if observed!=expected:raise ValueError('Dataset bytes differ from frozen dataset')
    return dict(input_hashes=hashes,counts=counts,routing=routing,dataset_hashes=observed,
                base_commit=BASE_COMMIT,tracked_working_tree_clean=True,final_test_authorization_exists=False)


@dataclass
class Partition:
    role: str
    features: pd.DataFrame
    labels: pd.DataFrame
    metadata: pd.DataFrame


def require_partition(partition, role):
    if role not in COUNTS or partition.role!=role:raise ValueError(f'Expected {role} partition')
    for frame in (partition.features,partition.labels,partition.metadata):_index_contract(frame)
    if not (partition.features.index.identical(partition.labels.index)
            and partition.features.index.identical(partition.metadata.index)):
        raise ValueError('Partition match_id index alignment mismatch')
    if len(partition.features)!=COUNTS[role]:raise ValueError(f'Expected {COUNTS[role]} {role} rows')
    meta=partition.metadata
    if role=='train':
        if not set(meta.season)<=set(TRAIN_SEASONS):raise ValueError('Expected training seasons only')
    else:
        if set(meta.season)!={'2023/24'}:raise ValueError('Expected validation season only')
        before=meta.match_date<'2024-01-01'
        if not (before.all() if role=='validation_calibration' else (~before).all()):
            raise ValueError('Validation chronological cutoff mismatch')
    for row in meta.to_dict('records'):
        validate_split_row({**row,'split':'train' if role=='train' else 'validation'})


def _load_subset(folder,checked,role):
    if role not in ('validation_calibration','validation_selection'):reject_final_test()
    routing=checked['routing'];allowed={i for i,row in routing.items() if row['role']==role};tables={}
    for name in ('matches','features','labels'):
        seen=set();retained={}
        for row in _rows(folder/(name+'.csv')):
            identity=row['match_id']
            if identity not in routing or identity in seen:raise ValueError('Dataset ID alignment mismatch')
            seen.add(identity)
            if identity in allowed:retained[identity]=row
        if seen!=set(routing):raise ValueError('Missing dataset IDs')
        tables[name]=retained
    ids=sorted(allowed,key=lambda i:(routing[i]['match_date'],i));features=[];labels=[];metadata=[]
    for identity in ids:
        route=routing[identity];match=tables['matches'][identity];feat=tables['features'][identity]
        for row in (match,feat):
            if any(row.get(k)!=route[k] for k in ('season','match_date')):raise ValueError('Metadata mismatch')
        for side in ('home','away'):
            if side+'_team_id' in match and feat.get(side+'_team_id')!=match[side+'_team_id']:
                raise ValueError('Team identity mismatch')
            prior=feat.get(side+'_max_history_date','')
            if prior and prior>=route['match_date']:raise ValueError('Feature history cutoff mismatch')
        truth=_truth(tables['labels'][identity])
        if truth!=_truth(match):raise ValueError('Labels disagree with observed goals')
        if feat.get('core_ready') not in ('True','False'):raise ValueError('Invalid core readiness')
        features.append(feat);labels.append(truth)
        metadata.append(dict(season=route['season'],match_date=route['match_date'],core_ready=feat['core_ready']=='True'))
    index=pd.Index(ids,name='match_id')
    x=select_features(pd.DataFrame(features,index=index),'CSO');meta=pd.DataFrame(metadata,index=index)
    if (meta.core_ready & x[feature_columns('C')].isna().any(axis=1)).any():raise ValueError('Core readiness mismatch')
    return Partition(role,x,pd.DataFrame(labels,index=index),meta)


def load_validation_workflow(folder):
    checked=preflight(folder);folder=Path(folder)
    train=_load_development(folder,'train','CSO',380)
    parts={'train':Partition('train',train.features,train.labels,train.metadata)}
    for role in ('validation_calibration','validation_selection'):parts[role]=_load_subset(folder,checked,role)
    for role,part in parts.items():require_partition(part,role)
    if any(set(parts[a].features.index)&set(parts[b].features.index) for a,b in
           [('train','validation_calibration'),('train','validation_selection'),('validation_calibration','validation_selection')]):
        raise ValueError('Partition overlap')
    if any(_hash(folder/name)!=value for name,value in checked['dataset_hashes'].items()):
        raise ValueError('Dataset changed while loading')
    return parts,{k:v for k,v in checked.items() if k!='routing'}
