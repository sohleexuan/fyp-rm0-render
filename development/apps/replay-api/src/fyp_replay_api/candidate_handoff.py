"""Explicit FR43 -> FR42 metadata handoff. No loading, approval or default writes."""
from copy import deepcopy
from datetime import datetime,timezone
import json
import os
from .controlled_models import (ActivationStore,VersionError,TASKS,MODELS,GENESIS,canonical,digest,sha,instant,make_binding)
from .schemas import CORE_FEATURES,SHOT_FEATURES
from .wdl_training import uuid
from .wdl_training_contract import TrainingError,read_pinned,require_wdl_spec
from .ou_training_contract import require_ou_spec
from .poisson_training_contract import require_poisson_spec
from .training_source_binding import binding_reasons as source_reasons

LIMIT=16
FILENAMES={'wdl':'wdl.joblib','ou':'ou.joblib','goals':'goals.joblib'}
REQUIRES={'wdl':require_wdl_spec,'ou':require_ou_spec,'goals':require_poisson_spec}


def artifact_layout(task):
    if task not in TASKS:raise VersionError('CANDIDATE_BINDING_INVALID')
    return dict(format='job-owned-'+task+'-v1',filename=FILENAMES[task],kind='goals' if task=='goals' else 'classifier',
        variant='sigmoid' if task=='ou' else 'raw',
        model_selectors=[['models','home_goals'],['models','away_goals']] if task=='goals' else [['model']],
        base_selector=['base_pipeline'] if task=='ou' else None,
        output_order=['H','D','A'] if task=='wdl' else [0,1] if task=='ou' else None,
        target_columns=['home_goals','away_goals'] if task=='goals' else None)


def training_binding(job):
    s=job['plan'];task=s['task'];jid=job['job_id'];out=job['outputs']
    b=make_binding(task,{},out['artifact_sha256'],s['selection_sha256'],s['feature_names'])
    artifact=dict(reference_id=out['artifact_id'],sha256=out['artifact_sha256'],
        provenance_reference='training-plan-'+job['plan_sha256'],origin='external_reference')
    b.update(configuration_sha256=s['configuration_sha256'],model_version_id='training-'+jid)
    for p in b['pipelines']:
        p.update(pipeline_id='training-'+jid+'-'+p['component_id'],preprocessing_id='training-preprocessing-'+jid+'-'+p['component_id'],artifact=deepcopy(artifact))
        p['fitted_state_binding']['parent_artifact']=deepcopy(artifact)
    if task=='ou':
        p=b['pipelines'][0];c=b['calibration']
        c.update(base_pipeline_id=p['pipeline_id'],preprocessing_id=p['preprocessing_id'],calibration_id='training-calibration-'+jid,artifact=deepcopy(artifact))
        c['fitted_state_binding']['parent_artifact']=deepcopy(artifact)
    return b


def job_reasons(job):
    try:
        s=job['plan'];task=s['task']
        if task not in TASKS:return ['CANDIDATE_BINDING_INVALID']
        if job['state']!='succeeded' or job['cleanup_confirmed'] is not True or job['outputs'] is None:return ['CANDIDATE_JOB_INCOMPLETE']
        REQUIRES[task](s)
        columns=list(CORE_FEATURES+(SHOT_FEATURES if task=='goals' else ()))
        if (s['feature_names']!=columns or digest(s)!=job['plan_sha256'] or not uuid(job['job_id']) or not uuid(job['request_id'])
            or not isinstance(job['administrator'],str) or not 0<len(job['administrator'])<=128
            or any(ord(c)<32 for c in job['administrator'])
            or not all(instant(job[k]) for k in ('created_at_utc','started_at_utc','completed_at_utc'))
            or not datetime.fromisoformat(job['created_at_utc'].replace('Z','+00:00'))<=datetime.fromisoformat(job['started_at_utc'].replace('Z','+00:00'))<=datetime.fromisoformat(job['completed_at_utc'].replace('Z','+00:00'))):raise ValueError()
        if source_reasons(s):return ['CANDIDATE_LINEAGE_UNVERIFIED']
        o=job['outputs'];jid=job['job_id']
        if (o['artifact_id']!='training-'+jid+'-'+task or o['evaluation_id']!='training-'+jid+'-evaluation'
            or not all(sha(o[k]) for k in ('artifact_sha256','evaluation_sha256'))
            or o['qualification']!='awaiting_review' or o['artifact_sha256']==s['selected_artifact_sha256']
            or s['evidence_kind'] not in ('synthetic_test','authorized_training_inputs')
            or any(not sha(h) for h in s['input_hashes'].values())):raise ValueError()
        if task=='ou':
            from .ou_training_adapter import calibration_binding
            if o['processing']!='sigmoid' or o['calibration_binding']!=calibration_binding(s,jid,o['artifact_sha256']):raise ValueError()
        if task=='goals':
            from .poisson_training_adapter import model_binding
            if o['processing']!='raw' or o['model_binding']!=model_binding(s,jid,o['artifact_sha256']):raise ValueError()
        return []
    except (KeyError,TypeError,ValueError,IndexError,AttributeError):return ['CANDIDATE_BINDING_INVALID']


