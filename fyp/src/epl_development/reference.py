"""Pinned historical arithmetic and unchanged research inference, offline only."""
import ast
import csv
from dataclasses import dataclass
from datetime import date
import hashlib
import io
import json
from pathlib import Path

import numpy as np
import pandas as pd

from epl_models.features import feature_columns
from epl_models.splits import validate_split_row
from epl_prediction.contracts import MatchIdentity, match_identity
from epl_prediction.development import HistoricalFeatureCase
from epl_pipeline.cleaning import clean_season, normal_name

REFERENCE_SHA256 = 'd14f9a884a15c8c252e9099dde3e415fa2e5a873a235554cbff2445394307494'
REFERENCE_COMMIT = '3d64d116a7e69c4fa342e35a263cc7271824aac7'
CONFIG = {'window':5,'readiness':{'general_min':5,'venue_min':3,'opponent_min':1}}
COUNTS = {'validation_calibration':196,'validation_selection':184}
ROSTER_HASHES = {
    'validation_calibration':'bf369718c0d7c4631a2d5392f1674fc44428ca87f56d10b75429c7c0b81c43cb',
    'validation_selection':'2e7ee0fc24f1f475aaec7670c8ebfc1f367286eaaba4479dd52ca71e17c22d8f'}


def id_digest(ids):
    return hashlib.sha256((json.dumps(ids,ensure_ascii=False,separators=(',',':'))+'\n').encode()).hexdigest()


def verify_reference():
    raw=Path(__file__).with_name('reference_features_v1.py').read_bytes()
    if len(raw)!=6018 or hashlib.sha256(raw).hexdigest()!=REFERENCE_SHA256:
        raise ValueError('HISTORICAL_REFERENCE_DIGEST_MISMATCH')
    tree=ast.parse(raw)
    imports={n.module for n in ast.walk(tree) if isinstance(n,ast.ImportFrom)}
    if imports!={'collections','datetime','itertools'} or any(isinstance(n,ast.Import) for n in ast.walk(tree)):
        raise ValueError('HISTORICAL_REFERENCE_DEPENDENCY_MISMATCH')
    return dict(commit=REFERENCE_COMMIT,sha256=REFERENCE_SHA256,dependencies=sorted(imports))


def _role(day):
    return 'validation_calibration' if day<'2024-01-01' else 'validation_selection'


def validate_routing(raw, *, frozen=False):
    rows=list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
    required={'match_id','season','match_date','split','split_status'}
    routes={}
    all_ids=set()
    counts={'train':0,'test':0,**dict.fromkeys(COUNTS,0)}
    for row in rows:
        if set(row)!=required or not row['match_id'] or row['match_id'] in all_ids:
            raise ValueError('ROUTING_SCHEMA_OR_ID_MISMATCH')
        all_ids.add(row['match_id'])
        validate_split_row(row)
        if row['split']=='validation':
            role=_role(row['match_date'])
            routes[row['match_id']]={**row,'partition':role}
        else:
            role=row['split']
        counts[role]+=1
    if any(counts[k]!=n for k,n in COUNTS.items()):
        raise ValueError('ROUTING_COUNT_MISMATCH')
    if frozen and (counts['train']!=3040 or counts['test']!=760):
        raise ValueError('ROUTING_COUNT_MISMATCH')
    for role in COUNTS:
        ids=[r['match_id'] for r in sorted(routes.values(),key=lambda r:(r['match_date'],r['match_id']))
             if r['partition']==role]
        if frozen and id_digest(ids)!=ROSTER_HASHES[role]:
            raise ValueError('ROUTING_ROSTER_MISMATCH')
    return routes


def _validate_matches(matches):
    if type(matches) is not list or not matches:
        raise ValueError('EMPTY_DEVELOPMENT_MATCHES')
    seen=set()
    for m in matches:
        if m['season']!='2023/24':
            raise ValueError('DEVELOPMENT_SEASON_ONLY')
        validate_split_row(dict(season=m['season'],match_date=m['match_date'],split='validation'))
        identity=match_identity(m['season'],m['home_team_id'],m['away_team_id'])
        if m['match_id']!=identity or identity in seen:
            raise ValueError('MATCH_ID_MISMATCH')
        seen.add(identity)
        h,a=m['home_goals'],m['away_goals']
        if type(h) is not int or type(a) is not int or min(h,a)<0:
            raise ValueError('INVALID_GOALS')
        result='H' if h>a else 'A' if h<a else 'D'
        if m['result']!=result:
            raise ValueError('LABEL_ORIENTATION_MISMATCH')
        for side in ('home','away'):
            shots,target=m[side+'_shots'],m[side+'_shots_on_target']
            if any(v is not None and (type(v) not in (int,float) or not np.isfinite(v) or v<0)
                   for v in (shots,target)) or shots is not None and target is not None and target>shots:
                raise ValueError('INVALID_SHOTS')
    return sorted(matches,key=lambda m:(m['match_date'],m['match_id']))


def case_manifest(matches, *, frozen=False):
    ordered=_validate_matches(matches)
    rows={role:[m['match_id'] for m in ordered if _role(m['match_date'])==role] for role in COUNTS}
    counts={role:len(ids) for role,ids in rows.items()}
    if counts!=COUNTS:
        raise ValueError('DEVELOPMENT_PARTITION_COUNT_MISMATCH')
    digests={k:id_digest(v) for k,v in rows.items()}
    if frozen and digests!=ROSTER_HASHES:
        raise ValueError('FROZEN_CASE_ROSTER_MISMATCH')
    return dict(schema_version='stage1c-case-manifest-v1', selection_rule='all_ordered_by_date_then_id',
                counts=counts, ids=rows, ordered_id_sha256=digests, final_test_authorized=False)


