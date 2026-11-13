"""Task review metadata only, retaining the original WDL evidence/wire formats.

One explicit binding per task; no filesystem, science or inspection entry point.

Bindings and captured bytes are explicitly injected by trusted server composition.
No operational binding or decision is shipped. Historical source maps are compared
with their reviewed identities, never replaced with hashes of current code.
"""
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
import re

from .controlled_models import canonical, digest, identifier, instant, sha

ROLES={'authorization','result','receipt','worker','controller','claim','started','settings'}
LIMITS={'result':1_000_000,'authorization':65536,'controller':65536,'worker':8192,
        'receipt':8192,'claim':8192,'started':8192,'settings':1024,'manifest':262144,'disabled_settings':1024}
OPERATIONS={name:1 for name in ('load_attempted','load_completed','batch_attempted','batch_completed',
    'pipeline_prediction_attempted','pipeline_prediction_completed','estimator_prediction_attempted',
    'estimator_prediction_completed','metric_attempted','metric_completed','metric_label_encoding_attempted',
    'metric_label_encoding_completed','preprocess_transform_attempted','preprocess_transform_completed',
    'scaler_transform_attempted','scaler_transform_completed')}
OPERATIONS.update(fit_attempted=0,serialization_attempted=0)
CHECKS={name:True for name in ('envelope','graph','preprocessing','classes','probabilities','metrics','state_unchanged')}
UNSUPPORTED='TRAINING_CANDIDATE_RUNTIME_UNSUPPORTED'
RESTORED_SETTINGS_SHA256='911ba4836ad5128ac7873fb6fed30a020205c029f78f07235adf9171807a10fb'


class ReviewError(ValueError):
    pass


def require(value):
    if not value:raise ReviewError('WDL_REVIEW_EVIDENCE_INVALID')


def parse(raw,limit):
    require(type(raw) is bytes and len(raw)<=limit)
    def pairs(items):
        result={}
        for k,v in items:
            require(k not in result);result[k]=v
        return result
    def reject(_):raise ReviewError('WDL_REVIEW_EVIDENCE_INVALID')
    try:
        value=json.loads(raw,object_pairs_hook=pairs,parse_constant=reject)
        stack=[(value,0)];nodes=0
        while stack:
            item,depth=stack.pop();nodes+=1
            require(depth<=48 and nodes<=50000)
            if isinstance(item,dict):stack.extend((v,depth+1) for v in item.values())
            elif isinstance(item,list):stack.extend((v,depth+1) for v in item)
            elif type(item) is float:require(math.isfinite(item))
        require(type(value) is dict);return value
    except (ValueError,TypeError,UnicodeError,RecursionError):raise ReviewError('WDL_REVIEW_EVIDENCE_INVALID') from None


def integer(value,expected=None):
    return type(value) is int and (value==expected if expected is not None else value>0)


def moment(value):
    require(instant(value));return datetime.fromisoformat(value.replace('Z','+00:00'))


def clean_resource_diagnostics(audit,resource,refusal):
    """Successful authenticated schemas have NO retained denials or losses.

    A bool compares equal to zero in Python; exact integer checks are required.
    Failure diagnostics are retained by their original producer, never repaired
    or normalized by this read-only bridge.
    """
    require(type(audit) is dict and set(audit)=={'schema_version','denied','first_denial','records','denials',
        'dropped','recording_errors','counts_saturated','truncated','diagnostic_complete'}
        and audit['schema_version']=='wdl-runtime-audit-observation-v2'
        and audit['denied'] is False and audit['diagnostic_complete'] is True
        and audit['truncated'] is audit['counts_saturated'] is False
        and audit['first_denial'] is None and audit['records']==[]
        and all(integer(audit[k],0) for k in ('denials','dropped','recording_errors')))
    require(type(resource) is dict and set(resource)=={'schema_version','entered','restored','denied','sources'}
        and resource['schema_version']=='wdl-runtime-resource-access-v1'
        and resource['entered'] is resource['restored'] is True and resource['denied'] is False)
    require(type(refusal) is dict and set(refusal)=={'schema_version','denied','marker_flags','first_refusal','records',
        'refusal_observations','dropped','recording_errors','counts_saturated','truncated','diagnostic_complete'}
        and refusal['schema_version']=='resource-refusal-observation-v1' and len(canonical(refusal))<=16384
        and refusal['denied'] is refusal['counts_saturated'] is refusal['truncated'] is False
        and refusal['diagnostic_complete'] is True and refusal['first_refusal'] is None and refusal['records']==[]
        and all(integer(refusal[k],0) for k in ('refusal_observations','dropped','recording_errors'))
        and type(refusal['marker_flags']) is dict and set(refusal['marker_flags'])=={'resource','resource_audit','checked'}
        and all(x is False for x in refusal['marker_flags'].values()))


