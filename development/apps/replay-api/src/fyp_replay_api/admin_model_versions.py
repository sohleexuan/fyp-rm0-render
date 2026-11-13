"""FR42: fixed JSON metadata only. No model, pipeline, inference or training imports."""
import hashlib
import json
import math
from pathlib import Path
import re
import stat

from .admin_data_sources import DATASET, MAX_BYTES, DataSourceService, reject_constant, unique_object, utc

PREFIX = 'reports/increment2-v1/published/'
SELECTION = PREFIX + 'selection_manifest-v1.json'
VALIDATION = PREFIX + 'validation_metrics-v1.json'
READINESS = PREFIX + 'final_test_readiness-v2.json'
FEATURES = 'config/experiments/feature_sets-v1.json'
FILES = {'selection': SELECTION, 'validation': VALIDATION, 'readiness': READINESS, 'feature_configuration': FEATURES}
TASKS = ('wdl', 'goals', 'ou')
METRICS = {
    'wdl': ('log_loss', 'accuracy', 'macro_f1', 'brier'),
    'goals': ('home_mae', 'away_mae', 'home_rmse', 'away_rmse', 'home_poisson_deviance',
              'away_poisson_deviance', 'mean_poisson_deviance', 'joint_nll'),
    'ou': ('log_loss', 'accuracy', 'f1', 'brier', 'roc_auc'),
}
FLAGS = ('selection_frozen', 'selection_review_passed', 'readiness_checks_passed',
         'ready_for_separate_human_authorization', 'final_test_authorized', 'final_test_unopened')
# Business feature names, not values or model results. Never import the feature/model packages.
FEATURE_NAMES = frozenset([f'{side}_{name}' for side in ('home', 'away') for name in
    ('form_ppg_5', 'goals_for_avg_5', 'goals_against_avg_5', 'venue_ppg_5', 'venue_goals_for_avg_5',
     'venue_goals_against_avg_5', 'season_ppg', 'rest_days_epl', 'opponent_strength_avg_5',
     'shots_avg_5', 'shots_on_target_avg_5', 'opponent_adjusted_ppg_5')]
    + ['form_ppg_diff', 'season_ppg_diff', 'rest_days_epl_diff'])


def obj(value):
    return value if isinstance(value, dict) else {}


def number(value):
    return value if type(value) in (int, float) and 0 <= value <= 1_000_000 and math.isfinite(value) else None


def integer(value):
    return value if type(value) is int and 0 <= value <= 10_000_000 else None


def sha(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value) is not None


def columns(value):
    return (isinstance(value, list) and 0 < len(value) <= 64
            and all(isinstance(c, str) and c in FEATURE_NAMES for c in value) and len(set(value)) == len(value))


def provenance(value):
    p = obj(value)
    hashes = obj(p.get('dataset_artifact_hashes'))
    return (p.get('dataset_version') == DATASET and isinstance(p.get('code_commit'), str)
            and re.fullmatch('[a-f0-9]{40}', p['code_commit']) is not None
            and all(sha(hashes.get(k)) for k in ('features.csv', 'labels.csv', 'matches.csv', 'splits.csv'))
            and sha(obj(p.get('frozen_input_hashes')).get(FEATURES)))


def identity(entry, task, manifest):
    """Validate explicit task/role/ID agreement; IDs are read, never chosen or ranked here."""
    if entry.get('task') != task or entry.get('variant') not in ('raw', 'sigmoid'):
        return False
    family, variant, feature = entry.get('family'), entry['variant'], entry.get('feature_set')
    valid_feature = isinstance(feature, str) and feature in ('C', 'CS', 'CO', 'CSO')
    expected, role = None, task
    if family in ('lr', 'rf', 'xgb') and task in ('wdl', 'ou') and valid_feature:
        expected = f'{family}_{task}_{feature}_{variant}'
    elif family == 'poisson' and task == 'goals' and valid_feature and variant == 'raw':
        expected = f'poisson_goals_{feature}_raw'
    elif family == 'mean_goal_poisson' and task == 'goals' and feature is None and variant == 'raw':
        expected = 'mean_goal_poisson_goals_raw'
    elif family == 'derived' and task in ('wdl', 'ou') and valid_feature and variant == 'raw':
        goal = obj(obj(manifest.get('selected_components')).get('goals'))
        if goal.get('family') == 'poisson' and goal.get('feature_set') == feature and identity(goal, 'goals', manifest):
            expected, role = f"{goal['id']}_{task}_derived", 'goals'
    return expected is not None and entry.get('id') == expected and obj(manifest.get('artifact_roles')).get(task) == role


