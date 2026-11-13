"""Only the frozen configured numerical feature sets may enter preprocessing."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from epl_pipeline.features import CORE_COLUMNS

ROOT = Path(__file__).resolve().parents[2]
FEATURE_SPEC = ROOT / 'config/experiments/feature_sets-v1.json'


def feature_columns(feature_set='C'):
    spec = json.loads(FEATURE_SPEC.read_text(encoding='utf-8'))
    shots = ['home_shots_avg_5','away_shots_avg_5','home_shots_on_target_avg_5','away_shots_on_target_avg_5']
    opponent = ['home_opponent_adjusted_ppg_5','away_opponent_adjusted_ppg_5']
    expected = {'C': CORE_COLUMNS, 'CS': CORE_COLUMNS+shots,
                'CO': CORE_COLUMNS+opponent, 'CSO': CORE_COLUMNS+shots+opponent}
    if feature_set not in expected or spec['feature_sets'] != expected:
        raise ValueError('Unknown or changed frozen feature allowlist')
    columns = list(expected[feature_set])
    if spec['transformed_columns'][feature_set] != columns+[c+'__missing' for c in columns]:
        raise ValueError('Changed transformed feature order')
    return columns


def select_features(frame, feature_set='C'):
    columns = feature_columns(feature_set)
    if not frame.columns.is_unique or not set(columns) <= set(frame.columns):
        raise ValueError('Missing or duplicate required feature columns')
    try:
        selected = frame.loc[:,columns].replace('', np.nan).apply(pd.to_numeric, errors='raise').astype(float)
    except (ValueError, TypeError):
        raise ValueError('Invalid numeric feature input') from None
    if np.isinf(selected.to_numpy()).any():
        raise ValueError('Infinite feature input')
    return selected
