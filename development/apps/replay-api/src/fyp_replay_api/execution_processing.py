"""Pure execution metadata capture/projection. No artifact, dataset or DB I/O."""
from copy import deepcopy
from datetime import datetime
import re

from .controlled_models import digest, instant, sha, verify_pin

MODELS={'wdl':'lr_wdl_C_raw','ou':'lr_ou_C_sigmoid','goals':'poisson_goals_CS_raw'}
LOCAL_STRICT_RECORD='local_strict_prediction'
LOCAL_STRICT_SCOPE='local_strict_forecast'


def execution_input(evidence):
    snapshot=evidence.declaration.snapshot
    return {'fixture_id':snapshot.fixture_id,'input_cutoff_utc':snapshot.information_cutoff_utc.isoformat(),
        'kickoff_at_utc':snapshot.fixture.kickoff_at_utc.isoformat(),'feature_names':snapshot.feature_names,
        'feature_values':snapshot.feature_values,'candidate_sha256':evidence.declaration.feature_snapshot_sha256,
        'configuration_version':evidence.declaration.configuration_version,'dataset_version':evidence.declaration.dataset_version}


def execution_binding(evidence):
    if evidence.local_data is not None:
        return evidence.local_data.provider_observed.binding_sha256
    from epl_prediction.serialization import content_sha256

    declared = evidence.declaration
    binding = content_sha256(declared.snapshot)
    if binding != declared.feature_snapshot_sha256:
        raise ValueError('SNAPSHOT_BINDING_MISMATCH')
    return binding


def public_task(value,task=None):
    safe=deepcopy({key:value.get(key)for key in ('status','model_id','processing','output','reason')})
    if (task=='goals'or task is None and safe['model_id']==MODELS['goals'])and safe['output']:
        safe['output']={k:v for k,v in safe['output'].items()if k not in ('matrix','raw_matrix')}
    return safe


def _strict_record_time(value):
    if not instant(value):
        raise ValueError('INVALID_SAVED_STRICT_EXECUTION')
    return datetime.fromisoformat(value)


def validate_local_strict_record(document):
    """Check the local strict projection without loading model artifacts or source data."""
    marker = document.get(LOCAL_STRICT_RECORD)
    strict = document.get('evidence_kind') == LOCAL_STRICT_RECORD
    if marker is None and not strict:
        return

    preview = document['preview']
    if (not strict or marker['schema_version'] != 'local-strict-prediction-record-v1'
        or marker['snapshot_checks_passed'] is not True or preview.get('snapshot_checks_passed') is not True
        or preview.get('execution_scope') != LOCAL_STRICT_SCOPE or preview.get('state') != 'complete'
        or document.get('record_purpose') != 'immutable_local_strict_prediction'
        or document.get('publishable') is not False or document.get('predictions_available') is not False
        or marker['feature_snapshot_sha256'] != preview.get('feature_snapshot_sha256')
        or marker['feature_snapshot_sha256'] != document['input']['feature_snapshot_sha256']
        or document['input']['revision'] != preview['input_revision']
        or not sha(marker['feature_snapshot_sha256'])
        or marker['input_cutoff_utc'] != preview['input_cutoff_utc']
        or marker['execution_started_at_utc'] != preview['started_at_utc']
        or marker['execution_completed_at_utc'] != preview['completed_at_utc']
        or not _strict_record_time(preview['input_cutoff_utc']) <= _strict_record_time(preview['started_at_utc'])
            <= _strict_record_time(preview['completed_at_utc']) <= _strict_record_time(preview['checked_at_utc'])
            < _strict_record_time(document['fixture']['kickoff_at_utc'])):
        raise ValueError('INVALID_SAVED_STRICT_EXECUTION')
    pin = verify_pin(document['version_association'])
    outputs = marker['complete_outputs']
    if (set(outputs) != MODELS.keys() or set(document['models']) != MODELS.keys()
        or set(preview['tasks']) != MODELS.keys()):
        raise ValueError('INVALID_SAVED_STRICT_EXECUTION')
    for task, model in document['models'].items():
        item = preview['tasks'][task]
        assigned = pin['tasks'][task]
        binding = assigned['content']['binding']
        if (item['status'] != 'computed' or model['model_id'] != item['model_id']
            or model['model_id'] != binding['configuration_id']
            or model['processing'] != item['processing']
            or item['processing'] != assigned['content']['probability_processing']
            or model['artifact_evidence'] != 'authenticated_at_execution'
            or model['version_id'] != assigned['version_id']
            or model['model_version_id'] != binding['model_version_id']
            or model['artifact_sha256'] != binding['pipelines'][0]['artifact']['sha256']
            or not isinstance(outputs[task], dict) or public_task(dict(item, output=outputs[task]), task) != item):
            raise ValueError('INVALID_SAVED_STRICT_EXECUTION')


