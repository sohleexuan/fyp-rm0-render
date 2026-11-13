"""ID-routed loading: excluded outcome payloads are never typed or retained.

Mixed-season CSV bytes necessarily pass through the CSV parser and checksum
reader. Only ID envelopes are checked for excluded rows; labels are not exposed.
Errors intentionally do not echo row contents or excluded identities.
"""

import csv
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import pandas as pd

from .features import select_features, feature_columns
from .splits import require_development, validate_split_row, TRAIN_SEASONS


@dataclass
class DevelopmentData:
    metadata: pd.DataFrame
    features: pd.DataFrame
    labels: pd.DataFrame
    artifact_hashes: dict


def _rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or 'match_id' not in reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError('Invalid artifact header')
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError('Malformed artifact row')
            yield row


def _hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''): digest.update(chunk)
    return digest.hexdigest()


def _truth(row):
    try:
        h,a = row['home_goals'],row['away_goals']
        if not h.isascii() or not a.isascii() or not h.isdigit() or not a.isdigit(): raise ValueError
        h,a = int(h),int(a)
        result = 'H' if h>a else 'A' if h<a else 'D'
        if row['result'] != result: raise ValueError
        over = int(h+a >= 3)
        if 'over_2_5' in row and row['over_2_5'] != str(over): raise ValueError
        return dict(home_goals=h,away_goals=a,result=result,over_2_5=over)
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ValueError('Invalid development labels or inconsistent goal/result labels') from None


def load_development(folder, scope='train', feature_set='C', expected_per_season=None):
    require_development(scope)  # Must be before any filesystem access.
    if feature_set != 'C':
        raise ValueError('Only core development baselines are permitted in this checkpoint')
    return _load_development(folder, scope, feature_set, expected_per_season)


def _load_development(folder, scope='train', feature_set='C', expected_per_season=None):
    """Shared guarded loader; callers authorise their checkpoint's feature sets."""
    require_development(scope)
    feature_columns(feature_set)  # Reject unknown sets before opening datasets.
    folder = Path(folder)
    names = ('matches','features','labels','splits')
    hashes = json.loads((folder/'artifact_hashes.json').read_text(encoding='utf-8'))
    observed_hashes = {}
    for name in names:
        file = name+'.csv'
        observed_hashes[file] = _hash(folder/file)
        if hashes.get(file) != observed_hashes[file]:
            raise ValueError('Artifact checksum mismatch')
    split_rows = {}
    for row in _rows(folder/'splits.csv'):
        identity = row['match_id']
        if not identity or identity in split_rows: raise ValueError('Duplicate or empty split ID')
        validate_split_row(row)
        split_rows[identity] = row
    all_ids = set(split_rows)
    allowed = {i for i,r in split_rows.items() if r['split']=='train'}
    if not allowed: raise ValueError('Empty development partition')
    retained = {}
    for name in names[:3]:
        seen, selected = set(), {}
        for row in _rows(folder/(name+'.csv')):
            identity = row['match_id']
            if not identity or identity in seen: raise ValueError('Duplicate or empty artifact ID')
            if identity not in all_ids: raise ValueError('Unexpected artifact ID')
            seen.add(identity)
            if identity in allowed: selected[identity] = row
        if seen != all_ids: raise ValueError('Missing artifact IDs')
        retained[name] = selected
    ordered = sorted(allowed, key=lambda i:(split_rows[i]['match_date'],i))
    metadata, truths, feature_rows = [], [], []
    for identity in ordered:
        split = split_rows[identity]
        match = retained['matches'][identity]
        feature = retained['features'][identity]
        for row in (match,feature):
            if any(row.get(c)!=split[c] for c in ('season','match_date')):
                raise ValueError('Development metadata alignment mismatch')
        for side in ('home','away'):
            key=side+'_team_id'
            if key in match and feature.get(key)!=match[key]: raise ValueError('Team metadata mismatch')
            prior=feature.get(side+'_max_history_date','')
            if prior and prior >= split['match_date']: raise ValueError('Prior-date feature violation')
        truth = _truth(retained['labels'][identity])
        if truth != _truth(match): raise ValueError('Match/label alignment mismatch')
        ready=feature.get('core_ready')
        if ready not in ('True','False'): raise ValueError('Invalid readiness metadata')
        metadata.append(dict(match_id=identity,season=split['season'],match_date=split['match_date'],core_ready=ready=='True'))
        truths.append(truth)
        feature_rows.append(feature)
    meta = pd.DataFrame(metadata).set_index('match_id')
    if set(meta.season)!=set(TRAIN_SEASONS): raise ValueError('Missing development seasons')
    if expected_per_season is not None and not (meta.groupby('season').size()==expected_per_season).all():
        raise ValueError('Unexpected development season row counts')
    features = select_features(pd.DataFrame(feature_rows,index=meta.index),feature_set)
    if (meta.core_ready & features[feature_columns('C')].isna().any(axis=1)).any():
        raise ValueError('Inconsistent readiness and core missingness')
    labels = pd.DataFrame(truths,index=meta.index)
    return DevelopmentData(meta,features,labels,observed_hashes)