def hook_difference(diff):
    """Authenticate shape AND actual deltas; a label alone grants no admission."""
    require(type(diff) is dict and set(diff)=={'schema_version','diagnostic_complete','scope','hooks_restored','profile','path_open','meta_path','monitoring'}
        and diff['schema_version']=='wdl-runtime-hook-difference-v1' and diff['diagnostic_complete'] is True
        and diff['scope']=='profile_path_open_meta_path_monitoring_owners_and_global_event_masks'
        and type(diff['hooks_restored']) is bool)
    for name in ('profile','path_open'):
        field=diff[name]
        require(type(field) is dict and set(field)=={'changed','before','after'} and field['changed'] is False
            and type(field['before']) is str and field['before']==field['after'] and len(field['before'])<=200)
    monitor=diff['monitoring']
    require(type(monitor) is dict and set(monitor)=={'available','slots'} and monitor['available'] is True
        and type(monitor['slots']) is list and len(monitor['slots'])==6)
    for index,slot in enumerate(monitor['slots']):
        require(type(slot) is dict and set(slot)=={'slot','owner_changed','events_changed','before_occupied','after_occupied','before_events','after_events'}
            and integer(slot['slot'],index) and slot['owner_changed'] is slot['events_changed'] is False
            and type(slot['before_occupied']) is bool and slot['before_occupied'] is slot['after_occupied']
            and type(slot['before_events']) is type(slot['after_events']) is int
            and 0<=slot['before_events']==slot['after_events']<2**32)
    meta=diff['meta_path']
    require(type(meta) is dict and set(meta)=={'before_count','after_count','truncated','added','removed','retained_order_changed','before_order','after_order'}
        and all(type(meta[k]) is int and 0<=meta[k]<=64 for k in ('before_count','after_count'))
        and meta['truncated'] is meta['retained_order_changed'] is False)
    for side in ('before','after'):
        order=meta[side+'_order']
        require(type(order) is list and len(order)==meta[side+'_count'] and len(set(order))==len(order)
            and all(type(x) is str and re.fullmatch(r'finder_(?:0|[1-9][0-9]?)',x) for x in order))
    for key in ('added','removed'):
        require(type(meta[key]) is list and len(meta[key])<=64)
        for record in meta[key]:
            require(type(record) is dict and set(record)=={'token','position','label'}
                and type(record['token']) is str and re.fullmatch(r'finder_(?:0|[1-9][0-9]?)',record['token'])
                and type(record['position']) is int and 0<=record['position']<64
                and type(record['label']) is str and len(record['label'])<=200)
    return meta


