"""Explicitly admitted, data-only guest projections of saved predictions.

The trusted host supplies record UUID -> original document digest. There is no
public configuration or execution endpoint and the default admission is empty.
Full saved documents/pins are validated internally, never returned to guests.
"""
from copy import deepcopy
import math
import re
from types import MappingProxyType, SimpleNamespace
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .controlled_models import digest, sha, verify_pin
from .schemas import FEATURE_NAMES
from .saved_shap_binding import (LABELS, TASKS, finite, instant, record_binding,
                                 validate_explanation)

PUBLIC_LIMITATIONS = [
    'Saved development preview, not a current forecast or a publishable prediction.',
    'Probabilities and expected goals are model estimates, not guarantees.',
    'Missing inputs remain missing in the saved snapshot; fitted preprocessing does not establish predictive quality.',
]
EXPLANATION_LIMITATIONS = [
    'Contributions describe the saved model relative to its retained training background, not causal effects or probability percentage points.',
    'Independent masking does not preserve dependencies between input features.',
    'The retained background does not independently authenticate original training membership or source publication.',
    'Global mean absolute contributions describe the stated reference cohort, not this match direction or predictive performance.',
    'Sigmoid and exponential links apply to complete reconstructed scores, never individual contributions.',
]
CALIBRATION_LIMITATIONS = [
    'These are retained retrospective model-selection summaries, not independent final-test or prospective forecast performance.',
    'Sigmoid processing alone does not establish good calibration, predictive accuracy or guaranteed outcomes.',
    'The fitting cohort is separate from the later assessment cohort; recorded match dates are not fitting or publication timestamps.',
    'Fitting, publication and activation timestamps remain unknown. Reading this evidence does not recalibrate a saved probability.',
    'Per-configuration row-level probabilities and independent cohort reconstruction are not available in these retained summaries.',
    'Source alignment reflects audit observations dated 2026-10-23; current runtime source bytes have not been verified against these summaries, and the recorded source mismatch remains unresolved.',
    'The retained selection remains review pending; this evidence does not establish activation or publication approval.',
]
SHOT_FIELDS = ('home_shots_avg_5', 'away_shots_avg_5',
               'home_shots_on_target_avg_5', 'away_shots_on_target_avg_5')
CORE_FIELDS = tuple(FEATURE_NAMES[:21])


class PublicReadError(ValueError):
    def __init__(self, code='PUBLIC_RECORD_UNAVAILABLE', status=503):
        self.code, self.status = code, status
        super().__init__(code)


def require(value):
    if not value:
        raise PublicReadError()


def text(value, maximum=200):
    require(type(value) is str and 0 < len(value) <= maximum and
            not any(ord(c) < 32 or ord(c) == 127 for c in value) and
            '\\' not in value and '/' not in value)
    return value


def identifier(value):
    require(type(value) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}', value))
    return value


def timestamp(value):
    require(type(value) is str and len(value) <= 40)
    instant(value)
    return value


def model_projection(record, task):
    version = record['document']['version_association']['tasks'][task]
    binding = version['content']['binding']
    processing = version['content']['probability_processing']
    require(processing in ('raw', 'sigmoid'))
    return dict(model_id=identifier(binding['configuration_id']),
                version_id=identifier(version['version_id']),
                model_version_id=identifier(binding['model_version_id']), processing=processing)


def fixture_projection(record):
    fixture = record['document']['fixture']
    match_id = fixture['provider_match_id']
    require(type(match_id) is int and 0 < match_id <= 9007199254740991)
    season = fixture['season_label']
    require(type(season) is str and re.fullmatch(r'\d{4}/\d{2}', season))
    return dict(provider_match_id=match_id,
                home_team=dict(name=text(fixture['home_team']['name'])),
                away_team=dict(name=text(fixture['away_team']['name'])),
                season_label=season, kickoff_at_utc=timestamp(fixture['kickoff_at_utc']))