def clean_capture(season_bytes, source, aliases_bytes, routes):
    aliases={}
    for row in csv.DictReader(io.StringIO(aliases_bytes.decode('utf-8-sig'))):
        key=normal_name(row['source_name'])
        value=(row['team_id'],row['canonical_name'])
        if not key or not value[0] or key in aliases and aliases[key]!=value:
            raise ValueError('ALIAS_MISMATCH')
        aliases[key]=value
    if source['season']!='2023/24' or source['filename']!='E0_2324.csv':
        raise ValueError('DEVELOPMENT_SEASON_ONLY')
    if hashlib.sha256(season_bytes).hexdigest()!=source['sha256']:
        raise ValueError('SEASON_DIGEST_MISMATCH')
    raw=list(csv.DictReader(io.StringIO(season_bytes.decode('utf-8-sig'))))
    accepted,quarantine,duplicates,warnings,counts=clean_season(raw,source,aliases)
    if len(accepted)!=380 or quarantine or duplicates:
        raise ValueError('CLEANING_COUNT_MISMATCH')
    for row in accepted:
        route=routes.get(row['match_id'])
        if route is None or any(row[k]!=route[k] for k in ('season','match_date')):
            raise ValueError('CLEANING_ROSTER_MISMATCH')
    if {m['match_id'] for m in accepted}!=set(routes):
        raise ValueError('CLEANING_ROSTER_MISMATCH')
    return accepted,dict(counts=counts,warnings=warnings)


def historical_features(matches):
    ordered=_validate_matches(matches)
    verify_reference()  # Verify the exact independent source before its first import.
    from .reference_features_v1 import build_features
    return build_features(ordered,CONFIG)


def _case(row,digest):
    from .reference_features_v1 import CORE_COLUMNS,EXPERIMENTAL_COLUMNS
    names=tuple(CORE_COLUMNS+EXPERIMENTAL_COLUMNS)
    return HistoricalFeatureCase(MatchIdentity('EPL',row['season'],row['home_team_id'],row['away_team_id']),
        date.fromisoformat(row['match_date']),_role(row['match_date']),names,
        tuple(row[c] for c in names),digest)


@dataclass
class Reconstruction:
    matches: list
    reference_features: list
    application_features: list
    labels: list
    reference_cases: tuple
    application_cases: tuple
    case_manifest: dict


def reconstruct(matches, source_digest, *, frozen=False):
    ordered=_validate_matches(matches)
    cases=case_manifest(ordered,frozen=frozen)
    features,labels=historical_features(ordered)
    # This is intentionally a different computation from the pinned reference.
    from epl_pipeline.features import feature_for_fixture
    application=[]
    for m in ordered:
        target={k:m[k] for k in ('match_id','season','match_date','home_team_id','away_team_id')}
        prior=[r for r in ordered if r['match_date']<m['match_date']]
        application.append(feature_for_fixture(target,prior,CONFIG))
    return Reconstruction(ordered,features,application,labels,
        tuple(_case(r,source_digest) for r in features),tuple(_case(r,source_digest) for r in application),cases)


def selection_partition(data):
    from epl_models.validation_data import Partition,require_partition
    ids=data.case_manifest['ids']['validation_selection']
    features={r['match_id']:r for r in data.reference_features}
    truths={r['match_id']:r for r in data.labels}
    index=pd.Index(ids,name='match_id')
    x=pd.DataFrame([[features[i][c] for c in feature_columns('CSO')] for i in ids],
                   index=index,columns=feature_columns('CSO'),dtype=float)
    y=pd.DataFrame([{k:truths[i][k] for k in ('home_goals','away_goals','result','over_2_5')}
                   for i in ids],index=index)
    meta=pd.DataFrame([{k:features[i][k] for k in ('season','match_date','core_ready')} for i in ids],index=index)
    partition=Partition('validation_selection',x,y,meta)
    require_partition(partition,'validation_selection')
    return partition


def inference_reference(acquired, partition):
    acquired.check()
    from epl_models.validation import artifact_prediction
    from epl_models.candidates import probability_frame
    result={role:artifact_prediction(artifact,partition) for role,artifact in acquired.reference_artifacts.items()}
    x=partition.features[feature_columns('C')]
    base=acquired.reference_artifacts['ou']['base_pipeline']
    result['ou_base']=probability_frame(base,x,'ou')
    result['ou_scores']=pd.Series(base.decision_function(x),index=x.index)
    acquired.check()
    return result


def reference_single(artifact, x, role):
    """Direct single-row research interfaces; no weakening of require_partition."""
    from epl_models.candidates import probability_frame
    if role!='goals':
        return probability_frame(artifact['model'],x,role).to_numpy()[0]
    return np.array([artifact['models'][side].predict(x)[0] for side in ('home_goals','away_goals')])


def verify_reload(acquired, partition):
    """Same batch through independent loads; distinct from adapter tolerances."""
    acquired.check()
    from epl_models.validation import artifact_prediction
    for role in ('wdl','ou','goals'):
        reference=artifact_prediction(acquired.reference_artifacts[role],partition)
        other=artifact_prediction(acquired._application_artifacts[role],partition)
        pd.testing.assert_frame_equal(reference,other,check_exact=True)
    acquired.check()
    return dict(rows=len(partition.features),exact=True,final_test_authorized=False)