def metric_values(value, task):
    raw = obj(value)
    result = {k: number(raw.get(k)) for k in METRICS[task]}
    for k in ('accuracy', 'macro_f1', 'f1', 'roc_auc'):
        if k in result and result[k] is not None and result[k] > 1:
            result[k] = None
    if task == 'ou' and result['brier'] is not None and result['brier'] > 1:
        result['brier'] = None
    if task == 'wdl' and result['brier'] is not None and result['brier'] > 2:
        result['brier'] = None
    return result


class ModelVersionService(DataSourceService):
    def _metadata(self, relative):
        # HTTP and metadata values never select paths, extensions, or directories.
        if relative not in FILES.values():
            return None, 'invalid', None
        try:
            current = self.root
            for part in (None, *Path(relative).parts):
                if part is not None:
                    current = current / part
                info = current.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                    return None, 'unreadable', None
            if not stat.S_ISREG(info.st_mode):
                return None, 'unreadable', None
            with current.open('rb') as stream:
                body = stream.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                return None, 'invalid', None
            value = json.loads(body.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=reject_constant)
            return (value, 'valid', hashlib.sha256(body).hexdigest()) if isinstance(value, dict) else (None, 'invalid', None)
        except FileNotFoundError:
            return None, 'missing', None
        except OSError:
            return None, 'unreadable', None
        except (ValueError, UnicodeError, RecursionError):
            return None, 'invalid', None

    def status(self):
        loaded = {key: self._metadata(path) for key, path in FILES.items()}
        return self._status(loaded)

    def _status(self, loaded):
        """Validate one captured set; used by both read-only and controlled views."""
        states = {k: v[1] for k, v in loaded.items()}
        manifest, validation, readiness, features = [obj(loaded[k][0]) for k in FILES]
        linked = states['selection'] == 'valid'
        if linked and (manifest.get('schema_version') != 'validation-selection-v1'
                       or obj(manifest.get('provenance')).get('dataset_version') not in (None, DATASET)):
            states['selection'], linked = 'invalid', False
        if linked and not provenance(manifest.get('provenance')):
            states['selection'], linked = 'incomplete', False
        p = obj(manifest.get('provenance'))
        if states['feature_configuration'] == 'valid':
            if not linked:
                states['feature_configuration'] = 'not_linked'
            elif (features.get('version') != 'feature-sets-v1'
                  or obj(p.get('frozen_input_hashes')).get(FEATURES) != loaded['feature_configuration'][2]):
                states['feature_configuration'] = 'invalid'
        if states['validation'] == 'valid':
            vp = obj(validation.get('provenance'))
            if not linked:
                states['validation'] = 'not_linked'
            elif (validation.get('scope') != 'validation_selection' or not provenance(vp)
                  or any(vp.get(k) != p.get(k) for k in ('dataset_version', 'code_commit', 'dataset_artifact_hashes', 'frozen_input_hashes'))):
                states['validation'] = 'invalid'
        components = obj(manifest.get('selected_components')) if linked else {}
        ids = {task: obj(components.get(task)).get('id') if identity(obj(components.get(task)), task, manifest) else None for task in TASKS}
        if states['readiness'] == 'valid':
            if not linked:
                states['readiness'] = 'not_linked'
            elif (readiness.get('schema_version') != 'final-test-readiness-v2'
                  or readiness.get('selection_manifest_sha256') != loaded['selection'][2]
                  or any(ids[t] is None for t in TASKS) or readiness.get('selected_components') != ids
                  or not all(sha(obj(manifest.get('artifact_hashes')).get(t)) for t in TASKS)
                  or readiness.get('artifact_hashes') != manifest.get('artifact_hashes')):
                states['readiness'] = 'invalid'
        records = []
        for task in TASKS:
            entry = obj(components.get(task))
            valid_id = ids[task] is not None
            state = states['selection'] if not linked else 'missing' if not entry else 'invalid' if not valid_id else 'valid'
            record = {'task': task, 'metadata_state': state, 'model_id': ids[task], 'model_version': None,
                'record_version': 'validation-selection-v1' if linked else None,
                'dataset_version': DATASET if linked else None, 'family': entry.get('family') if valid_id else None,
                'variant': entry.get('variant') if valid_id else None,
                'feature_set': entry.get('feature_set') if valid_id else None,
                'feature_count': integer(entry.get('feature_count')) if valid_id else None,
                'feature_configuration_version': None, 'feature_columns': [],
                'selection_state': 'selected' if valid_id and manifest.get('validation_selection_completed') is True else 'unknown',
                'component_status': entry.get('status') if valid_id and entry.get('status') in ('ok', 'unavailable') else None,
                'validation_state': states['validation'] if states['validation'] != 'valid' else 'not_linked',
                'validation_rows': None, 'validation_metrics': dict.fromkeys(METRICS[task]),
                'prediction_availability': 'not_verified'}
            if valid_id:
                role = obj(manifest.get('artifact_roles')).get(task)
                cols = obj(manifest.get('feature_columns')).get(role)
                expected = obj(features.get('feature_sets')).get(entry.get('feature_set'))
                if (states['feature_configuration'] == 'valid' and columns(cols) and cols == expected
                        and record['feature_count'] == len(cols)):
                    record.update(feature_configuration_version='feature-sets-v1', feature_columns=cols)
                elif entry.get('family') != 'mean_goal_poisson':
                    record['metadata_state'] = 'incomplete'
                if record['component_status'] is None:
                    record['metadata_state'] = 'incomplete'
                if states['validation'] == 'valid':
                    candidates = validation.get('candidates')
                    matches = ([c for c in candidates if isinstance(c, dict) and c.get('id') == ids[task]]
                               if isinstance(candidates, list) and len(candidates) <= 128 else [])
                    selected = obj(obj(validation.get('selection')).get(task))
                    rows = integer(validation.get('evaluation_rows'))
                    if (len(matches) == 1 and selected.get('id') == ids[task] and rows is not None and rows > 0
                            and rows == obj(obj(manifest.get('partitions')).get('selection')).get('rows')
                            and all(matches[0].get(k) == entry.get(k) for k in ('task', 'family', 'variant', 'feature_set', 'feature_count'))
                            and obj(matches[0].get('metrics')) == obj(entry.get('metrics'))):
                        values = metric_values(matches[0].get('metrics'), task)
                        record.update(validation_state='incomplete' if None in values.values() else 'valid',
                                      validation_rows=rows, validation_metrics=values)
                    else:
                        record['validation_state'] = 'invalid'
            records.append(record)
        flags = {k: readiness.get(k) if states['readiness'] == 'valid' and type(readiness.get(k)) is bool else None for k in FLAGS}
        return {'schema_version': 'admin-model-versions-v1', 'metadata': states, 'records': records,
            'manifest_status': manifest.get('status') if linked and manifest.get('status') == 'review_pending' else None,
            'readiness_state': readiness.get('readiness_state') if states['readiness'] == 'valid' and readiness.get('readiness_state') == 'security_review_pending' else None,
            'readiness_flags': flags,
            'recorded_at_utc': {k: utc(obj(v[0]).get('created_at_utc')) if linked and states[k] in ('valid', 'incomplete') else None for k, v in loaded.items()},
            'trained_at_utc': None, 'published_at_utc': None,
            'metric_stage': 'validation_selection', 'development_metrics': 'not_included', 'final_test_metrics': 'not_read'}