def goal_distribution_projection(output):
    """Copy retained normalized marginals; never reconstruct a Poisson output.

    The saved protocol uses the normalized joint square 0..K for both
    marginals. Its tail_mass is the joint probability outside that square,
    not an extra probability bin for either team.
    """
    unavailable = dict(state='unavailable', reason_code='GOAL_DISTRIBUTION_UNAVAILABLE',
        K=None, tail_mass=None, home_goal_distribution=None, away_goal_distribution=None)
    k, tail = output.get('K'), output.get('tail_mass')
    home, away = output.get('home_goal_distribution'), output.get('away_goal_distribution')
    if not (type(k) is int and 10 <= k <= 100 and finite(tail) and 0 <= tail <= 1e-10):
        return unavailable
    for values in (home, away):
        if not (type(values) is list and len(values) == k + 1 and
                all(finite(p) and 0 <= p <= 1 for p in values) and
                math.isclose(math.fsum(values), 1., rel_tol=0, abs_tol=1e-12)):
            return unavailable
    return dict(state='available', reason_code=None, K=k, tail_mass=tail,
        home_goal_distribution=deepcopy(home), away_goal_distribution=deepcopy(away))


def output_projection(output, task):
    if task != 'goals':
        labels, probabilities = output['labels'], output['probabilities']
        require(labels == LABELS[task] and type(probabilities) is list and
                len(probabilities) == len(labels) and
                all(finite(p) and 0 <= p <= 1 for p in probabilities) and
                1-1e-6 <= math.fsum(probabilities) <= 1+1e-6)
        return dict(labels=deepcopy(labels), probabilities=deepcopy(probabilities))
    home, away = output['expected_home_goals'], output['expected_away_goals']
    require(finite(home) and finite(away) and home > 0 and away > 0)
    scores = output.get('top_scorelines', [])
    require(type(scores) is list and len(scores) <= 5)
    projected = []
    for score in scores:
        h, a, p = (score[k] for k in ('home_goals', 'away_goals', 'probability'))
        require(type(h) is int and type(a) is int and 0 <= h <= 40 and 0 <= a <= 40 and
                finite(p) and 0 <= p <= 1)
        projected.append(dict(home_goals=h, away_goals=a, probability=p))
    return dict(expected_home_goals=home, expected_away_goals=away, top_scorelines=projected,
                goal_distribution=goal_distribution_projection(output))


def optional_timestamp(value):
    try:
        return timestamp(value)
    except (ValueError, TypeError, AttributeError):
        return None


def comparison_projection(record):
    """Preserve recorded cutoffs; never recreate inputs or assess current freshness."""
    doc = record['document']
    preview, data = doc['preview'], doc['input']
    cutoff = optional_timestamp(preview.get('input_cutoff_utc'))
    fetched = optional_timestamp(preview.get('data_fetched_at_utc'))
    generated = optional_timestamp(preview.get('completed_at_utc'))
    saved = optional_timestamp(record.get('saved_at_utc'))
    kickoff = optional_timestamp(doc['fixture'].get('kickoff_at_utc'))
    reasons = []
    state = 'recorded'
    if any(value is None for value in (cutoff, fetched, generated, saved, kickoff)):
        state = 'unknown'
        reasons.append('COMPARISON_TIMES_UNKNOWN')
    for before, after in ((fetched, cutoff), (cutoff, generated), (generated, saved)):
        if before is not None and after is not None and instant(before) > instant(after):
            state = 'inconsistent'
    if saved is not None and kickoff is not None and instant(saved) >= instant(kickoff):
        state = 'inconsistent'
    if state == 'inconsistent':
        reasons.append('COMPARISON_TIME_ORDER_INCONSISTENT')
    if preview.get('input_revision') != data['revision']:
        state = 'inconsistent'
        reasons.append('COMPARISON_INPUT_BINDING_INCONSISTENT')
    safe_ids = {}
    for key in ('dataset_version', 'configuration_version'):
        try:
            safe_ids[key] = identifier(data.get(key))
        except PublicReadError:
            safe_ids[key] = None
            if state == 'recorded':
                state = 'unknown'
            if 'COMPARISON_INPUT_CONTEXT_UNKNOWN' not in reasons:
                reasons.append('COMPARISON_INPUT_CONTEXT_UNKNOWN')
    return dict(input_cutoff_at_utc=cutoff, data_fetched_at_utc=fetched,
                **safe_ids, timing_state=state, reason_codes=reasons)


