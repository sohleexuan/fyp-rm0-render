"""Saved-prediction SHAP wire checks. No numerical imports or current-version lookup."""
from datetime import date, datetime
import json
import math
from uuid import UUID

from .controlled_models import digest, sha, verify_pin
from .execution_processing import LOCAL_STRICT_RECORD, validate_local_strict_record

TASKS = ('wdl', 'ou', 'goals')
ATOL = 1e-10
PROBABILITY_ATOL = 1e-6
SCALES = {'wdl': 'dimensionless_multinomial_class_score',
          'ou': 'calibrated_over_versus_under_log_odds', 'goals': 'log_expected_goals'}
LABELS = {'wdl': ['H', 'D', 'A'], 'ou': ['Under', 'Over'], 'goals': ['home_goals', 'away_goals']}


class Unavailable(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(value, code):
    if not value:
        raise Unavailable(code)


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def instant(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(parsed.utcoffset() is not None, 'EXPLANATION_TIME_INVALID')
    return parsed


def strict_json(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            require(key not in value, 'EVIDENCE_DUPLICATE_KEY')
            value[key] = item
        return value
    def reject(_):
        raise Unavailable('EVIDENCE_NONFINITE')
    value = json.loads(raw, object_pairs_hook=pairs, parse_constant=reject)
    # Also reject overflowing finite-looking JSON exponents.
    def walk(item):
        if isinstance(item, float):
            require(math.isfinite(item), 'EVIDENCE_NONFINITE')
        elif isinstance(item, dict):
            for child in item.values():
                walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)
    walk(value)
    return value


def version_scope(task, version):
    content = version['content']
    bound = content['binding']
    return dict(task=task, version_id=version['version_id'], version_content_sha256=version['content_sha256'],
                model_version_id=bound['model_version_id'], configuration_sha256=bound['configuration_sha256'],
                artifact_sha256=bound['pipelines'][0]['artifact']['sha256'],
                probability_processing=content['probability_processing'])


def record_binding(record, task, background_sha256):
    require(task in TASKS and sha(background_sha256), 'EXPLANATION_TASK_INVALID')
    doc = record['document']
    require(str(UUID(record['record_id'])) == record['record_id'] and
            str(UUID(record['execution_id'])) == record['execution_id'], 'SAVED_RECORD_BINDING_MISMATCH')
    require(digest(doc) == record['content_sha256'] and
            record['execution_id'] == doc['execution_id'] == doc['preview']['execution_id'] and
            record['provider_match_id'] == doc['fixture']['provider_match_id'] == doc['preview']['provider_match_id'],
            'SAVED_RECORD_BINDING_MISMATCH')
    pin = doc.get('version_association')
    require(pin is not None, 'SAVED_VERSION_BINDING_MISSING')
    verify_pin(pin)
    version = pin['tasks'][task]
    scope = version_scope(task, version)
    model, output = doc['models'][task], doc['preview']['tasks'][task]
    strict = doc['evidence_kind'] == LOCAL_STRICT_RECORD
    require((strict or doc['evidence_kind'] in ('selected_model_execution', 'synthetic_test')) and
            model['artifact_evidence'] == 'authenticated_at_execution' and
            model['artifact_sha256'] == scope['artifact_sha256'] and
            model['model_id'] == output['model_id'] == version['content']['binding']['configuration_id'] and
            model['processing'] == output['processing'] == scope['probability_processing'] and
            model['source'] == version['content']['output_source'] and output['status'] == 'computed',
            'SAVED_MODEL_BINDING_MISMATCH')
    data = doc['input']
    names, values = data['feature_names'], data['feature_values']
    require(len(names) == len(values) == 27 and len(set(names)) == len(names) and
            all(isinstance(n, str) and n for n in names) and
            all(v is None or finite(v) for v in values) and
            data['missing_features'] == [n for n, v in zip(names, values, strict=True) if v is None] and
            sha(data['feature_snapshot_sha256']) and sha(data['revision']) and
            data['configuration_version'] == version['content']['feature_configuration']['input_configuration_version'] and
            set(version['content']['feature_configuration']['raw_features']) <= set(names),
            'SAVED_INPUT_INCOMPATIBLE')
    if strict or LOCAL_STRICT_RECORD in doc:
        # Apply the same checks to the DB document, the worker's copy and a retained
        # explanation read. The saved document digest seals these fields together.
        require(strict and doc['preview'].get('fixture') == doc['fixture'], 'SAVED_RECORD_BINDING_MISMATCH')
        try:
            validate_local_strict_record(doc)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise Unavailable('SAVED_RECORD_BINDING_MISMATCH') from None
    require(instant(record['saved_at_utc']) >= instant(doc['preview']['completed_at_utc']), 'EXPLANATION_TIME_INVALID')
    return dict(**scope, record_id=record['record_id'], execution_id=record['execution_id'],
                provider_match_id=record['provider_match_id'], saved_document_sha256=record['content_sha256'],
                input_sha256=digest(data), input_revision=data['revision'],
                feature_snapshot_sha256=data['feature_snapshot_sha256'], version_pin_sha256=pin['pin_sha256'],
                background_sha256=background_sha256)


def validate_background(background, version, task):
    require(background['schema_version'] == 'saved-shap-background-v1', 'BACKGROUND_SCHEMA_UNSUPPORTED')
    require(background['binding'] == version_scope(task, version), 'BACKGROUND_VERSION_MISMATCH')
    config = version['content']['feature_configuration']
    require(background['feature_configuration_sha256'] == config['sha256'] and
            background['preprocessing_source_sha256'] == config['preprocessing_source_sha256'] and
            background['feature_names'] == config['raw_features'], 'BACKGROUND_CONFIGURATION_MISMATCH')
    proof = background['provenance']
    require(proof['training_only'] is True and proof['labels_used'] is False and sha(proof['evidence_sha256']) and
            isinstance(proof['membership_basis'], str) and 0 < len(proof['membership_basis']) <= 2000,
            'BACKGROUND_EVIDENCE_MISSING')
    if 'training' in version['content']:
        plan = version['content']['training']['job']['plan']
        require(proof['training_source_sha256'] == plan['input_hashes']['train'] and
                len(background['values']) == plan['counts']['train'], 'BACKGROUND_TRAINING_SOURCE_MISMATCH')
    else:
        require(proof['selection_manifest_sha256'] == version['content']['selection_manifest_sha256'],
                'BACKGROUND_TRAINING_SOURCE_MISMATCH')
    names, values, ids, roster = (background[k] for k in ('feature_names', 'values', 'match_ids', 'roster'))
    require(type(values) is list and 1 <= len(values) <= 10000 and len(values) == len(ids) == len(roster) and
            len(set(ids)) == len(ids) and all(isinstance(i, str) and 0 < len(i) <= 200 for i in ids),
            'BACKGROUND_ROSTER_INVALID')
    require(all(type(row) is list and len(row) == len(names) and all(v is None or finite(v) for v in row)
                for row in values), 'BACKGROUND_VALUES_INVALID')
    require(digest(roster) == background['roster_sha256'] and
            [r['match_id'] for r in roster] == ids and all(r['split'] == 'train' for r in roster),
            'BACKGROUND_ROSTER_INVALID')
    days = [date.fromisoformat(r['match_date']).isoformat() for r in roster]
    seasons = list(dict.fromkeys(r['season'] for r in roster))
    # This increment only admits the established training seasons, never selection/final-test rows.
    require(all(s in [f'{y}/{str(y+1)[-2:]}' for y in range(2015, 2023)] for s in seasons) and
            all(date(int(r['season'][:4]), 7, 1) <= date.fromisoformat(r['match_date']) <=
                date(int(r['season'][:4])+1, 8, 31) for r in roster) and
            seasons == background['seasons'] and min(days) == background['first_match_date'] and
            max(days) == background['last_match_date'], 'BACKGROUND_PERIOD_INVALID')


def validate_request(request):
    require(request['schema_version'] == 'saved-shap-request-v1', 'SHAP_REQUEST_UNSUPPORTED')
    task, record, background = (request[k] for k in ('task', 'record', 'background'))
    binding = record_binding(record, task, digest(background))
    require(request['version_pin'] == record['document']['version_association'] and
            request['binding'] == binding, 'SHAP_REQUEST_BINDING_MISMATCH')
    validate_background(background, request['version_pin']['tasks'][task], task)
    return binding


def vector(value, n, code='EXPLANATION_VALUES_INVALID'):
    require(type(value) is list and len(value) == n and all(finite(v) for v in value), code)


def validate_explanation(value, record, task, background_sha256):
    """Recheck saved identity and arithmetic at parent AND retained-read boundaries."""
    binding = record_binding(record, task, background_sha256)
    require(value['binding'] == binding and value['model_sha256'] == binding['artifact_sha256'] and
            value['model_id'] == record['document']['models'][task]['model_id'] and
            value['method'] == 'shap.LinearExplainer' and value['shap_version'] == '0.48.0' and
            value['output_scale'] == SCALES[task] and value['labels'] == LABELS[task] and
            value['absolute_tolerance'] == ATOL, 'EXPLANATION_BINDING_MISMATCH')
    local, glob = value['local'], value['global']
    require(('record_id' not in local or local['record_id'] == record['record_id']) and
            ('task' not in value or value['task'] == task), 'EXPLANATION_BINDING_MISMATCH')
    require(local['execution_id'] == binding['execution_id'] and local['document_sha256'] == binding['saved_document_sha256'] and
            local['input_revision'] == binding['input_revision'] and local['raw_input_sha256'] == binding['input_sha256'] and
            local['generated_at_utc'] == record['document']['preview']['completed_at_utc'] and
            local['saved_at_utc'] == record['saved_at_utc'] and
            instant(value['computed_at_utc']) >= instant(record['saved_at_utc']), 'EXPLANATION_BINDING_MISMATCH')
    names = record['document']['version_association']['tasks'][task]['content']['feature_configuration']['raw_features']
    original = dict(zip(record['document']['input']['feature_names'], record['document']['input']['feature_values'], strict=True))
    n = len(LABELS[task])
    vector(local['baselines'], n); vector(local['scores'], n)
    require([f['name'] for f in local['features']] == [f['name'] for f in glob['features']] == names,
            'EXPLANATION_FEATURE_MAPPING_MISMATCH')
    for feature, global_feature in zip(local['features'], glob['features'], strict=True):
        require((feature['value'] is None or finite(feature['value'])) and
                feature['value'] == original[feature['name']] and type(feature['missing']) is bool and
                feature['missing'] == (original[feature['name']] is None), 'EXPLANATION_FEATURE_MAPPING_MISMATCH')
        vector(feature['contributions'], n); vector(global_feature['importance'], n)
        require(all(x >= 0 for x in global_feature['importance']), 'EXPLANATION_VALUES_INVALID')
    for j in range(n):
        require(abs(local['baselines'][j] + math.fsum(f['contributions'][j] for f in local['features']) - local['scores'][j]) <= ATOL,
                'EXPLANATION_ADDITIVITY_FAILURE')
    output = record['document']['preview']['tasks'][task]['output']
    scores = local['scores']
    if task == 'wdl':
        weights = [math.exp(s-max(scores)) for s in scores]
        predicted = [w/math.fsum(weights) for w in weights]
    elif task == 'ou':
        require(abs(scores[0]+scores[1]) <= ATOL and abs(sum(local['baselines'])) <= ATOL and
                all(abs(sum(f['contributions'])) <= ATOL for f in local['features']) and
                all(abs(f['importance'][0]-f['importance'][1]) <= ATOL for f in glob['features']),
                'OU_NEGATION_MISMATCH')
        over = 1/(1+math.exp(-scores[1])) if scores[1] >= 0 else math.exp(scores[1])/(1+math.exp(scores[1]))
        predicted = [1-over, over]
    else:
        predicted = [math.exp(s) for s in scores]
    saved = output['probabilities'] if task != 'goals' else [output['expected_home_goals'], output['expected_away_goals']]
    vector(saved, n)
    tolerance = PROBABILITY_ATOL if task != 'goals' else ATOL
    require(all(finite(x) and (0 <= x <= 1 if task != 'goals' else x > 0) for x in predicted) and
            max(abs(x-y) for x, y in zip(predicted, saved, strict=True)) <= tolerance,
            'SAVED_OUTPUT_MISMATCH')
    require(type(glob['rows']) is int and 1 <= glob['rows'] <= 10000 and
            isinstance(glob['seasons'], list) and len(glob['seasons']) > 0 and
            date.fromisoformat(glob['first_match_date']) <= date.fromisoformat(glob['last_match_date']) and
            glob['aggregation'] == 'mean(abs(phi_value + phi_missing))' and
            isinstance(value['limitations'], list) and all(isinstance(x, str) for x in value['limitations']),
            'EXPLANATION_COHORT_INVALID')
    if 'channel_contributions' in local:
        channels = local['channel_contributions']
        require(type(channels) is list and len(channels) == 2*len(names), 'EXPLANATION_FEATURE_MAPPING_MISMATCH')
        for row in channels:
            vector(row, n)
        for i, feature in enumerate(local['features']):
            require(all(abs(channels[i][j]+channels[i+len(names)][j]-feature['contributions'][j]) <= ATOL
                        for j in range(n)), 'EXPLANATION_GROUPING_FAILURE')
    if 'verification' in value:
        def checks(node):
            require(isinstance(node, dict), 'EXPLANATION_VERIFICATION_INVALID')
            for key, item in node.items():
                if isinstance(item, dict):
                    checks(item)
                elif key.endswith(('max_abs_error', 'residual')):
                    require(finite(item) and 0 <= item <= ATOL, 'EXPLANATION_VERIFICATION_INVALID')
                elif key == 'absolute_tolerance':
                    require(item == ATOL, 'EXPLANATION_VERIFICATION_INVALID')
                elif key == 'relative_tolerance':
                    require(item == 0, 'EXPLANATION_VERIFICATION_INVALID')
                elif key == 'passed':
                    require(item is True, 'EXPLANATION_VERIFICATION_INVALID')
        checks(value['verification'])
    return value
