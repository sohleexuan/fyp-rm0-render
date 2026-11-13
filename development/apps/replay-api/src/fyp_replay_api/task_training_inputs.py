"""One four-CSV prefix capture, two exact task exports. No science imports."""
from collections import Counter
from copy import deepcopy
from datetime import date
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
from .controlled_models import canonical, digest, sha
from .schemas import CORE_FEATURES, SHOT_FEATURES
from .wdl_history import POLICY, validate_history, history_digest
from .wdl_pilot_inputs import HEADERS, CORE, TRAIN_SEASONS, read_prefix, safe, integer, number
from . import task_training_policy as policy

FILES = {'ou': {'train': 'train.json', 'validation_calibration': 'calibration.json',
                'validation_selection': 'validation-selection.json', 'lineage': 'lineage.json'},
         'goals': {'train': 'train.json', 'validation_selection': 'validation-selection.json', 'lineage': 'lineage.json'}}


def build_exports(specs, source, target, grants, *, enabled=False):
    """Trusted filesystem seam for authored tests; public entry uses fixed paths."""
    if enabled is not True:
        raise ValueError('TASK_TRAINING_EXPORT_DISABLED')
    from .ou_training_contract import require_ou_spec, validate_subsets as validate_ou
    from .poisson_training_contract import require_poisson_spec, validate_subsets as validate_goals
    if set(specs) != {'ou', 'goals'} or set(grants) != set(specs):
        raise ValueError('TASK_TRAINING_EXPORT_SCOPE_INVALID')
    require_ou_spec(specs['ou']); require_poisson_spec(specs['goals'])
    for task, spec in specs.items():
        grant = grants[task]
        if (spec['dataset_snapshot_id'] != 'increment1-v1' or spec['feature_names'] != list(CORE_FEATURES+(SHOT_FEATURES if task == 'goals' else ()))
            or digest(grant.get('scope')) != digest(policy.scope(task))
            or any(not isinstance(grant.get(k), str) or not grant[k].strip() for k in ('authorization_id', 'authorized_identity'))
            or not sha(grant.get('source_qualification_sha256'))):
            raise ValueError('TASK_TRAINING_EXPORT_SCOPE_INVALID')
    if any(specs['ou'][k] != specs['goals'][k] for k in ('parent_dataset_hashes', 'feature_configuration_sha256', 'split_source_sha256')):
        raise ValueError('TASK_TRAINING_EXPORT_SOURCE_CONFLICT')
    target = safe(target)
    if target.exists():
        raise ValueError('TASK_TRAINING_EXPORT_EXISTS')
    tables = {}; captures = {}
    for name, header in HEADERS.items():
        tables[name], captures[name] = read_prefix(Path(source)/name, header)
    parts = {'ou': {'train': [], 'validation_calibration': [], 'validation_selection': []},
             'goals': {'train': [], 'validation_selection': []}}
    seen = set(); seasons = Counter(); roles = Counter(); previous = None
    prior = {}; pending = []; current_day = None; cs = list(CORE_FEATURES+SHOT_FEATURES)
    for split, features, match, label in zip(*(tables[n] for n in HEADERS), strict=True):
        mid = split['match_id']; season = split['season']; day = split['match_date']; parsed = date.fromisoformat(day)
        if (not mid or mid.strip() != mid or len(mid) > 200 or mid in seen or season not in [*TRAIN_SEASONS, '2023/24']
            or parsed.isoformat() != day or not date(int(season[:4]), 7, 1) <= parsed <= date(int(season[:4])+1, 8, 31)):
            raise ValueError('TASK_TRAINING_EXPORT_MEMBERSHIP_INVALID')
        key = (season, day, mid)
        if previous is not None and key <= previous:
            raise ValueError('TASK_TRAINING_EXPORT_ORDER_INVALID')
        if (any(r['match_id'] != mid for r in (features, match, label))
            or any(r[k] != split[k] for r in (features, match) for k in ('season', 'match_date'))):
            raise ValueError('TASK_TRAINING_EXPORT_ALIGNMENT_INVALID')
        if (match['competition_id'] != 'EPL' or match['home_team_id'] == match['away_team_id']
            or any(not match[k] or match[k] != features[k] for k in ('home_team_id', 'away_team_id'))):
            raise ValueError('TASK_TRAINING_EXPORT_TEAM_INVALID')
        if split['split'] != ('train' if season in TRAIN_SEASONS else 'validation'):
            raise ValueError('TASK_TRAINING_EXPORT_SPLIT_INVALID')
        if (features['feature_as_of'] != day+' start-of-date; source calendar'
            or features['availability_basis'] != 'reconstructed_prior_date_not_publication_verified'):
            raise ValueError('TASK_TRAINING_EXPORT_HISTORY_UNKNOWN')
        if current_day != (season, day):
            for team, last in pending:
                count, _ = prior.get(team, (0, None)); prior[team] = (count+1, last)
            pending = []; current_day = (season, day)
        h, a = integer(label['home_goals']), integer(label['away_goals'])
        outcome = 'H' if h > a else 'A' if h < a else 'D'
        over = integer(label['over_2_5'])
        if (label['result'] != outcome or over != int(h+a >= 3)
            or any(match[k] != label[k] for k in ('home_goals', 'away_goals', 'result'))):
            raise ValueError('TASK_TRAINING_EXPORT_LABEL_INVALID')
        history = {}
        for side in ('home', 'away'):
            count = integer(features[side+'_season_history_count']); last = features[side+'_max_history_date'] or None
            team = (season, match[side+'_team_id'])
            if (count, last) != prior.get(team, (0, None)):
                raise ValueError('TASK_TRAINING_EXPORT_HISTORY_UNKNOWN')
            general = integer(features[side+'_general_history_count'])
            venue = integer(features[side+'_venue_history_count']); opposed = integer(features[side+'_opponent_history_count'])
            if general != min(count, 5) or not 0 <= venue <= general or not 0 <= opposed <= general:
                raise ValueError('TASK_TRAINING_EXPORT_HISTORY_UNKNOWN')
            if (venue == 0 and any(features[side+'_'+n] != '' for n in CORE[3:6])
                or opposed == 0 and features[side+'_opponent_strength_avg_5'] != ''):
                raise ValueError('TASK_TRAINING_EXPORT_HISTORY_UNKNOWN')
            history[side] = dict(season_history_count=count, last_history_date=last); pending.append((team, day))
        dates = [v['last_history_date'] for v in history.values() if v['last_history_date'] is not None]
        base = dict(match_id=mid, season=season, match_date=day, history=history,
                    max_history_date=max(dates) if dates else None)
        values = {name: number(features[name]) for name in cs}
        validate_history({**base, 'values': [values[n] for n in cs]}, cs)
        role = 'train' if season in TRAIN_SEASONS else 'validation_selection' if day >= '2024-01-01' else 'validation_calibration'
        parts['ou'][role].append({**deepcopy(base), 'over_2_5': over, 'values': [values[n] for n in CORE_FEATURES]})
        if role != 'validation_calibration':
            parts['goals'][role].append({**deepcopy(base), 'home_goals': h, 'away_goals': a, 'values': [values[n] for n in cs]})
        seen.add(mid); seasons[season] += 1; roles[role] += 1; previous = key
    if (seasons != dict.fromkeys([*TRAIN_SEASONS, '2023/24'], 380)
        or roles != {'train': 3040, 'validation_calibration': 196, 'validation_selection': 184}):
        raise ValueError('TASK_TRAINING_EXPORT_COUNTS_INVALID')
    bodies = {}; manifests = {}
    for task, spec in specs.items():
        spec.update(subset_schema_version=task+'-training-subset-v2', history_policy=POLICY, input_hashes={})
        task_bodies = {}; associations = {}; grant = grants[task]
        for role, rows in parts[task].items():
            raw = canonical(dict(schema_version=spec['subset_schema_version'], role=role, feature_names=spec['feature_names'],
                rows=rows, **(dict(target_columns=['home_goals', 'away_goals']) if task == 'goals' else {})))
            task_bodies[role] = raw; spec['input_hashes'][role] = hashlib.sha256(raw).hexdigest()
            associations[role] = dict(sha256=spec['input_hashes'][role], rows=len(rows),
                roster_sha256=digest([[r['match_id'], r['season'], r['match_date']] for r in rows]), history_sha256=history_digest(rows))
        task_bodies['lineage'] = canonical(dict(schema_version=task+'-subset-lineage-v2', dataset_snapshot_id=spec['dataset_snapshot_id'],
            parent_dataset_hashes=spec['parent_dataset_hashes'], feature_configuration_sha256=spec['feature_configuration_sha256'],
            split_source_sha256=spec['split_source_sha256'], history_policy=POLICY, partitions=associations, capture=captures,
            input_authorization_id=grant['authorization_id'], authorized_identity=grant['authorized_identity'],
            source_qualification_sha256=grant['source_qualification_sha256'],
            provenance_limit='Captured aligned prefix only; whole-file hashes and original publication/membership not independently verified.',
            **(dict(calibration_sha256=spec['calibration_sha256']) if task == 'ou' else dict(target_columns=['home_goals', 'away_goals']))))
        spec['input_hashes']['lineage'] = hashlib.sha256(task_bodies['lineage']).hexdigest()
        # The export grant precedes hashes; it cannot authorize training until
        # the exact final hashes and manifest receive their separate input pin.
        (validate_ou if task == 'ou' else validate_goals)(spec, task_bodies, export_grant=grant)
        manifests[task] = dict(schema_version='fr43-task-export-v1', task=task, input_hashes=deepcopy(spec['input_hashes']),
            history_policy=POLICY, capture=captures, qualification='not_model_qualification')
        bodies[task] = task_bodies
    target.parent.mkdir(parents=True, exist_ok=True); lock = target.with_name(target.name+'.lock'); fd = None; temporary = None
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        if target.exists():
            raise ValueError('TASK_TRAINING_EXPORT_EXISTS')
        temporary = Path(tempfile.mkdtemp(prefix='fr43-task-export-', dir=target.parent))
        for task, task_bodies in bodies.items():
            (temporary/task).mkdir()
            for role, name in FILES[task].items():
                (temporary/task/name).write_bytes(task_bodies[role])
            (temporary/task/'export-manifest.json').write_bytes(canonical(manifests[task]))
        (temporary/'capture-manifest.json').write_bytes(canonical(dict(schema_version='fr43-two-task-capture-v1', capture=captures,
            manifests={task: hashlib.sha256(canonical(m)).hexdigest() for task, m in manifests.items()})))
        os.rename(temporary, target); temporary = None
    finally:
        if temporary is not None:
            if temporary.parent != target.parent or not temporary.name.startswith('fr43-task-export-'):
                raise ValueError('TASK_TRAINING_EXPORT_CLEANUP_SCOPE_INVALID')
            shutil.rmtree(temporary)
        if fd is not None:
            os.close(fd); lock.unlink()
    return manifests


def export_inputs():
    if policy.EXPORT_ENABLED is not True:
        raise ValueError('TASK_TRAINING_EXPORT_DISABLED')
    plans = {task: policy.template(task) for task in ('ou', 'goals')}
    grants = {task: policy.input_grant(task) for task in plans}
    return build_exports({t: p.spec for t, p in plans.items()}, policy.SOURCE_ROOT, policy.PILOT_ROOT/'inputs', grants, enabled=True)