def limitation_projection(record):
    doc = record['document']
    data, preview = doc['input'], doc['preview']
    values = dict(zip(data['feature_names'], data['feature_values'], strict=True))
    missing_shots = [name for name in SHOT_FIELDS if values[name] is None]
    zero_shots = [name for name in SHOT_FIELDS if values[name] == 0]
    consistent = (preview.get('input_revision') == data['revision'] and
                  preview.get('missing_shot_features') == len(missing_shots))
    tasks, all_known = [], True
    for task in TASKS:
        version = doc['version_association']['tasks'][task]
        names = version['content']['feature_configuration']['raw_features']
        expected = list(CORE_FIELDS + SHOT_FIELDS) if task == 'goals' else list(CORE_FIELDS)
        known = names == expected and data['configuration_version'] == 'increment-1-v1'
        all_known = all_known and known
        counts = None
        if known and consistent:
            counts = dict(fields=len(names), numeric=sum(values[name] is not None for name in names),
                          zero=sum(values[name] == 0 for name in names),
                          missing=sum(values[name] is None for name in names))
        tasks.append(dict(task=task, feature_set=('CS25' if task == 'goals' else 'C21') if known else None,
                          counts=counts, fitted_missing_handling_recorded=bool(counts and counts['missing'] > 0 and
                              preview['tasks'][task]['status'] == 'computed')))
    return dict(input_cutoff_at_utc=optional_timestamp(preview.get('input_cutoff_utc')),
                missing_shots=missing_shots if consistent else None,
                zero_shots=zero_shots if consistent else None, tasks=tasks,
                supplementary=dict(included_in_selected_models=False if all_known else None, availability='unknown'))


def assessment_period(value, stage):
    require(isinstance(value, dict) and type(value['rows']) is int and value['rows'] >= 1)
    if stage == 'training':
        require(type(value['seasons']) is list and value['seasons'] and
                all(type(s) is str and re.fullmatch(r'\d{4}/\d\d', s) for s in value['seasons']))
        return dict(rows=value['rows'], seasons=deepcopy(value['seasons']))
    from datetime import date
    require(value['date_operator'] == ('<' if stage == 'calibration' else '>='))
    require(type(value['season']) is str and re.fullmatch(r'\d{4}/\d\d', value['season']))
    for name in ('cutoff', 'recorded_first_date', 'recorded_last_date'):
        require(type(value[name]) is str and date.fromisoformat(value[name]).isoformat() == value[name])
    return {name:deepcopy(value[name]) for name in
            ('rows', 'season', 'date_operator', 'cutoff', 'recorded_first_date', 'recorded_last_date')}


def calibration_task_projection(record, task, assessment):
    """Match saved task/version/artifact to pinned summaries; never consult active models."""
    model = model_projection(record, task)
    empty = dict(task=task, model=model, state='unverified', reason_code='CALIBRATION_UNVERIFIED', events=[], variants=[])
    if task == 'goals':
        return dict(empty, state='not_applicable', reason_code='CLASSIFIER_CALIBRATION_NOT_APPLICABLE')
    if record['document']['preview']['tasks'][task]['status'] != 'computed':
        return dict(empty, state='unavailable', reason_code='CALIBRATION_UNAVAILABLE')
    if assessment is None or assessment.get('state') != 'available':
        return dict(empty, state='unavailable', reason_code='CALIBRATION_UNAVAILABLE')
    try:
        version = record['document']['version_association']['tasks'][task]
        metadata = assessment['metadata']
        require(assessment['scope'] == 'validation_selection' and assessment['dataset_version'] == 'increment1-v1')
        require(metadata['selection']['state'] == metadata['validation']['state'] == 'valid')
        require(version['content']['selection_manifest_sha256'] == metadata['selection']['sha256'])
        evaluation = version['evaluation_reference']
        require(evaluation['id'] == 'validation-selection-v1' and evaluation['stage'] == 'validation_selection' and
                evaluation['sha256'] == metadata['validation']['sha256'])
        tasks = [value for value in assessment['tasks'] if value['task'] == task]
        require(len(tasks) == 1)
        item = tasks[0]
        require(item['candidate_id'] == f'lr_{task}_C' and item['selected_model_id'] == model['model_id'] and
                item['selected_variant'] == model['processing'])
        selected = [v for v in item['variants'] if v['selected']]
        require(len(selected) == 1 and selected[0]['model_id'] == model['model_id'] and
                selected[0]['variant'] == model['processing'] and selected[0]['status'] == 'ok' and
                selected[0]['artifact_sha256'] == record['document']['models'][task]['artifact_sha256'])
        # CalibrationService validates every number/event/bin in its pinned source
        # summaries. Copy only known display fields, excluding audit/provenance.
        variants = []
        for variant in item['variants']:
            require(variant['variant'] in ('raw', 'sigmoid') and type(variant['selected']) is bool)
            metrics = {name:variant['metrics'][name] for name in
                       (('log_loss', 'accuracy', 'macro_f1', 'brier') if task == 'wdl' else
                        ('log_loss', 'accuracy', 'f1', 'brier', 'roc_auc', 'roc_auc_reason'))}
            require(all(finite(number) for name, number in metrics.items() if name != 'roc_auc_reason'))
            curves = {event:[{name:deepcopy(row[name]) for name in
                ('bin', 'lower', 'upper', 'upper_inclusive', 'count', 'mean_probability', 'observed_frequency')}
                for row in rows] for event, rows in variant['bins'].items()}
            variants.append(dict(model_id=identifier(variant['model_id']), variant=variant['variant'],
                selected=variant['selected'], metrics=metrics, bins=curves))
        events = [{name:deepcopy(event[name]) for name in ('event', 'label', 'meaning', 'positive_count')}
                  for event in item['events']]
        return dict(empty, state='matched', reason_code=None, variants=variants, events=events)
    except (KeyError, TypeError, ValueError, AttributeError):
        return empty


