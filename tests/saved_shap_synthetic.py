"""Authored metadata and temporary four-row training references; never real data."""
from copy import deepcopy
import hashlib

from fyp_replay_api.controlled_models import canonical, digest
from fyp_replay_api.schemas import FEATURE_NAMES
from fyp_replay_api.saved_shap_binding import LABELS, SCALES, record_binding, version_scope
from controlled_model_synthetic import qualified


def request(task='wdl', generation=1, match_id=12345):
    versions = {t: qualified(t, generation)[0] for t in ('wdl', 'ou', 'goals')}
    pin = dict(schema_version='execution-version-pin-v1', registry_revision=str(generation)*64, tasks=versions)
    pin['pin_sha256'] = digest(pin)
    fixture = dict(provider_match_id=match_id)
    models = {t: dict(model_id=v['content']['binding']['configuration_id'],
              artifact_sha256=v['content']['binding']['pipelines'][0]['artifact']['sha256'],
              artifact_evidence='authenticated_at_execution', processing=v['content']['probability_processing'],
              source=v['content']['output_source']) for t, v in versions.items()}
    output = {t: dict(labels=LABELS[t], probabilities=[1/3]*3 if t == 'wdl' else [.5, .5])
              if t != 'goals' else dict(expected_home_goals=1., expected_away_goals=1.) for t in versions}
    execution = f'00000000-0000-4000-8000-{match_id:012d}'
    doc = dict(schema_version='development-preview-record-v1', evidence_kind='synthetic_test',
               execution_id=execution, fixture=fixture, models=models, version_association=pin,
               input=dict(revision='a'*64, feature_snapshot_sha256='b'*64, configuration_version='increment-1-v1',
                          dataset_version='AUTHORED_ONLY', feature_names=list(FEATURE_NAMES),
                          feature_values=[None]+[0.] * 26, missing_features=[FEATURE_NAMES[0]]),
               preview=dict(execution_id=execution, provider_match_id=match_id, completed_at_utc='2020-01-01T00:00:00Z',
                   tasks={t: dict(status='computed', model_id=models[t]['model_id'], processing=models[t]['processing'], output=output[t])
                          for t in versions}))
    record = dict(record_id=f'10000000-0000-4000-8000-{match_id:012d}', execution_id=execution,
                  provider_match_id=match_id, saved_at_utc='2020-01-01T00:00:01Z', document=doc, content_sha256=digest(doc))
    version = versions[task]
    names = version['content']['feature_configuration']['raw_features']
    ids = [f'AUTHORED-{i}' for i in range(4)]
    values = [[float(i)/10]*len(names) for i in range(4)]
    values[1][0] = None
    roster = [dict(match_id=mid, season='2015/16', match_date=f'2015-08-0{i+1}', split='train') for i, mid in enumerate(ids)]
    source = dict(feature_names=names, values=values, match_ids=ids)
    background = dict(schema_version='saved-shap-background-v1', binding=version_scope(task, version),
        feature_configuration_sha256='a'*64, preprocessing_source_sha256='b'*64,
        feature_names=names, values=values, match_ids=ids, roster=roster, roster_sha256=digest(roster),
        seasons=['2015/16'], first_match_date='2015-08-01', last_match_date='2015-08-04',
        provenance=dict(training_only=True, labels_used=False, evidence_sha256=hashlib.sha256(canonical(source)).hexdigest(),
                        membership_basis='Four hand-authored synthetic rows, never a real match or training corpus.',
                        selection_manifest_sha256='d'*64))
    return dict(schema_version='saved-shap-request-v1', root='SYNTHETIC_ROOT', task=task, record=record,
                version_pin=pin, background=background, binding=record_binding(record, task, digest(background)))


def rebind(req):
    req['record']['content_sha256'] = digest(req['record']['document'])
    req['binding'] = record_binding(req['record'], req['task'], digest(req['background']))
    return req


def explanation(req):
    task, record = req['task'], req['record']
    names = req['background']['feature_names']
    original = dict(zip(record['document']['input']['feature_names'], record['document']['input']['feature_values'], strict=True))
    n = len(LABELS[task])
    return dict(model_id=record['document']['models'][task]['model_id'], model_sha256=req['binding']['artifact_sha256'],
        method='shap.LinearExplainer', shap_version='0.48.0', output_scale=SCALES[task], labels=LABELS[task],
        computed_at_utc='2020-01-01T00:00:02Z', absolute_tolerance=1e-10, binding=deepcopy(req['binding']),
        local=dict(execution_id=record['execution_id'], document_sha256=record['content_sha256'],
            input_revision=record['document']['input']['revision'], raw_input_sha256=req['binding']['input_sha256'],
            generated_at_utc=record['document']['preview']['completed_at_utc'], saved_at_utc=record['saved_at_utc'],
            baselines=[0.]*n, scores=[0.]*n,
            features=[dict(name=name, value=original[name], missing=original[name] is None, contributions=[0.]*n) for name in names]),
        global_=None, limitations=['Synthetic arithmetic fixture only.']) | {'global': dict(rows=4, seasons=['2015/16'],
            first_match_date='2015-08-01', last_match_date='2015-08-04', aggregation='mean(abs(phi_value + phi_missing))',
            features=[dict(name=name, importance=[0.]*n) for name in names])}


def reference(tmp_path, req):
    from fyp_replay_api.saved_shap import BackgroundReference
    tmp_path.mkdir(parents=True, exist_ok=True)
    source = {k: req['background'][k] for k in ('feature_names', 'values', 'match_ids')}
    files = dict(background=req['background'], operands=source, roster=dict(items=req['background']['roster']))
    hashes = {}
    for name, value in files.items():
        raw = canonical(value)
        (tmp_path/(name+'.json')).write_bytes(raw)
        hashes[name] = hashlib.sha256(raw).hexdigest()
    return BackgroundReference(tmp_path/'background.json', hashes['background'], digest(req['background']),
        tmp_path/'operands.json', hashes['operands'], tmp_path/'roster.json', hashes['roster'])