def candidate_version(job):
    reasons=job_reasons(job)
    if reasons:raise VersionError(reasons[0])
    s=job['plan'];task=s['task'];out=job['outputs'];sources=s['execution_source_binding']['content']['sources']
    content=dict(binding=training_binding(job),selection_manifest_sha256=s['selection_sha256'],
        probability_processing=s['processing'],output_source='poisson_and_poisson_derived' if task=='goals' else 'selected_classifier',
        feature_configuration=dict(version='feature-sets-v1',sha256=s['feature_configuration_sha256'],input_configuration_version='increment-1-v1',
            raw_features=s['feature_names'],preprocessing_source_sha256=sources['src/epl_models/preprocessing.py'],
            preprocessing_metadata_sha256=None,fitted_state_evidence='artifact_contained_uninspected'),
        artifact_resolution=artifact_layout(task),training=dict(job=deepcopy(job),job_record_sha256=digest(job)))
    h=digest(content)
    return dict(version_id='training-'+task+'-'+h[:24],task=task,content=content,content_sha256=h,
        selection_state='unselected_training_candidate',review_state='awaiting_review',metadata_verified=True,
        evaluation_reference=dict(id=out['evaluation_id'],sha256=out['evaluation_sha256'],stage='validation_selection'),
        qualification=None,approval=None,evidence_kind='synthetic_test' if s['evidence_kind']=='synthetic_test' else 'training_candidate')


def candidate_reasons(version):
    try:
        job=version['content']['training']['job']
        if version!=candidate_version(job):return ['CANDIDATE_BINDING_INVALID']
        return []
    except (KeyError,TypeError,ValueError,VersionError):return ['CANDIDATE_BINDING_INVALID']


class CandidateStore(ActivationStore):
    """Append-only candidate receipts, using the existing atomic file/lock conventions."""
    def read(self):
        try:
            self._safe()
            if not self.path.exists():return dict(revision=GENESIS,entries=[])
            with self.path.open('rb') as f:raw=f.read(2_000_001)
            if len(raw)>2_000_000:raise ValueError()
            d=json.loads(raw);entries=d['entries'];revision=GENESIS;ids=set()
            if d['schema_version']!='training-candidate-handoffs-v1' or not isinstance(entries,list) or len(entries)>LIMIT:raise ValueError()
            for i,e in enumerate(entries):
                if not isinstance(e,dict) or not isinstance(e.get('version'),dict):raise ValueError()
                job=e['version']['content']['training']['job'];jid=job['job_id']
                if (set(e)!={'sequence','previous_revision','event_sha256','administrator','retained_at_utc','version'}
                    or e['sequence']!=i+1 or e['previous_revision']!=revision or digest({k:v for k,v in e.items() if k!='event_sha256'})!=e['event_sha256']
                    or candidate_reasons(e['version']) or jid in ids or not instant(e['retained_at_utc'])
                    or not isinstance(e['administrator'],str) or not 0<len(e['administrator'])<=128 or any(ord(c)<32 for c in e['administrator'])):raise ValueError()
                ids.add(jid);revision=e['event_sha256']
            if d['revision']!=revision:raise ValueError()
            return dict(revision=revision,entries=entries)
        except (VersionError,OSError,ValueError,TypeError,KeyError,AttributeError):raise VersionError('CANDIDATE_STORE_UNAVAILABLE',503) from None
    def retain(self,capture,administrator,at):
        if not self._lock.acquire(blocking=False):raise VersionError('CANDIDATE_HANDOFF_BUSY')
        fd=None;lock=self.path.with_name(self.path.name+'.lock')
        try:
            self._safe()
            try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            except FileExistsError:raise VersionError('CANDIDATE_HANDOFF_BUSY') from None
            state=self.read();version=capture();jid=version['content']['training']['job']['job_id']
            previous=next((e for e in state['entries'] if e['version']['content']['training']['job']['job_id']==jid),None)
            if previous:
                if previous['version']!=version:raise VersionError('CANDIDATE_HANDOFF_CONFLICT')
                return dict(committed=True,reused=True,entry=deepcopy(previous))
            if len(state['entries'])>=LIMIT:raise VersionError('CANDIDATE_HISTORY_LIMIT')
            if not instant(at) or not isinstance(administrator,str) or not 0<len(administrator)<=128 or any(ord(c)<32 for c in administrator):raise VersionError('CANDIDATE_IDENTITY_INVALID')
            e=dict(sequence=len(state['entries'])+1,previous_revision=state['revision'],version=version,administrator=administrator,retained_at_utc=at)
            e['event_sha256']=digest(e)
            try:self._write(dict(schema_version='training-candidate-handoffs-v1',revision=e['event_sha256'],entries=state['entries']+[e]))
            except VersionError as error:
                if error.code=='ACTIVATION_HISTORY_LIMIT':raise VersionError('CANDIDATE_HISTORY_LIMIT') from None
                raise
            return dict(committed=True,reused=False,entry=deepcopy(e))
        except VersionError:raise
        except Exception:raise VersionError('CANDIDATE_PERSISTENCE_FAILED',503) from None
        finally:
            if fd is not None:
                os.close(fd)
                try:lock.unlink()
                except OSError:pass
            self._lock.release()