def capture_processing(request,result,loading,bindings):
    """Called by the normal worker after its SAME authenticated load and run.

    Binding references and loader observations are already held in memory. The
    source manifest is neither rediscovered nor read again for this projection.
    """
    if digest(request['input'])!=request['input_sha256']:raise ValueError('INPUT_BINDING_MISMATCH')
    tasks={};synthetic=result.get('evidence_kind')=='synthetic_test'
    for binding in bindings:
        task=binding.task;item=result['tasks'][task];artifact=loading.get('artifacts',{}).get(task,{})
        references=[p.artifact for p in binding.pipelines]
        synthetic=synthetic or any(a.origin=='synthetic_test_double'for a in references)
        authenticated=bool(references)and all(a.origin=='external_reference'and a.sha256==artifact.get('sha256')for a in references)
        authenticated=authenticated and artifact.get('loaded')is True
        tasks[task]={'task':task,'model_id':binding.configuration_id,
            'model_configuration_sha256':binding.configuration_sha256,'model_version_id':binding.model_version_id,
            'feature_set':binding.pipelines[0].feature_set,'processing':'sigmoid'if task=='ou'else'raw',
            'artifact_sha256':artifact.get('sha256')if authenticated else None,
            'artifact_evidence':'authenticated_at_execution'if authenticated else'unknown',
            'calibration_link_verified':loading.get('ou_base_link_verified')is True if task=='ou'else None,
            'output_sha256':digest(public_task(item,task))}
    return {'schema_version':'worker-processing-capture-v1','source':'same_worker_authenticated_load',
        'evidence_kind':'synthetic_test'if synthetic else'selected_model_execution',
        'input_sha256':request['input_sha256'],'input_binding_sha256':request['input_revision'],
        'candidate_sha256':request['input']['candidate_sha256'],'configuration_version':request['input']['configuration_version'],
        'dataset_version':request['input']['dataset_version'],'tasks':tasks}


def _sha(value):return isinstance(value,str)and re.fullmatch('[a-f0-9]{64}',value)is not None