def combined_diagnostics(result,manifest):
    """Separate guard restoration, certified initialization and tail validation.

    Original raw meta_path changes are evidence, not a false 'unchanged' claim.
    Only the captured guard's exact six source and one appended identity match;
    additions/removals/reorder or other hook changes fail closed.
    """
    clean_resource_diagnostics(result['audit'],result['resource_binding'],result['resource_refusal'])
    files=manifest['files'];sources=manifest['runtime_sources']
    require(type(files) is dict and files and all(type(k) is str and sha(v) for k,v in files.items())
        and type(sources) is dict and sources and all(type(k) is str and sha(v) for k,v in sources.items())
        and all(files.get(k.replace('/',':',1))==v for k,v in sources.items()))
    guard_role='development:apps/replay-api/src/fyp_replay_api/candidate_runtime_sources.py'
    six_role='runtime:Lib/site-packages/six.py'
    require(manifest['guard_sha256']==files.get(guard_role)=='83c0199ebb0d9c3e6ae716b5f90d41a5802501e17c4cb703af55783152668ab3'
        and files.get(six_role)=='c51c91f703d3d4b3696c923cb5fec213e05e75d9215393befac7f2fa6a3904df')
    resource_roles={'consumer':'runtime:Lib/site-packages/numpy/testing/_private/utils.py',
        'estimator':'runtime:Lib/site-packages/sklearn/utils/_repr_html/estimator.py',
        'estimator_css':'runtime:Lib/site-packages/sklearn/utils/_repr_html/estimator.css',
        'params_css':'runtime:Lib/site-packages/sklearn/utils/_repr_html/params.css',
        'metadata':'stdlib:importlib/metadata/__init__.py','zipfile':'stdlib:zipfile/__init__.py',
        'zip_path':'stdlib:zipfile/_path/__init__.py','pathlib':'stdlib:pathlib.py'}
    require(result['resource_binding']['sources']=={k:files[v] for k,v in resource_roles.items()})
    meta=hook_difference(result['hook_difference']);report=result['guard_report']
    require(type(report) is dict and set(report)=={'schema_version','guard_hooks_restored','meta_path_unchanged','hook_difference','dependency_initialization','admitted','reason'}
        and report['schema_version']=='runtime-initialization-hooks-v1' and report['guard_hooks_restored'] is True
        and report['admitted'] is True and report['reason'] is None and type(report['meta_path_unchanged']) is bool)
    part=report['hook_difference'];dependency=report['dependency_initialization']
    require(type(part) is dict and set(part)=={'meta_path_unchanged','before_count','after_count','added','removed','retained_order_changed','profile_changed','path_open_changed','monitoring_changed'}
        and all(part[k] is False for k in ('retained_order_changed','profile_changed','path_open_changed','monitoring_changed'))
        and type(part['meta_path_unchanged']) is bool
        and all(type(part[k]) is int and part[k]==meta[k] for k in ('before_count','after_count')))
    for key in ('added','removed'):
        require(type(part[key]) is list and len(part[key])==len(meta[key]))
        for a,b in zip(part[key],meta[key]):
            require(type(a) is dict and set(a)=={'identity','position'} and type(a['identity']) is type(a['position']) is int
                and 0<=a['identity']<=127 and a['position']==b['position'] and 'finder_'+str(a['identity'])==b['token'])
    require(type(dependency) is dict and set(dependency)=={'authenticated','source','source_sha256'} and type(dependency['authenticated']) is bool)
    unchanged=meta['before_order']==meta['after_order']
    require(part['meta_path_unchanged'] is report['meta_path_unchanged'] is unchanged
        and result['hook_difference']['hooks_restored'] is unchanged)
    if dependency['authenticated']:
        require(dependency['source']=='runtime/Lib/site-packages/six.py' and dependency['source_sha256']==files[six_role]
            and not unchanged and meta['removed']==[] and len(meta['added'])==1
            and meta['after_count']==meta['before_count']+1
            and meta['after_order'][:-1]==meta['before_order']
            and meta['added'][0]==dict(token=meta['after_order'][-1],position=meta['before_count'],label='six._SixMetaPathImporter'))
    else:require(dependency['source'] is dependency['source_sha256'] is None and unchanged and meta['added']==meta['removed']==[])
    validation=result['validation']
    require(type(validation) is dict and set(validation)=={'schema_version','context_sha256','status','checks_completed','diagnostics_after_validation','hook_observation'}
        and validation['schema_version']=='task-artifact-validation-v1' and sha(validation['context_sha256'])
        and validation['status']=='passed' and validation['checks_completed'] is validation['diagnostics_after_validation'] is True)
    tail=validation['hook_observation']
    require(type(tail) is dict and set(tail)=={'schema_version','difference','diagnostic_errors','diagnostic_complete'}
        and tail['schema_version']=='wdl-runtime-hook-observation-v1' and tail['diagnostic_complete'] is True and tail['diagnostic_errors']==[])
    final=hook_difference(tail['difference'])
    require(tail['difference']['hooks_restored'] is True and final['added']==final['removed']==[]
        and final['before_order']==final['after_order']==meta['after_order'])