def public_reason(code):
    # Never return arbitrary exception messages, runtime paths or source strings.
    if code == 'EXPLANATION_NOT_RETAINED':
        return 'EXPLANATION_NOT_RETAINED'
    if code == 'SAVED_SHAP_DISABLED':
        return 'EXPLANATION_DISABLED'
    if code in ('BACKGROUND_NOT_CONFIGURED', 'BACKGROUND_MISSING', 'BACKGROUND_EVIDENCE_MISSING'):
        return 'EXPLANATION_NOT_CONFIGURED'
    if code in ('EXPLANATION_RETENTION_CHANGED', 'EXPLANATION_BINDING_MISMATCH',
                'BACKGROUND_DIGEST_MISMATCH', 'SAVED_RECORD_BINDING_MISMATCH'):
        return 'EXPLANATION_INVALID'
    return 'EXPLANATION_UNAVAILABLE'


class PublicPredictionService:
    def __init__(self, *, allowed_records=None, calibration_service=None, admission_store=None):
        allowed = {} if allowed_records is None else allowed_records
        if type(allowed) is not dict or len(allowed) > 100:
            raise ValueError('PUBLIC_ADMISSION_INVALID')
        for record_id, fingerprint in allowed.items():
            try:
                valid = type(record_id) is str and str(UUID(record_id)) == record_id and sha(fingerprint)
            except (ValueError, TypeError, AttributeError):
                valid = False
            if not valid:
                raise ValueError('PUBLIC_ADMISSION_INVALID')
        self.allowed_records = MappingProxyType(dict(allowed))
        self.admission_store = admission_store
        if calibration_service is not None:
            from .admin_calibration import CalibrationService
            if type(calibration_service) is not CalibrationService:
                raise ValueError('PUBLIC_CALIBRATION_SOURCE_INVALID')
        self.calibration_service = calibration_service

    def _record(self, record_id, history):
        expected = self.allowed_records.get(record_id)
        if expected is None and self.admission_store is not None:
            expected = self.admission_store.general_view_admissions(record_id).get(record_id)
        if expected is None:
            raise PublicReadError('PUBLIC_RECORD_NOT_FOUND', 404)
        return self._verified_record(history.detail(record_id), record_id, expected)

    @staticmethod
    def _verified_record(record, record_id, expected):
        doc = record['document']
        require(record['record_id'] == record_id and record['content_sha256'] == expected and digest(doc) == expected)
        require(doc['evidence_kind'] in ('selected_model_execution', 'local_strict_prediction'))
        verify_pin(doc['version_association'])
        computed = 0
        for task in TASKS:
            item = doc['preview']['tasks'][task]
            require(item['status'] in ('computed', 'unavailable'))
            model = model_projection(record, task)
            require(item['model_id'] == doc['models'][task]['model_id'] == model['model_id'] and
                    item['processing'] == doc['models'][task]['processing'] == model['processing'])
            if item['status'] == 'computed':
                record_binding(record, task, '0'*64)
                output_projection(item['output'], task)
                computed += 1
            else:
                require(item['output'] is None)
        require(computed > 0)
        require(doc['input']['feature_names'] == list(FEATURE_NAMES))
        fixture_projection(record)
        timestamp(doc['preview']['completed_at_utc'])
        timestamp(record['saved_at_utc'])
        return record

    def allow_general_view(self, record_id, history):
        if self.admission_store is None:
            raise PublicReadError('GENERAL_VIEW_ADMISSION_DISABLED', 503)
        history.guard()
        record = history.detail(record_id)
        require(record['document']['evidence_kind'] == 'local_strict_prediction')
        self._verified_record(record, record_id, record['content_sha256'])
        self.admission_store.allow_general_view(record_id, record['content_sha256'])
        return dict(record_id=record_id, content_sha256=record['content_sha256'], general_viewing=True)

    @staticmethod
    def _summary(record):
        return dict(record_id=record['record_id'], content_sha256=record['content_sha256'],
                    fixture=fixture_projection(record),
                    generated_at_utc=record['document']['preview']['completed_at_utc'],
                    saved_at_utc=record['saved_at_utc'], mode='development_preview', publishable=False)

    def listing(self, history):
        items, unavailable = [], 0
        # Never enumerate the business history or disclose non-admitted records.
        allowed = dict(self.admission_store.general_view_admissions()) if self.admission_store is not None else {}
        allowed.update(self.allowed_records)
        for record_id, fingerprint in allowed.items():
            try:
                record = self._verified_record(history.detail(record_id), record_id, fingerprint)
                items.append(self._summary(record))
            except Exception:
                unavailable += 1
        items.sort(key=lambda r:(r['saved_at_utc'], r['record_id']), reverse=True)
        return dict(schema_version='public-predictions-v1', items=items[:100], unavailable_count=unavailable)

    def for_fixture(self, mid, kickoff, history):
        candidates = dict(self.allowed_records)
        if self.admission_store is not None:
            if candidates:
                candidates = {i: candidates[i] for i in self.admission_store.fixture_pinned_ids(mid, kickoff, candidates)}
            candidates = {**self.admission_store.general_view_admissions(match_id=mid), **candidates}
        latest = None
        failed = False
        for rid, fingerprint in candidates.items():
            try:
                record = history.detail(rid)
                f = record['document']['fixture']
                if (record['provider_match_id'] != mid or f['provider_match_id'] != mid or
                        f.get('competition_code') != 'PL' or instant(f['kickoff_at_utc']) != kickoff):
                    continue
                record = self._verified_record(record, rid, fingerprint)
                saved = instant(record['saved_at_utc'])
                generated = instant(record['document']['preview']['completed_at_utc'])
                order = (saved, generated, rid)
                if generated <= saved < kickoff and (latest is None or order > latest[0]):
                    latest = (order, record)
            except Exception:
                failed = True
        if latest is not None:
            return self._project(latest[1])
        if failed:
            raise PublicReadError()
        return None

    def detail(self, record_id, history):
        return self._project(self._record(record_id, history))

    def _project(self, record):
        doc = record['document']
        tasks = {}
        for task in TASKS:
            item = doc['preview']['tasks'][task]
            tasks[task] = dict(task=task, status=item['status'],
                reason_code=None if item['status'] == 'computed' else 'PREDICTION_UNAVAILABLE',
                model=model_projection(record, task),
                output=output_projection(item['output'], task) if item['status'] == 'computed' else None)
        data = doc['input']
        strict_passed = (doc['evidence_kind'] == 'local_strict_prediction'
                         and doc['local_strict_prediction']['snapshot_checks_passed'] is True)
        provenance = ('The saved preparation covers the sources and matches available at its recorded cutoff.'
                      if strict_passed else
                      'The retained source authenticity, original publication and independent historical coverage remain unverified.')
        return dict(schema_version='public-prediction-v1', **self._summary(record),
            **({'snapshot_checks_passed': True} if strict_passed else {}),
            input=dict(features=[dict(name=identifier(name), value=value, missing=value is None)
                for name, value in zip(data['feature_names'], data['feature_values'], strict=True)]),
            tasks=tasks, limitations=[*PUBLIC_LIMITATIONS, provenance],
            comparison=comparison_projection(record), limitation_context=limitation_projection(record))

    def calibration(self, record_id, history):
        record = self._record(record_id, history)
        response = dict(schema_version='public-calibration-v1', record_id=record_id,
            content_sha256=record['content_sha256'], scope='validation_selection', state='unavailable',
            reason_code='CALIBRATION_NOT_CONFIGURED' if self.calibration_service is None else 'CALIBRATION_UNAVAILABLE',
            dataset_version=None, training=None, calibration=None, assessment=None,
            tasks=[calibration_task_projection(record, task, None) for task in TASKS],
            limitations=list(CALIBRATION_LIMITATIONS))
        if self.calibration_service is None:
            return response
        try:
            assessment = self.calibration_service.status()
            if assessment.get('state') != 'available':
                return response
            tasks = [calibration_task_projection(record, task, assessment) for task in TASKS]
            matched = sum(task['state'] == 'matched' for task in tasks)
            if matched:
                response.update(state='available' if matched == 2 else 'partial',
                    reason_code=None if matched == 2 else 'CALIBRATION_UNVERIFIED',
                    dataset_version='increment1-v1', tasks=tasks,
                    **{name:assessment_period(assessment[name], name) for name in ('training', 'calibration', 'assessment')})
            else:
                response.update(reason_code='CALIBRATION_UNVERIFIED', tasks=tasks)
        except Exception:
            pass  # Bounded unavailable DTO; no source path, error or stale result.
        return response

    def explanation(self, record_id, task, history, saved_shap):
        if task not in TASKS:
            raise PublicReadError('INVALID_PUBLIC_QUERY', 400)
        record = self._record(record_id, history)
        response = dict(schema_version='public-explanation-v1', record_id=record_id,
            content_sha256=record['content_sha256'], task=task, state='unavailable',
            reason_code='EXPLANATION_UNAVAILABLE', explanation=None)
        if record['document']['preview']['tasks'][task]['status'] != 'computed':
            return response
        try:
            # Existing retained-read path only: no capture(), compute(), runner,
            # numerical imports, model resolution, inference or background rows.
            read_scope = SimpleNamespace(enabled=history.read_enabled, detail=history.detail)
            result = saved_shap.status(record_id, task, read_scope)
            require(result['record_id'] == record_id and result['task'] == task)
            if result['state'] != 'available':
                response['reason_code'] = public_reason(result.get('reason_code'))
                return response
            version = record['document']['version_association']['tasks'][task]
            reference = saved_shap.backgrounds.get((task, version['content_sha256']))
            require(reference is not None)
            value = validate_explanation(result['explanation'], record, task, reference.content_sha256)
            local, glob = value['local'], value['global']
            projected = dict(model=model_projection(record, task), output_scale=value['output_scale'],
                labels=deepcopy(value['labels']), method=value['method'], shap_version=value['shap_version'],
                absolute_tolerance=value['absolute_tolerance'], computed_at_utc=value['computed_at_utc'],
                background_sha256=value['binding']['background_sha256'],
                local=dict(generated_at_utc=local['generated_at_utc'], saved_at_utc=local['saved_at_utc'],
                    baselines=deepcopy(local['baselines']), scores=deepcopy(local['scores']),
                    features=[dict(name=f['name'], value=f['value'], missing=f['missing'],
                        contributions=deepcopy(f['contributions'])) for f in local['features']]),
                global_=dict(rows=glob['rows'], seasons=deepcopy(glob['seasons']),
                    first_match_date=glob['first_match_date'], last_match_date=glob['last_match_date'],
                    aggregation=glob['aggregation'], features=[dict(name=f['name'], importance=deepcopy(f['importance'])) for f in glob['features']]),
                limitations=list(EXPLANATION_LIMITATIONS))
            projected['global'] = projected.pop('global_')
            response.update(state='available', reason_code=None, explanation=projected)
        except Exception:
            response['reason_code'] = 'EXPLANATION_INVALID'
        return response