class CandidateHandoffService:
    def __init__(self,services,*,store=None,enabled=False,authorized=False,clock=None):
        if type(enabled) is not bool or type(authorized) is not bool:raise ValueError('CANDIDATE_MODE_INVALID')
        self.services=services;self.store=store;self.enabled=enabled;self.authorized=authorized
        self.clock=clock or (lambda:datetime.now(timezone.utc))
    def _jobs(self):
        # Stored records only, never adopt a worker or use mutable held completion.
        stores={str(s.store.file.path):s.store for s in self.services.values() if s.store is not None}
        if len(stores)>1:raise VersionError('CANDIDATE_TRAINING_SCOPE_MISMATCH',503)
        try:return next(iter(stores.values())).read() if stores else []
        except TrainingError:raise VersionError('CANDIDATE_JOB_UNVERIFIED',503) from None
    def status(self):
        reasons=[]
        if not self.enabled:reasons.append('CANDIDATE_HANDOFF_DISABLED')
        if not self.authorized:reasons.append('CANDIDATE_HANDOFF_NOT_AUTHORIZED')
        if self.store is None:reasons.append('CANDIDATE_STORE_NOT_CONFIGURED')
        state=self.store.read() if self.store else dict(revision=GENESIS,entries=[])
        jobs=[]
        for j in reversed(self._jobs()):
            why=job_reasons(j);o=j.get('outputs') or {}
            jobs.append(dict(job_id=j['job_id'],task=j['plan']['task'],state=j['state'],
                artifact_id=o.get('artifact_id'),evaluation_id=o.get('evaluation_id'),blocking_reasons=why))
        return dict(schema_version='training-candidate-handoff-v1',enabled=self.enabled,authorized=self.authorized,
            store_configured=self.store is not None,blocking_reasons=reasons,jobs=jobs,entries=list(reversed(state['entries'])),
            revision=state['revision'],history_limit=LIMIT,predictions_available=False,strict_snapshot_passed=False,publishable=False)
    def _capture(self,task,job_id,artifact_id,evaluation_id):
        job=next((j for j in self._jobs() if j['job_id']==job_id),None)
        if job is None:raise VersionError('CANDIDATE_JOB_UNKNOWN',404)
        version=candidate_version(job);o=job['outputs']
        if job['plan']['task']!=task or o['artifact_id']!=artifact_id or o['evaluation_id']!=evaluation_id:raise VersionError('CANDIDATE_OUTPUT_MISMATCH')
        s=self.services.get(task)
        if s is None or s.store is None:raise VersionError('CANDIDATE_JOB_UNVERIFIED')
        try:
            stage=s.store.stage(job_id);verified=s._verify(job['plan'],stage,job_id)
            if verified!=o:raise ValueError()
            artifact=read_pinned(stage/FILENAMES[task],o['artifact_sha256'])
            evaluation=read_pinned(stage/'evaluation.json',o['evaluation_sha256'])
        except (TrainingError,OSError,ValueError):raise VersionError('CANDIDATE_OUTPUT_MISMATCH') from None
        return version,artifact,evaluation
    def retain(self,task,job_id,artifact_id,evaluation_id,administrator):
        if not self.enabled:raise VersionError('CANDIDATE_HANDOFF_DISABLED')
        if not self.authorized:raise VersionError('CANDIDATE_HANDOFF_NOT_AUTHORIZED')
        if self.store is None:raise VersionError('CANDIDATE_STORE_NOT_CONFIGURED',503)
        return self.store.retain(lambda:self._capture(task,job_id,artifact_id,evaluation_id)[0],administrator,self.clock().isoformat())
    def capture_candidate(self,version_id):
        """Byte resolution, not deserialization/qualification; fixed server-owned paths."""
        if self.store is None:raise VersionError('CANDIDATE_STORE_NOT_CONFIGURED')
        v=next((e['version'] for e in self.store.read()['entries'] if e['version']['version_id']==version_id),None)
        if v is None:raise VersionError('VERSION_NOT_KNOWN',404)
        j=v['content']['training']['job'];o=j['outputs'];captured,raw,evaluation=self._capture(j['plan']['task'],j['job_id'],o['artifact_id'],o['evaluation_id'])
        if captured!=v:raise VersionError('CANDIDATE_HANDOFF_CONFLICT')
        return deepcopy(v),raw,evaluation