def project_execution_processing(job,evidence,result,public):
    """Attach a captured worker result to its server-owned job, outside saving.

    The worker's policy binding and server execution input revision are different
    identities. Both are retained; neither is substituted for the other.
    """
    declaration=evidence.declaration
    context={'schema_version':'current-execution-processing-v1','execution_id':job['execution_id'],
        'provider_match_id':job['fixture']['provider_match_id'],'fixture':deepcopy(job['fixture']),
        'input_revision':job['revision'],'feature_snapshot_sha256':declaration.feature_snapshot_sha256,
        'configuration_version':declaration.configuration_version,'dataset_version':declaration.dataset_version,
        'input_binding_verified':False,'evidence_kind':'synthetic_test'if result.get('evidence_kind')=='synthetic_test'else'unknown',
        'source':'unverified','tasks':{}}
    capture=result.get('processing_capture')
    try:
        snapshot=declaration.snapshot;fixture=job['fixture']
        binding=execution_binding(evidence)
        linked=(evidence.provider_match_id==fixture['provider_match_id'] and evidence.provider_season_id==fixture['season_id']
            and (snapshot.fixture.season,snapshot.fixture.home_team_id,snapshot.fixture.away_team_id,snapshot.fixture.kickoff_at_utc.isoformat())==
                (fixture['season_label'],fixture['home_team']['canonical_team_id'],fixture['away_team']['canonical_team_id'],fixture['kickoff_at_utc'].replace('Z','+00:00')))
        valid=(type(capture)is dict and capture.get('schema_version')=='worker-processing-capture-v1'
            and capture.get('source')=='same_worker_authenticated_load'and linked
            and result.get('evidence_kind')in (None,'selected_model_execution','synthetic_test')
            and _sha(job['revision'])and _sha(declaration.feature_snapshot_sha256)
            and _sha(binding)
            and isinstance(declaration.dataset_version,str)and bool(declaration.dataset_version.strip())
            and isinstance(declaration.configuration_version,str)and bool(declaration.configuration_version.strip())
            and capture.get('evidence_kind')in ('synthetic_test','selected_model_execution')
            and capture.get('input_sha256')==digest(execution_input(evidence))
            and capture.get('input_binding_sha256')==binding==result.get('input_revision')
            and capture.get('candidate_sha256')==declaration.feature_snapshot_sha256
            and (capture.get('configuration_version'),capture.get('dataset_version'))==(declaration.configuration_version,declaration.dataset_version))
    except (AttributeError,KeyError,TypeError,ValueError):valid=False
    if valid:
        context.update(input_binding_verified=True,source='same_worker_authenticated_load',
            evidence_kind='synthetic_test'if result.get('evidence_kind')=='synthetic_test'else capture['evidence_kind'])
    for task,model in MODELS.items():
        item=public['tasks'][task];entry={'task':task,'state':'unverified','model_id':item['model_id'],
            'feature_set':'CS'if task=='goals'else'C','processing':item['processing'],
            'model_configuration_sha256':None,'model_version_id':None,'artifact_sha256':None,'artifact_evidence':'unknown',
            'source':'poisson_and_poisson_derived'if task=='goals'else'selected_classifier'}
        if item['status']=='unavailable':entry['state']='unavailable'
        elif context['evidence_kind']=='synthetic_test':entry['state']='synthetic'
        elif valid:
            raw_tasks=capture.get('tasks');raw=raw_tasks.get(task,{})if type(raw_tasks)is dict else{}
            if type(raw)is not dict:raw={}
            loading=result.get('loading');artifacts=loading.get('artifacts')if type(loading)is dict else None
            loaded=artifacts.get(task,{})if type(artifacts)is dict else{}
            if type(loaded)is not dict:loaded={}
            if item['model_id']!=model or declaration.configuration_version!='increment-1-v1':entry['state']='unsupported'
            elif (raw.get('task'),raw.get('model_id'),raw.get('processing'),raw.get('feature_set'))!=(task,model,'sigmoid'if task=='ou'else'raw',entry['feature_set']) or raw.get('output_sha256')!=digest(item) or item['reason']is not None or item['status']!='computed':
                entry['state']='inconsistent'
            elif (raw.get('artifact_evidence')=='authenticated_at_execution'and _sha(raw.get('artifact_sha256'))
                and loaded.get('loaded')is True and loaded.get('sha256')==raw['artifact_sha256']
                and (task!='ou'or raw.get('calibration_link_verified')is True)
                and _sha(raw.get('model_configuration_sha256'))and isinstance(raw.get('model_version_id'),str)and raw['model_version_id'].strip()):
                entry.update(state='recorded',artifact_evidence='authenticated_at_execution',artifact_sha256=raw['artifact_sha256'],
                    model_configuration_sha256=raw['model_configuration_sha256'],model_version_id=raw['model_version_id'])
        context['tasks'][task]=entry
    return context