router = APIRouter(prefix='/api/v1/saved-predictions')


def respond(call):
    try:
        return JSONResponse(call(), headers={'Cache-Control':'no-store'})
    except PublicReadError as error:
        return JSONResponse({'error':error.code}, status_code=error.status, headers={'Cache-Control':'no-store'})
    except Exception:
        return JSONResponse({'error':'PUBLIC_RECORD_UNAVAILABLE'}, status_code=503, headers={'Cache-Control':'no-store'})


@router.get('')
def listing(request: Request):
    if request.query_params:
        return JSONResponse({'error':'INVALID_PUBLIC_QUERY'}, status_code=400)
    return respond(lambda:request.app.state.public_predictions.listing(request.app.state.development_history))


@router.get('/by-fixture/{match_id}')
def record_for_fixture(request: Request, match_id: int, kickoff: str):
    try:
        when = instant(kickoff)
        if when.utcoffset() is None or match_id < 1:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        return JSONResponse({'error':'INVALID_FIXTURE'}, status_code=400)
    return respond(lambda: request.app.state.public_predictions.for_fixture(
        match_id, when, request.app.state.development_history))


@router.get('/{record_id}')
def detail(request: Request, record_id: UUID):
    if request.query_params:
        return JSONResponse({'error':'INVALID_PUBLIC_QUERY'}, status_code=400)
    return respond(lambda:request.app.state.public_predictions.detail(str(record_id), request.app.state.development_history))