def combined_metrics(result,version,manifest):
    require(manifest['tolerances']==dict(probability_atol=1e-12,probability_rtol=0,metric_atol=1e-12,metric_rtol=0,state_atol=0,state_rtol=0))
    for task in ('ou','goals'):
        job=manifest['versions'][task]['content']['training']['job'];outputs=job['outputs']
        reference=outputs['assessments']['sigmoid'] if task=='ou' else outputs['metrics']
        observed=result['metrics'][task]
        require(type(observed) is dict and set(observed)==set(reference))
        for k,ref in reference.items():
            require(observed[k] is None if ref is None else type(observed[k]) in (int,float)
                and math.isfinite(observed[k]) and abs(observed[k]-ref)<=1e-12)


@dataclass(frozen=True)
class WdlReviewBinding:
    """Explicit reviewed identity, NOT hashes discovered from installed files."""
    version_id:str
    content_sha256:str
    association:dict
    authorization_scope:dict
    origins_sha256:str
    controller_argv:tuple
    references:dict
    qualification:dict|None=None
    approval:dict|None=None


def empty_review():
    def missing():return dict(state='missing',reference=None,reason=None)
    return dict(schema_version='wdl-candidate-review-v1',
        technical_inspection=dict(state='not_configured',reason='WDL_REVIEW_NOT_CONFIGURED',evidence=None,
            capture_sha256=None,fitted_state_sha256=None,completed_at_utc=None),
        qualification_decision=missing(),activation_approval=missing(),binding_sha256=None,
        runtime_support=dict(state='unsupported',reason=UNSUPPORTED),
        activation_eligibility=dict(state='blocked',blocking_reasons=[UNSUPPORTED]))


class WdlReviewResolver:
    def __init__(self,bindings=(),documents=()):
        # Capture caller-owned mutable structures once; later mutation cannot repin.
        bindings=list(bindings);documents=list(documents)
        self._bindings={b.version_id:deepcopy(b) for b in bindings}
        self._documents={key:(bytes(raw),expected) for key,raw,expected in documents}
        scopes={(b.authorization_scope.get('action'),b.association.get('task') if b.association.get('schema_version')=='task-artifact-inspection-binding-v1' else None) for b in bindings}
        if len(self._bindings)>3 or len(scopes)!=len(bindings) or len(self._bindings)!=len(bindings) or len(self._documents)!=len(documents):raise ValueError('WDL_REVIEW_SCOPE_INVALID')

    def _document(self,reference,role):
        require(type(reference) is dict and set(reference)=={'id','sha256'} and
            identifier(reference['id']) and sha(reference['sha256']))
        item=self._documents.get(reference['id']);require(item is not None)
        raw,expected=item
        require(sha(expected) and expected==reference['sha256'] and hashlib.sha256(raw).hexdigest()==expected)
        return parse(raw,LIMITS[role])

    def _technical(self,v,b):
        if b.association.get('schema_version')=='task-artifact-inspection-binding-v1':return self._combined_task_inspection(v,b)
        task=v['task'];require(task in ('wdl','ou','goals'))
        require(v['version_id']==b.version_id and
            digest(v['content'])==v['content_sha256']==b.content_sha256 and set(b.references)==ROLES)
        require(v['review_state']=='awaiting_review' and v['qualification'] is None and v['approval'] is None)
        docs={role:self._document(b.references[role],role) for role in ROLES}
        result=docs['result'];receipt=docs['receipt'];worker=docs['worker'];controller=docs['controller']
        auth=docs['authorization'];claim=docs['claim'];started=docs['started'];settings=docs['settings']
        a=result['association'];subject=a['subject'];job=v['content']['training']['job'];s=job['plan'];out=job['outputs']
        require(canonical(a)==canonical(b.association) and canonical(auth['scope'])==canonical(b.authorization_scope))
        require(auth['schema_version']==task+'-candidate-inspection-approval-v1' and auth['status']=='authorized_once'
            and type(auth['authorized_identity']) is str and 0<len(auth['authorized_identity'])<=200 and instant(auth['recorded_at_utc']))
        require(auth['scope']['action']==task+'_candidate_technical_inspection_only' and auth['scope']['candidate_state']=='awaiting_review')
        require(auth['scope']['subject']==subject and auth['scope']['limits']==a['limits'] and
            auth['scope']['tolerances']==a['tolerances'] and auth['tool_sources']==a['tool_sources'])
        require(a['approval_sha256']==b.references['authorization']['sha256'] and
            subject['candidate_id']==v['version_id'] and subject['content_sha256']==v['content_sha256'])
        require(subject['job_id']==job['job_id'] and subject['request_id']==job['request_id'] and
            subject['plan_sha256']==job['plan_sha256']==digest(s) and
            v['content']['training']['job_record_sha256']==digest(job))
        require(subject['artifact_sha256']==out['artifact_sha256']==v['content']['binding']['pipelines'][0]['artifact']['sha256'] and
            subject['evaluation_sha256']==out['evaluation_sha256']==v['evaluation_reference']['sha256'] and
            out['evaluation_id']==v['evaluation_reference']['id'] and v['evaluation_reference']['stage']=='validation_selection')
        from .candidate_handoff import artifact_layout
        mapping={'wdl':[[0,'H'],[1,'D'],[2,'A']],'ou':[[0,'Under'],[1,'Over']],'goals':[]}[task]
        require(s['task']==task and s['selected_model_id']=={'wdl':'lr_wdl_C_raw','ou':'lr_ou_C_sigmoid','goals':'poisson_goals_CS_raw'}[task]
            and s['processing']==('sigmoid' if task=='ou' else 'raw') and
            v['content']['binding']['configuration_sha256']==s['configuration_sha256'] and
            canonical(v['content']['binding']['class_mapping'])==canonical(mapping) and
            v['content']['feature_configuration']['raw_features']==s['feature_names'] and len(s['feature_names'])==(25 if task=='goals' else 21) and
            v['content']['artifact_resolution']==artifact_layout(task))
        if task!='wdl':require(result['state_protocol']=='task-fitted-primitive-v1')
        require(subject['binding_sha256']==digest(s['execution_source_binding']))
        for name in s['input_hashes']:require(subject[name+'_sha256']==s['input_hashes'][name])
        require(sha(subject['manifest_sha256']) and sha(subject['qualification_sha256']))
        # The complete expected association/scope authenticates all historical
        # source paths/digests, runtime inventory, namespace and metric-source pins.
        require(type(a['sources']) is dict and a['sources'] and all(sha(h) for h in a['sources'].values()) and
            type(a['tool_sources']) is dict and a['tool_sources'] and all(sha(h) for h in a['tool_sources'].values()))
        require(type(auth['scope']['inventory']) is dict and auth['scope']['inventory'] and
            type(result['origins']) is dict and result['origins'] and digest(result['origins'])==b.origins_sha256)
        capture=digest(a)
        require(result['schema_version']==task+'-candidate-technical-inspection-v1' and
            result['capture_sha256']==receipt['capture_sha256']==claim['capture_sha256']==started['capture_sha256']==capture)
        require(receipt['result_sha256']==b.references['result']['sha256'] and
            receipt['candidate_id']==claim['candidate_id']==v['version_id'] and
            claim['schema_version']==task+'-inspection-claim-v1' and integer(claim['parent_pid']) and
            type(claim['nonce']) is str and len(claim['nonce'])==64)
        for d in (receipt,result):require(d['technical_pass'] is True and d['publishable'] is False and d['qualification'] is None and d['approval'] is None)
        operations=inspection_operations(task);checks=inspection_checks(task)
        require(type(result['operations']) is dict and set(result['operations'])==set(operations) and
            all(integer(result['operations'][k],expected) for k,expected in operations.items()))
        require(type(result['checks']) is dict and set(result['checks'])==set(checks) and all(v is True for v in result['checks'].values()))
        require(sha(result['state_before']) and result['state_before']==result['state_after'])
        # Actual successful schema has no separate guard snapshot. No numerical
        # metrics or row probabilities are recomputed or exposed by this verifier.
        require(controller['exit_confirmed'] is True and controller['pipes_collected'] is True and
            integer(controller['returncode'],0) and integer(controller['cli_invocations'],1) and
            integer(controller['owned_cli_references_remaining'],0) and controller['settings_restored'] is True and
            controller['timed_out'] is False and controller['original_error'] is None and controller['cleanup_errors']==[])
        require(worker['exit_confirmed'] is True and worker['pipes_collected'] is True and worker['cleanup_confirmed'] is True and
            integer(worker['returncode'],0) and worker['primary_error'] is None and worker['cleanup_errors']==[] and worker['pipe_errors']==[])
        require(integer(worker['worker_limit_seconds'],120) and integer(controller['worker_limit_seconds'],120) and
            integer(controller['preflight_limit_seconds'],30) and integer(controller['cli_timeout_seconds'],280))
        require(controller['argv']==list(b.controller_argv) and controller['argv'][-3:]==['--candidate-id',v['version_id'],'--execute-once'])
        require(controller['approval_sha256']==a['approval_sha256'] and
            controller['execution_settings_sha256']==b.references['settings']['sha256'] and
            controller['final_settings_sha256']==RESTORED_SETTINGS_SHA256 and
            set(settings)=={'enabled','authorized','approval_sha256'} and settings['enabled'] is True and
            settings['authorized'] is True and settings['approval_sha256']==a['approval_sha256'])
        for process in (worker,controller):
            require(integer(process['pid']) and type(process['duration_seconds']) in (int,float) and
                math.isfinite(process['duration_seconds']) and process['duration_seconds']>=0)
        require(moment(auth['recorded_at_utc'])<=moment(controller['started_at_utc'])<=moment(claim['claimed_at_utc'])<=
            moment(started['started_at_utc'])<=moment(receipt['completed_at_utc'])<=moment(controller['completed_at_utc']))
        proof=dict(schema_version='wdl-review-evidence-binding-v1' if task=='wdl' else 'task-review-evidence-binding-v1',candidate_id=v['version_id'],content_sha256=v['content_sha256'],
            job_id=job['job_id'],request_id=job['request_id'],job_record_sha256=digest(job),plan_sha256=job['plan_sha256'],
            configuration_sha256=s['configuration_sha256'],feature_names=s['feature_names'],class_mapping=mapping,
            processing=s['processing'],artifact_sha256=out['artifact_sha256'],evaluation=deepcopy(v['evaluation_reference']),
            input_hashes=deepcopy(s['input_hashes']),manifest_sha256=subject['manifest_sha256'],
            execution_source_binding_sha256=subject['binding_sha256'],source_qualification_sha256=subject['qualification_sha256'],
            historical_references=deepcopy(s['execution_source_binding']['content']['historical_references']),
            historical_limitations=deepcopy(s['execution_source_binding']['content']['historical_limitations']),
            capture_sha256=capture,authorization_scope_sha256=digest(auth['scope']),
            origins_sha256=b.origins_sha256,fitted_state_sha256=result['state_before'],inspection=deepcopy(b.references))
        if task!='wdl':proof.update(task=task,state_protocol='task-fitted-primitive-v1',artifact_resolution=artifact_layout(task))
        return proof

    def _combined_task_inspection(self,v,b):
        """Read-only bridge from one isolated two-artifact check, not an approval."""
        task=v['task'];a=b.association
        roles={'authorization','manifest','result','controller','claim','settings','disabled_settings'}
        require(task in ('ou','goals') and a['task']==task and set(b.references)==roles and v['version_id']==b.version_id
            and digest(v['content'])==v['content_sha256']==b.content_sha256 and v['review_state']=='awaiting_review'
            and v['qualification'] is v['approval'] is None)
        d={role:self._document(b.references[role],role) for role in roles}
        auth,m,r,controller,claim,settings,closed=(d[k] for k in ('authorization','manifest','result','controller','claim','settings','disabled_settings'))
        require(m['schema_version']=='task-artifact-verification-prepared-v1' and m['status']=='PREPARED_NOT_EXECUTED'
            and canonical(m['versions'][task])==canonical(v) and a['manifest_sha256']==b.references['manifest']['sha256']
            and a['versions_sha256']==digest(m['versions']) and a['source_capture_sha256']==b.origins_sha256)
        require(auth['schema_version']=='wdl-guarded-loader-approval-v1' and auth['status']=='authorized_once'
            and type(auth['authorized_identity']) is str and 0<len(auth['authorized_identity'])<=200
            and not any(ord(ch)<32 for ch in auth['authorized_identity'])
            and canonical(auth['scope'])==canonical(b.authorization_scope)
            and auth['scope']['action']=='isolated_new_task_artifact_verification_only'
            and auth['scope']['manifest_sha256']==a['manifest_sha256'] and auth['scope']['versions_sha256']==a['versions_sha256']
            and auth['scope']['limits']==m['limits'] and auth['scope']['tolerances']==m['tolerances']
            and auth['scope']['business_execution'] is False and integer(auth['scope']['qualification_issuance'],0)
            and integer(auth['scope']['activation_events'],0))
        require(m['limits']['model_loads']==3 and m['limits']['wdl_rows']==1 and m['limits']['ou_rows']==m['limits']['goals_rows']==184
            and m['limits']['fit_calls']==m['limits']['serialization_calls']==0)
        request=r['request'];require(request==controller['request']==claim['request']
            and request['manifest_sha256']==a['manifest_sha256'] and request['approval_sha256']==b.references['authorization']['sha256']
            and request['plan_sha256']==auth['scope']['plan_sha256'] and request['capture_sha256']==a['source_capture_sha256']==r['source_capture_sha256'])
        require(settings==dict(enabled=True,authorized=True,approval_sha256=request['approval_sha256'],manifest_sha256=request['manifest_sha256'],plan_sha256=request['plan_sha256'])
            and closed=={**settings,'enabled':False,'authorized':False,'approval_sha256':None})
        require(r['schema_version']=='task-artifact-verification-result-v1' and r['phase']=='completed' and r['primary_error'] is None
            and r['diagnostic_errors']==[] and r['business_runtime_qualification'] is r['activation'] is None and r['publishable'] is False
            and r['operations']==m['expected_operations'] and all(type(n) is int for n in r['operations'].values())
            and r['budget_cleanup_confirmed'] is True and r['contracts']==dict(wdl=1,ou=184,goals=184))
        combined_diagnostics(r,m)
        combined_metrics(r,v,m)
        require(sha(a['validation_context_sha256']) and a['validation_context_sha256']==r['validation']['context_sha256'])
        require(controller['outcome']=='task_artifact_verification_passed' and integer(controller['controller_invocations'],1)
            and integer(controller['worker_launch_attempts'],1) and integer(controller['owned_references_remaining'],0)
            and controller['settings_restored'] is True and controller['cleanup_confirmed'] is controller['final_cleanup_confirmed'] is True
            and controller['primary_transport_error'] is None and controller['retention_errors']==controller['cleanup_errors']==[]
            and controller['worker_argv']==list(b.controller_argv) and claim['parent_pid']==controller['controller_pid'])
        process=controller['process'];require(integer(process['returncode'],0) and process['exit_confirmed'] is True
            and process['pipes_collected'] is process['cleanup_confirmed'] is True and process['pipe_errors']==process['cleanup_errors']==[]
            and process['primary_error'] is None and process['streams_closed']==dict.fromkeys(('stdin','stdout','stderr'),True)
            and all(process['streams_closed'][k] is True for k in ('stdin','stdout','stderr'))
            and type(process['output_truncated']) is dict and set(process['output_truncated'])=={'stdout','stderr'}
            and all(x is False for x in process['output_truncated'].values()))
        stage=r['stage_observation']
        require(stage['schema_version']=='task-artifact-stage-summary-v1' and stage['diagnostic_complete'] is stage['ended'] is True
            and stage['request_sha256']==digest(request) and integer(stage['attempted'],26) and integer(stage['written'],26)
            and stage['truncated'] is False and stage['observation_errors']==[]
            and type(r['duration_seconds']) in (int,float) and math.isfinite(r['duration_seconds']) and 0<=r['duration_seconds']<=m['limits']['worker_seconds']
            and type(controller['duration_seconds']) in (int,float) and math.isfinite(controller['duration_seconds'])
            and 0<=controller['duration_seconds']<=m['limits']['controller_seconds'])
        require(r['state']['before']==r['state']['after'] and r['state']['object_links_unchanged'] is True
            and sha(r['state']['before'][task]) and r['state']['protocols'][task]=='task-fitted-primitive-v1'
            and r['metric_reference_sha256'][task]==v['evaluation_reference']['sha256'])
        job=v['content']['training']['job'];spec=job['plan'];out=job['outputs']
        require(r['loading']['artifacts'][task]['sha256']==out['artifact_sha256'] and r['loading']['artifacts'][task]['loaded'] is True
            and r['processing'][task]==('fitted_sigmoid' if task=='ou' else 'raw'))
        require(moment(auth['recorded_at_utc'])<=moment(claim['claimed_at_utc'])<=moment(controller['started_at_utc'])<=moment(controller['completed_at_utc']))
        return dict(schema_version='task-artifact-review-evidence-binding-v1',task=task,candidate_id=v['version_id'],content_sha256=v['content_sha256'],
            job_id=job['job_id'],request_id=job['request_id'],job_record_sha256=digest(job),plan_sha256=job['plan_sha256'],
            configuration_sha256=spec['configuration_sha256'],processing=spec['processing'],input_hashes=deepcopy(spec['input_hashes']),
            artifact_sha256=out['artifact_sha256'],evaluation=deepcopy(v['evaluation_reference']),capture_sha256=a['source_capture_sha256'],
            fitted_state_sha256=r['state']['before'][task],state_protocol='task-fitted-primitive-v1',sources_sha256=digest(m['runtime_sources']),
            inspection=deepcopy(b.references),validation_context_sha256=a['validation_context_sha256'])

    def review(self,version,evidence):
        result=empty_review();binding=self._bindings.get(version['version_id'])
        if binding is None:return result
        try:
            proof=self._technical(version,binding)
            combined=binding.association.get('schema_version')=='task-artifact-inspection-binding-v1'
            receipt=self._document(binding.references['controller' if combined else 'receipt'],'controller' if combined else 'receipt')
            result['binding_sha256']=digest(proof)
            result['technical_inspection']=dict(state='passed',reason=None,
                evidence={k:deepcopy(binding.references[('controller' if k=='receipt' else 'result' if k=='worker' else k) if combined else k]) for k in ('receipt','result','worker','controller')},
                capture_sha256=proof['capture_sha256'],fitted_state_sha256=proof['fitted_state_sha256'],completed_at_utc=receipt['completed_at_utc'])
        except (ReviewError,KeyError,TypeError,ValueError,AttributeError,IndexError,OverflowError):
            result['technical_inspection'].update(state='invalid',reason='WDL_REVIEW_EVIDENCE_INVALID');return result
        for field,reference,kind in [('qualification_decision',binding.qualification,'qualification'),('activation_approval',binding.approval,'activation_approval')]:
            if reference is None:continue
            code='WDL_QUALIFICATION_INVALID' if kind=='qualification' else 'WDL_ACTIVATION_APPROVAL_INVALID'
            try:
                require(type(reference) is dict and set(reference)=={'id','sha256'} and identifier(reference['id']) and sha(reference['sha256']))
                raw=evidence.captured(reference)
                document=parse(raw,65536)
                require(evidence.verifies(reference,version,kind,qualification_reference=binding.qualification))
                require(canonical(document['wdl_review_binding' if version['task']=='wdl' else 'task_review_binding'])==canonical(proof) and
                    type(document['reviewer']) is str and not any(ord(c)<32 for c in document['reviewer']))
                require(moment(document['recorded_at_utc'])>=moment(receipt['completed_at_utc']))
                if kind=='activation_approval':require(result['qualification_decision']['state']=='passed')
                result[field]=dict(state='passed' if kind=='qualification' else 'approved',reference=deepcopy(reference),reason=None)
            except (ReviewError,KeyError,TypeError,ValueError,AttributeError,UnicodeError,RecursionError):
                result[field]=dict(state='invalid',reference=None,reason=code)
        return result

    def activation_snapshot(self,version,evidence):
        """No decision can be supplied by a client or an unverified projection."""
        from .review_pinning import snapshot_from_authenticated_review
        return snapshot_from_authenticated_review(version,self.review(version,evidence))


def inspection_operations(task):
    result=deepcopy(OPERATIONS)
    if task=='goals':
        for name in ('pipeline_prediction','estimator_prediction','preprocess_transform','scaler_transform'):
            for state in ('attempted','completed'):result[name+'_'+state]=2
        for state in ('attempted','completed'):result['metric_label_encoding_'+state]=0
    return result


def inspection_checks(task):
    result=deepcopy(CHECKS)
    if task=='ou':result['calibration_base_link']=True
    if task=='goals':result['independent_components']=True
    return result