@router.get('/{record_id}/explanations/{task}')
def explanation(request: Request, record_id: UUID, task: str):
    if request.query_params:
        return JSONResponse({'error':'INVALID_PUBLIC_QUERY'}, status_code=400)
    return respond(lambda:request.app.state.public_predictions.explanation(str(record_id), task,
        request.app.state.development_history, request.app.state.saved_shap))


@router.get('/{record_id}/calibration')
def calibration(request: Request, record_id: UUID):
    if request.query_params:
        return JSONResponse({'error':'INVALID_PUBLIC_QUERY'}, status_code=400)
    return respond(lambda:request.app.state.public_predictions.calibration(str(record_id),
        request.app.state.development_history))


class PublicForecastService:
    """Independent admission for result/evaluation reads, including legacy records.

    This does not admit a record to Module 4 explanations or calibration. Hosts
    pin the original record digest and its execution-authenticated artifact hashes;
    missing saved version associations stay unknown and are never reconstructed.
    """
    def __init__(self, *, allowed_records=None):
        allowed = {} if allowed_records is None else allowed_records
        if type(allowed) is not dict or len(allowed) > 100:
            raise ValueError('PUBLIC_FORECAST_ADMISSION_INVALID')
        captured = {}
        for record_id, entry in allowed.items():
            try:
                valid = (type(record_id) is str and str(UUID(record_id)) == record_id and
                         type(entry) is dict and set(entry) == {'content_sha256', 'artifact_sha256'} and
                         sha(entry['content_sha256']) and type(entry['artifact_sha256']) is dict and
                         set(entry['artifact_sha256']) == set(TASKS) and
                         all(sha(value) for value in entry['artifact_sha256'].values()))
            except (ValueError, TypeError, AttributeError, KeyError):
                valid = False
            if not valid:
                raise ValueError('PUBLIC_FORECAST_ADMISSION_INVALID')
            captured[record_id] = deepcopy(entry)
        self.allowed_records = MappingProxyType(captured)

    def _admit(self, record):
        expected = self.allowed_records.get(record['record_id'])
        doc = record['document']
        require(expected is not None and record['content_sha256'] == expected['content_sha256'] == digest(doc))
        require(doc['evidence_kind'] == 'selected_model_execution' and
                doc.get('mode') == 'development_preview' and doc.get('publishable') is False)
        require(record['provider_match_id'] == doc['fixture']['provider_match_id'])
        fixture_projection(record)
        timestamp(doc['preview']['completed_at_utc']); timestamp(record['saved_at_utc'])
        require(instant(doc['preview']['completed_at_utc']) <= instant(record['saved_at_utc']))
        require(sha(doc['input']['feature_snapshot_sha256']))
        identifier(doc['input']['configuration_version'])
        for task in TASKS:
            model = doc['models'][task]
            require(model['artifact_evidence'] == 'authenticated_at_execution' and
                    model['artifact_sha256'] == expected['artifact_sha256'][task])
            identifier(model['model_id']); identifier(model['processing']); identifier(model['source'])
            require(doc['preview']['tasks'][task]['status'] in ('computed', 'unavailable'))
        return record

    def _capture(self, history):
        # Default empty admission does not inspect business history at all.
        if not self.allowed_records:
            return [], 0
        from .result_linking_db import statuses
        history.guard(read=True)
        with history.store.database.connect() as connection:
            connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            rows = connection.execute('''SELECT record_id,provider_match_id,saved_at,content_sha256,document
                FROM fr3_preview.records WHERE record_id=ANY(%s::uuid[])''',
                (list(self.allowed_records),)).fetchall()
            linked = statuses(connection, [str(row[0]) for row in rows])
            admitted = []
            for rid, match, saved, fingerprint, document in rows:
                record = dict(record_id=str(rid), provider_match_id=match, saved_at_utc=saved.isoformat(),
                              content_sha256=fingerprint, document=document, result_status=linked[str(rid)])
                try:
                    admitted.append(self._admit(record))
                except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                    continue
        return admitted, len(self.allowed_records)-len(admitted)

    @staticmethod
    def _result(record):
        from .result_linking_db import evaluation_status
        status, doc = record['result_status'], record['document']
        state = status['state']
        require(state in ('awaiting_verified_result', 'verified_result_linked', 'result_conflict'))
        result = status['result']
        require(state != 'verified_result_linked' or result is not None)
        require(state != 'awaiting_verified_result' or result is None)
        projected = None
        if result is not None:
            from .result_linking import fixture_identity
            require(result['evidence_kind'] == 'selected_model_execution' and
                    result['identity'] == fixture_identity(doc['fixture']) and
                    result['verification_version'] == 'retained-final-result-v1')
            require(all(type(result[k]) is int and 0 <= result[k] <= 100 for k in ('home_goals', 'away_goals')))
            require(str(UUID(result['result_id'])) == result['result_id'])
            home, away = result['home_goals'], result['away_goals']
            projected = dict(result_id=result['result_id'], home_goals=result['home_goals'], away_goals=result['away_goals'],
                actual_wdl='H' if home > away else 'A' if away > home else 'D',
                actual_ou_2_5='Under' if home + away <= 2 else 'Over',
                source_kickoff_at_utc=optional_timestamp(result['source'].get('kickoff_at_utc')),
                linked_at_utc=timestamp(result['linked_at_utc']), recorded_at_utc=timestamp(result['recorded_at_utc']))
        eligibility = evaluation_status(doc, record['saved_at_utc'], result, state)
        return dict(state=state, result=projected, evaluation_eligibility=eligibility,
                    eligible_for_completed_evaluation=eligibility['state'] == 'eligible')

    def listing(self, history):
        from .forecast_evaluation import task_value
        rows, unavailable = self._capture(history)
        items = []
        for record in rows:
            try:
                tasks = []
                for task in TASKS:
                    model = record['document']['models'][task]
                    value, reason = task_value(record['document'], task)
                    tasks.append(dict(task=task, model_id=model['model_id'], artifact_sha256=model['artifact_sha256'],
                        processing=model['processing'], version_id=None, version_state='unknown',
                        output_state='available' if reason is None else 'unavailable', reason_code=reason,
                        output=output_projection(record['document']['preview']['tasks'][task]['output'], task) if value is not None else None))
                items.append(dict(PublicPredictionService._summary(record), tasks=tasks, result_status=self._result(record)))
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                unavailable += 1
        items.sort(key=lambda row:(row['saved_at_utc'], row['record_id']), reverse=True)
        return dict(schema_version='public-forecast-results-v1', cohort='saved_prospective_forecasts',
                    items=items, unavailable_count=unavailable, retrospective_included=False)

    def evaluation(self, history, **filters):
        from .forecast_evaluation import aggregate
        rows, unavailable = self._capture(history)
        verified_rows = []
        for record in rows:
            try:
                status = self._result(record)
                record['result_status']['evaluation_eligibility'] = status['evaluation_eligibility']
                record['result_status']['eligible_for_completed_evaluation'] = status['eligible_for_completed_evaluation']
                verified_rows.append(record)
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                unavailable += 1
        value = aggregate(verified_rows, **filters)
        value['public_scope'] = 'explicitly_admitted_saved_records'
        value['unavailable_count'] = unavailable
        return value


forecast_router = APIRouter()


@forecast_router.get('/api/v1/saved-forecast-results')
def forecast_results(request: Request):
    if request.query_params:
        return JSONResponse({'error':'INVALID_PUBLIC_QUERY'}, status_code=400)
    return respond(lambda:request.app.state.public_forecasts.listing(request.app.state.development_history))


@forecast_router.get('/api/v1/saved-forecast-evaluation')
def forecast_evaluation(request: Request, task: str | None = None, pipeline_id: str | None = None,
                        date_from: str | None = None, date_to: str | None = None):
    from .forecast_evaluation import SHA, TASKS as EVALUATION_TASKS, period_bounds
    try:
        if (set(request.query_params)-{'task','pipeline_id','date_from','date_to'} or
            any(len(request.query_params.getlist(key)) != 1 for key in request.query_params) or
            task is not None and task not in EVALUATION_TASKS or
            pipeline_id is not None and not SHA.fullmatch(pipeline_id)):
            raise ValueError()
        period_bounds(date_from, date_to)
    except (ValueError, TypeError, OverflowError):
        return JSONResponse({'error':'INVALID_PUBLIC_QUERY'}, status_code=400)
    return respond(lambda:request.app.state.public_forecasts.evaluation(request.app.state.development_history,
        task=task, pipeline=pipeline_id, start=date_from, end=date_to))
