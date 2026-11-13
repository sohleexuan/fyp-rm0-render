"""FR42 bounded local version control. Metadata only; no operational default store.

No registration/promotion API. Qualification documents are server-pinned evidence,
never client claims. This does not change Gate/Phase6 or authorize real dispatch.
"""
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from threading import Lock

TASKS=('wdl','ou','goals')
MODELS={'wdl':'lr_wdl_C_raw','ou':'lr_ou_C_sigmoid','goals':'poisson_goals_CS_raw'}
MAX_EVENTS=128
MAX_STORE_BYTES=2_000_000


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',', ':'),ensure_ascii=False,allow_nan=False).encode('utf-8')


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()
GENESIS=digest([])

def sha(v):return isinstance(v,str) and re.fullmatch('[a-f0-9]{64}',v) is not None

def identifier(v):return isinstance(v,str) and re.fullmatch('[A-Za-z0-9_./-]{1,240}',v) is not None and '..' not in v

def instant(v):
    if not isinstance(v,str) or re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)',v) is None:return False
    try:return datetime.fromisoformat(v.replace('Z','+00:00')).utcoffset().total_seconds()==0
    except (ValueError,OverflowError):return False


class VersionError(ValueError):
    def __init__(self,code,status=409,reasons=()):self.code,self.status,self.reasons=code,status,list(reasons);super().__init__(code)


def binding_document(binding):
    """Exact existing TaskBinding declaration, not another model execution DTO."""
    return json.loads(canonical(asdict(binding)))


def make_binding(task,component,artifact_sha,selection_sha,columns):
    """Metadata projection of existing _contained_bindings declarations.

    The runtime compares this complete declaration with its actual TaskBindings
    BEFORE deserialization; these declarations alone confer no runtime trust.
    """
    artifact={'reference_id':'retained-'+task,'sha256':artifact_sha,
        'provenance_reference':'retained-selection-'+selection_sha,'origin':'external_reference'}
    components={'wdl':['lr_wdl_C_raw'],'ou':['lr_ou_C_raw'],
        'goals':['poisson_goals_CS_raw/home_goals','poisson_goals_CS_raw/away_goals']}[task]
    pipelines=[]
    for name in components:
        selector=[{'kind':'key','name':'models'},{'kind':'key','name':name.split('/')[-1]}] if task=='goals' else [{'kind':'key','name':'base_pipeline' if task=='ou' else 'model'}]
        selector += [{'kind':'attribute','name':'named_steps'},{'kind':'key','name':'preprocess'}]
        pipelines.append(dict(component_id=name,pipeline_id='retained-'+name,artifact=deepcopy(artifact),
            preprocessing_id='retained-preprocessing-'+name,fitted_preprocessing_sha256=None,
            feature_set='CS' if task=='goals' else 'C',raw_features=columns,
            transformed_features=columns+[n+'__missing' for n in columns],scale=True,missing_indicators=True,
            input_interface='fitted_pipeline_raw_features',fitted_state_binding=dict(binding_kind='artifact_contained',
                parent_artifact=deepcopy(artifact),component_kind='preprocessing',selector=selector)))
    calibration=None
    if task=='ou':
        base=pipelines[0]
        calibration=dict(component_id=MODELS[task],base_component_id=base['component_id'],base_pipeline_id=base['pipeline_id'],
            preprocessing_id=base['preprocessing_id'],calibration_id='retained-calibration-lr_ou_C_sigmoid',
            fitted_calibration_sha256=None,artifact=deepcopy(artifact),method='sigmoid',fitted_state_binding=dict(
                binding_kind='artifact_contained',parent_artifact=deepcopy(artifact),component_kind='calibration',selector=[{'kind':'key','name':'model'}]))
    return dict(task=task,configuration_id=MODELS[task],configuration_sha256=digest(component),
        model_version_id='retained-validation-selection-v1-'+selection_sha,pipelines=pipelines,
        class_mapping={'wdl':[[0,'H'],[1,'D'],[2,'A']],'ou':[[0,'Under'],[1,'Over']],'goals':[]}[task],calibration=calibration)


def candidate_versions(reader):
    """Read only existing fixed metadata; do not infer qualification from metrics."""
    from .admin_model_versions import FILES,obj
    loaded={key:reader._metadata(path) for key,path in FILES.items()}
    status=reader._status(loaded);manifest,state,manifest_sha=loaded['selection']
    _,feature_state,feature_sha=loaded['feature_configuration']
    _,evaluation_state,evaluation_sha=loaded['validation']
    if state!='valid' or not sha(manifest_sha):return []
    result=[]
    for record in status['records']:
        task=record['task']
        if task not in TASKS or record['model_id']!=MODELS[task]:continue
        component=obj(obj(manifest.get('selected_components')).get(task));cols=record['feature_columns']
        artifact_sha=obj(manifest.get('artifact_hashes')).get(task)
        if not sha(artifact_sha) or not cols:continue
        bound=make_binding(task,component,artifact_sha,manifest_sha,cols)
        config=dict(version=record['feature_configuration_version'],sha256=feature_sha if feature_state=='valid' else None,
            input_configuration_version='increment-1-v1',raw_features=cols,
            preprocessing_source_sha256=obj(obj(manifest.get('provenance')).get('source_and_config_hashes')).get('src/epl_models/preprocessing.py'),
            preprocessing_metadata_sha256=digest(manifest['preprocessing_metadata'][task])
                if isinstance(obj(manifest.get('preprocessing_metadata')).get(task),dict) and manifest['preprocessing_metadata'][task] else None)
        content=dict(binding=bound,feature_configuration=config,selection_manifest_sha256=manifest_sha,
            probability_processing='sigmoid' if task=='ou' else 'raw',output_source='poisson_and_poisson_derived' if task=='goals' else 'selected_classifier')
        fingerprint=digest(content)
        result.append(dict(version_id='selected-'+task+'-'+fingerprint[:24],task=task,content=content,content_sha256=fingerprint,
            selection_state='selected_development_candidate',review_state=manifest.get('status') if manifest.get('status')=='review_pending' else 'unknown',
            metadata_verified=record['metadata_state']=='valid',evaluation_reference=dict(id='validation-selection-v1',
                sha256=evaluation_sha if evaluation_state=='valid' and record['validation_state']=='valid' else None,stage='validation_selection'),
            qualification=None,approval=None,evidence_kind='retained_candidate'))
    return result


def binding_reasons(version):
    """Version compatibility, not artifact loading, fitting or evidence approval."""
    reasons=[]
    if isinstance(version,dict) and isinstance(version.get('content'),dict) and 'training' in version['content']:
        from .candidate_handoff import candidate_reasons
        return candidate_reasons(version)
    try:
        task=version['task'];content=version['content'];b=content['binding'];fc=content['feature_configuration'];pipes=b['pipelines']
        if task not in TASKS or b['task']!=task or b['configuration_id']!=MODELS[task]:reasons.append('TASK_CONFIGURATION_MISMATCH')
        if not identifier(version['version_id']) or digest(content)!=version['content_sha256']:reasons.append('VERSION_CONTENT_MISMATCH')
        if not sha(b['configuration_sha256']) or not identifier(b['model_version_id']):reasons.append('BINDING_INVALID')
        if not sha(content['selection_manifest_sha256']):reasons.append('SELECTION_EVIDENCE_UNVERIFIABLE')
        raw=fc['raw_features'];expected=25 if task=='goals' else 21
        if (fc['version']!='feature-sets-v1' or not sha(fc['sha256']) or not sha(fc['preprocessing_source_sha256'])
            or not sha(fc['preprocessing_metadata_sha256']) or fc['input_configuration_version']!='increment-1-v1'
            or len(raw)!=expected or len(set(raw))!=len(raw) or any(not identifier(c) for c in raw)):
            reasons.append('FEATURE_COMPATIBILITY_UNVERIFIED')
        expected_components={'wdl':['lr_wdl_C_raw'],'ou':['lr_ou_C_raw'],'goals':['poisson_goals_CS_raw/home_goals','poisson_goals_CS_raw/away_goals']}.get(task,[])
        if [p['component_id'] for p in pipes]!=expected_components:reasons.append('PIPELINE_TASK_MISMATCH')
        if b['class_mapping']!={'wdl':[[0,'H'],[1,'D'],[2,'A']],'ou':[[0,'Under'],[1,'Over']],'goals':[]}.get(task):reasons.append('CLASS_MAPPING_MISMATCH')
        for p in pipes:
            if p['raw_features']!=raw or p['transformed_features']!=raw+[c+'__missing' for c in raw] or p['feature_set']!=('CS' if task=='goals' else 'C') or p['scale'] is not True or p['missing_indicators'] is not True or p['input_interface']!='fitted_pipeline_raw_features':reasons.append('FEATURE_COMPATIBILITY_UNVERIFIED')
            if not sha(p['artifact']['sha256']) or p['fitted_state_binding']['parent_artifact']!=p['artifact'] or p['fitted_state_binding']['component_kind']!='preprocessing':reasons.append('BINDING_INVALID')
        if not pipes or len({p['artifact']['sha256'] for p in pipes})!=1:reasons.append('BINDING_INVALID')
        calibration=b['calibration']
        if task=='ou':
            base=pipes[0]
            if (content['probability_processing']!='sigmoid' or not isinstance(calibration,dict)
                or calibration['component_id']!='lr_ou_C_sigmoid' or calibration['method']!='sigmoid'
                or calibration['base_component_id']!=base['component_id'] or calibration['base_pipeline_id']!=base['pipeline_id']
                or calibration['preprocessing_id']!=base['preprocessing_id'] or calibration['artifact']!=base['artifact']
                or calibration['fitted_state_binding']['parent_artifact']!=base['artifact']):reasons.append('OU_BASE_CALIBRATION_MISMATCH')
        elif calibration is not None or content['probability_processing']!='raw':reasons.append('PROCESSING_TASK_MISMATCH')
        if content['output_source']!=('poisson_and_poisson_derived' if task=='goals' else 'selected_classifier'):reasons.append('PROCESSING_TASK_MISMATCH')
        if pipes:
            declaration=make_binding(task,{},pipes[0]['artifact']['sha256'],content['selection_manifest_sha256'],raw)
            declaration.update(configuration_sha256=b['configuration_sha256'],model_version_id=b['model_version_id'])
            if declaration!=b:reasons.append('BINDING_INVALID')
    except (KeyError,TypeError,ValueError,IndexError):reasons.append('BINDING_INVALID')
    return sorted(set(reasons))


class PinnedEvidence:
    """Server-injected captured documents with trusted expected content hashes.

    Hash equality authenticates a server-known document's identity, not a new
    human approval. No clients or metadata file paths can populate this store.
    """
    def __init__(self,documents=()):self._documents={key:(bytes(raw),expected) for key,raw,expected in documents}
    def captured(self,reference):
        """Server-pinned bytes only; no path resolution or document issuance."""
        if not isinstance(reference,dict):return None
        item=self._documents.get(reference.get('id'))
        if not item:return None
        raw,expected=item
        if not sha(expected) or len(raw)>65536 or hashlib.sha256(raw).hexdigest()!=expected or reference.get('sha256')!=expected:return None
        return raw
    def verifies(self,reference,version,kind,*,qualification_reference=None):
        if not isinstance(reference,dict):return False
        item=self._documents.get(reference.get('id'))
        if not item:return False
        raw,expected=item
        if not sha(expected) or hashlib.sha256(raw).hexdigest()!=expected or reference.get('sha256')!=expected:return False
        try:
            d=json.loads(raw);b=version['content']['binding']
            return (d['kind']==kind and d['status']==('approved' if kind=='activation_approval' else 'passed')
                and d['scope']=='local_development_task_activation_v1' and d['task']==version['task']
                and d['version_content_sha256']==version['content_sha256'] and d['configuration_sha256']==b['configuration_sha256']
                and d['artifact_sha256']==b['pipelines'][0]['artifact']['sha256'] and instant(d['recorded_at_utc'])
                and d['evaluation_sha256']==version['evaluation_reference']['sha256']
                and d['evaluation_stage']==version['evaluation_reference']['stage']=='validation_selection'
                and isinstance(d['reviewer'],str) and 0<len(d['reviewer'])<=128
                and (kind!='activation_approval' or d['qualification_sha256']==(qualification_reference or version['qualification'])['sha256']))
        except (KeyError,TypeError,ValueError,UnicodeError):return False


class ActivationStore:
    """One atomic event-chain file in an explicitly configured existing directory.

    Passive reads never create directories, lock files or an initial registry.
    The short exclusive file lock also serializes separate service instances.
    """
    def __init__(self,path):self.path=Path(path).absolute();self._lock=Lock()
    def _safe(self):
        for p in (self.path,*self.path.parents):
            if p.exists() and (p.is_symlink() or getattr(p.lstat(),'st_file_attributes',0)&0x400):raise VersionError('REGISTRY_UNAVAILABLE',503)
    def read(self):
        try:
            self._safe()
            if not self.path.exists():return dict(revision=GENESIS,events=[])
            with self.path.open('rb') as f:raw=f.read(MAX_STORE_BYTES+1)
            if len(raw)>MAX_STORE_BYTES:raise ValueError()
            d=json.loads(raw)
            if not isinstance(d,dict):raise ValueError()
            events=d['events'];revision=GENESIS
            if d['schema_version']!='task-activation-store-v1' or not isinstance(events,list) or len(events)>MAX_EVENTS:raise ValueError()
            for i,e in enumerate(events):
                if not isinstance(e,dict) or not isinstance(e.get('version'),dict):raise ValueError()
                if set(e) not in ({'sequence','previous_revision','task','version','administrator','activated_at_utc','event_sha256'},
                    {'sequence','previous_revision','task','version','administrator','activated_at_utc','event_sha256','review_snapshot'}):raise ValueError()
                from .review_pinning import valid_snapshot
                if 'review_snapshot' in e and not valid_snapshot(e['review_snapshot'],e['version']):raise ValueError()
                # References are later consumed by qualification checks. Reject
                # malformed retained containers/IDs here, without repairing them.
                version=e['version']
                for key in ('evaluation_reference','qualification','approval'):
                    reference=version[key]
                    if reference is None and key!='evaluation_reference':continue
                    if (not isinstance(reference,dict) or not identifier(reference.get('id'))
                        or not sha(reference.get('sha256'))):raise ValueError()
                content={k:v for k,v in e.items() if k!='event_sha256'}
                if (e['sequence']!=i+1 or e['previous_revision']!=revision or digest(content)!=e['event_sha256']
                    or e['task'] not in TASKS or e['version']['task']!=e['task'] or binding_reasons(e['version'])
                    or not instant(e['activated_at_utc']) or not isinstance(e['administrator'],str) or not 0<len(e['administrator'])<=128):raise ValueError()
                revision=e['event_sha256']
            if d['revision']!=revision:raise ValueError()
            return dict(revision=revision,events=events)
        except VersionError:raise
        except (OSError,ValueError,TypeError,KeyError):raise VersionError('REGISTRY_UNAVAILABLE',503) from None
    def _write(self,value):
        raw=canonical(value)
        if len(raw)>MAX_STORE_BYTES:raise VersionError('ACTIVATION_HISTORY_LIMIT')
        name=None
        try:
            with tempfile.NamedTemporaryFile(mode='wb',dir=self.path.parent,prefix='activation-',delete=False) as f:
                name=f.name;f.write(raw);f.flush();os.fsync(f.fileno())
            os.replace(name,self.path);name=None
        finally:
            if name is not None:
                try:Path(name).unlink()
                except OSError:pass
    def activate(self,version,expected_revision,administrator,at,*,review_snapshot=None):
        from .review_pinning import needs_review,valid_snapshot
        version=deepcopy(version);review_snapshot=deepcopy(review_snapshot)
        if binding_reasons(version):raise VersionError('BINDING_INVALID')
        if (review_snapshot is not None and not valid_snapshot(review_snapshot,version)
            or needs_review(version) and review_snapshot is None):raise VersionError('REVIEW_SNAPSHOT_INVALID')
        if not self._lock.acquire(blocking=False):raise VersionError('ACTIVATION_BUSY')
        fd=None;lock=self.path.with_name(self.path.name+'.lock')
        try:
            self._safe()
            try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            except FileExistsError:raise VersionError('ACTIVATION_BUSY') from None
            current=self.read()
            if current['revision']!=expected_revision:raise VersionError('STALE_REVISION')
            if len(current['events'])>=MAX_EVENTS:raise VersionError('ACTIVATION_HISTORY_LIMIT')
            event=dict(sequence=len(current['events'])+1,previous_revision=current['revision'],task=version['task'],
                version=deepcopy(version),administrator=administrator,activated_at_utc=at)
            if review_snapshot is not None:event['review_snapshot']=review_snapshot
            event['event_sha256']=digest(event)
            state=dict(schema_version='task-activation-store-v1',revision=event['event_sha256'],events=current['events']+[event])
            self._write(state)
            return deepcopy(event)
        except VersionError:raise
        except OSError:raise VersionError('ACTIVATION_PERSISTENCE_FAILED',503) from None
        finally:
            if fd is not None:
                os.close(fd)
                try:lock.unlink()
                except OSError:pass
            self._lock.release()


class ControlledModelService:
    def __init__(self,catalogue,*,enabled=False,activation_authorized=False,execution_authorized=False,store=None,evidence=None,clock=None,candidate_store=None,review_resolver=None,runtime_policy=None):
        if any(type(flag) is not bool for flag in (enabled,activation_authorized,execution_authorized)):raise ValueError('MODEL_CONTROL_FLAGS_INVALID')
        self.catalogue=catalogue;self.enabled=enabled;self.activation_authorized=activation_authorized
        self.execution_authorized=execution_authorized;self.store=store;self.evidence=evidence or PinnedEvidence()
        self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.candidate_store=candidate_store
        self.review_resolver=review_resolver
        self.runtime_policy=runtime_policy
    def versions(self):
        entries=deepcopy(self.catalogue())
        if self.candidate_store is not None:entries += [deepcopy(e['version']) for e in self.candidate_store.read()['entries']]
        if not isinstance(entries,list) or len(entries)>32 or len({v['version_id'] for v in entries})!=len(entries):raise VersionError('VERSION_CATALOGUE_INVALID',503)
        return entries
    def _assessment(self,v):
        compatibility=binding_reasons(v);reasons=list(compatibility)
        if isinstance(v.get('content'),dict) and 'training' in v['content']:reasons.append('TRAINING_CANDIDATE_AWAITING_REVIEW')
        if v.get('review_state')=='review_pending':reasons.append('SELECTION_REVIEW_PENDING')
        elif v.get('review_state')!='validated':reasons.append('QUALIFICATION_NOT_ESTABLISHED')
        if v.get('metadata_verified') is not True:reasons.append('BINDING_METADATA_UNVERIFIED')
        if not isinstance(v.get('evaluation_reference'),dict) or not sha(v['evaluation_reference'].get('sha256')):reasons.append('EVALUATION_EVIDENCE_MISSING')
        if not self.evidence.verifies(v.get('qualification'),v,'qualification'):reasons.append('QUALIFICATION_EVIDENCE_UNVERIFIABLE')
        if not self.evidence.verifies(v.get('approval'),v,'activation_approval'):reasons.append('APPROVAL_EVIDENCE_UNVERIFIABLE')
        review=None
        if v.get('task') in TASKS and isinstance(v.get('content'),dict) and 'training' in v['content']:
            from .wdl_candidate_review import WdlReviewResolver,empty_review
            if self.review_resolver is not None and not isinstance(self.review_resolver,WdlReviewResolver):raise VersionError('WDL_REVIEW_CONFIGURATION_INVALID',503)
            review=self.review_resolver.review(v,self.evidence) if self.review_resolver is not None else empty_review()
            if compatibility:
                review=empty_review();review['technical_inspection'].update(state='invalid',reason='WDL_REVIEW_EVIDENCE_INVALID')
            if not compatibility and review['qualification_decision']['state']=='passed':
                reasons=[r for r in reasons if r not in ('TRAINING_CANDIDATE_AWAITING_REVIEW','QUALIFICATION_NOT_ESTABLISHED','QUALIFICATION_EVIDENCE_UNVERIFIABLE')]
            if review['activation_approval']['state']=='approved':reasons=[r for r in reasons if r!='APPROVAL_EVIDENCE_UNVERIFIABLE']
            from .candidate_runtime_policy import configured_policy,WdlRuntimePolicy
            policy=self.runtime_policy if self.runtime_policy is not None else configured_policy()
            runtime=(dict(state='unsupported',reason='WDL_RUNTIME_NOT_CONFIGURED') if policy is None else
                policy.capability(v,review_resolver=self.review_resolver,evidence=self.evidence) if type(policy) is WdlRuntimePolicy else
                dict(state='unsupported',reason='WDL_RUNTIME_CONFIGURATION_INVALID'))
            review['runtime_support']=runtime
            if runtime['reason'] is not None:reasons.append(runtime['reason'])
            for field in ('technical_inspection','qualification_decision','activation_approval'):
                if review[field]['state']=='invalid':reasons.append(review[field]['reason'])
            review['activation_eligibility']=dict(state='blocked' if reasons else 'eligible',blocking_reasons=sorted(set(reasons)))
        return sorted(set(reasons)),review
    def reasons(self,v):return self._assessment(v)[0]
    def _review_snapshot(self,v,review):
        if (review is None or self.review_resolver is None or review['qualification_decision']['state']!='passed'
            or review['activation_approval']['state']!='approved'):return None
        return self.review_resolver.activation_snapshot(v,self.evidence)
    def _event_review_matches(self,event,version,review):
        from .review_pinning import needs_review
        if not needs_review(version) and 'review_snapshot' not in event:return True
        current=self._review_snapshot(version,review)
        return current is not None and canonical(current)==canonical(event.get('review_snapshot'))
    def status(self):
        candidates=[]
        for v in self.versions():
            why,review=self._assessment(v);item=dict(version=deepcopy(v),qualification_state='blocked' if why else 'validated',blocking_reasons=why)
            if review is not None:item['review']=review
            if review is not None:item['review_snapshot']=self._review_snapshot(v,review)
            candidates.append(item)
        state=self.store.read() if self.store else dict(revision=GENESIS,events=[])
        active={t:None for t in TASKS}
        known={c['version']['version_id']:c for c in candidates}
        for e in state['events']:
            candidate=known.get(e['version']['version_id'])
            why=['ACTIVE_BINDING_NO_LONGER_QUALIFIED'] if candidate is None or candidate['version']!=e['version'] else list(candidate['blocking_reasons'])
            if candidate is not None and not self._event_review_matches(e,candidate['version'],candidate.get('review')):
                why=sorted(set(why+['ACTIVE_REVIEW_REFERENCE_MISMATCH']))
            active[e['task']]=dict(version_id=e['version']['version_id'],content_sha256=e['version']['content_sha256'],
                event_sha256=e['event_sha256'],activated_at_utc=e['activated_at_utc'],
                qualification_current=not bool(why),blocking_reasons=why)
            if 'review_snapshot' in e:active[e['task']]['review_snapshot']=deepcopy(e['review_snapshot'])
        return dict(schema_version='controlled-model-versions-v1',enabled=self.enabled,
            activation_authorized=self.activation_authorized,execution_authorized=self.execution_authorized,
            registry_configured=self.store is not None,revision=state['revision'],candidates=candidates,active=active,
            events=list(reversed(state['events'])),history_limit=MAX_EVENTS,
            predictions_available=False,strict_snapshot_passed=False,publishable=False)
    def activate(self,task,version_id,expected_revision,administrator):
        if not self.enabled:raise VersionError('MODEL_CONTROL_DISABLED',403)
        if not self.activation_authorized:raise VersionError('ACTIVATION_NOT_AUTHORIZED',403)
        if self.store is None:raise VersionError('REGISTRY_NOT_CONFIGURED',503)
        v=next((v for v in self.versions() if v['version_id']==version_id),None)
        if v is None:raise VersionError('VERSION_NOT_KNOWN',404)
        if v['task']!=task:raise VersionError('TASK_CONFIGURATION_MISMATCH')
        why,review=self._assessment(v)
        if why:raise VersionError('VERSION_NOT_QUALIFIED',409,why)
        at=self.clock().isoformat()
        if not instant(at) or not isinstance(administrator,str) or not 0<len(administrator)<=128:raise VersionError('ACTIVATION_IDENTITY_INVALID')
        snapshot=self._review_snapshot(v,review)
        return dict(committed=True,event=self.store.activate(v,expected_revision,administrator,at,review_snapshot=snapshot))
    def resolve(self,feature_names,configuration_version):
        if not self.enabled:return None
        if not self.execution_authorized:raise VersionError('CONTROLLED_EXECUTION_NOT_AUTHORIZED')
        if self.store is None:raise VersionError('REGISTRY_NOT_CONFIGURED')
        state=self.store.read();events={e['task']:e for e in state['events']};active={t:e['version'] for t,e in events.items()};known={v['version_id']:v for v in self.versions()}
        if set(active)!=set(TASKS):raise VersionError('ELIGIBLE_ACTIVE_BINDING_MISSING')
        for task,v in active.items():
            if known.get(v['version_id'])!=v:raise VersionError('ACTIVE_BINDING_NO_LONGER_QUALIFIED')
            why,review=self._assessment(v)
            if not self._event_review_matches(events[task],v,review):raise VersionError('ACTIVE_REVIEW_REFERENCE_MISMATCH')
            if why:raise VersionError('ACTIVE_BINDING_NO_LONGER_QUALIFIED')
            fc=v['content']['feature_configuration']
            if fc['input_configuration_version']!=configuration_version or not set(fc['raw_features'])<=set(feature_names):raise VersionError('INPUT_VERSION_INCOMPATIBLE')
        return execution_pin_from_events(state)


def execution_pin_from_events(state):
    """Pure frozen association, not admission or evidence/activation authorization."""
    events={e['task']:deepcopy(e) for e in state['events']}
    if set(events)!=set(TASKS):raise VersionError('ELIGIBLE_ACTIVE_BINDING_MISSING')
    pin=dict(schema_version='execution-version-pin-v1',registry_revision=state['revision'],tasks={t:e['version'] for t,e in events.items()})
    if any('review_snapshot' in e for e in events.values()):
        pin.update(schema_version='execution-version-pin-v2',activation_events=events)
    pin['pin_sha256']=digest(pin)
    return verify_pin(pin)


def verify_pin(pin):
    from .review_pinning import needs_review,valid_snapshot
    try:
        if not isinstance(pin,dict) or pin.get('schema_version') not in ('execution-version-pin-v1','execution-version-pin-v2'):raise ValueError()
        v2=pin['schema_version']=='execution-version-pin-v2'
        keys={'schema_version','registry_revision','tasks','pin_sha256'}|({'activation_events'} if v2 else set())
        if v2 and 'runtime_binding' in pin:keys.add('runtime_binding')
        if (set(pin)!=keys or len(canonical(pin))>MAX_STORE_BYTES or not sha(pin['registry_revision'])
            or set(pin['tasks'])!=set(TASKS) or digest({k:v for k,v in pin.items() if k!='pin_sha256'})!=pin['pin_sha256']
            or any(v.get('task')!=task or binding_reasons(v) for task,v in pin['tasks'].items())):raise ValueError()
        if not v2:
            if any(needs_review(v) for v in pin['tasks'].values()):raise ValueError()
        else:
            events=pin['activation_events']
            if type(events) is not dict or set(events)!=set(TASKS) or not any('review_snapshot' in e for e in events.values()):raise ValueError()
            sequences=[]
            for task,e in events.items():
                required={'sequence','previous_revision','task','version','administrator','activated_at_utc','event_sha256'}
                if type(e) is not dict or set(e) not in (required,required|{'review_snapshot'}):raise ValueError()
                if (e['task']!=task or canonical(e['version'])!=canonical(pin['tasks'][task])
                    or digest({k:v for k,v in e.items() if k!='event_sha256'})!=e['event_sha256'] or not sha(e['previous_revision'])
                    or type(e['sequence']) is not int or not 1<=e['sequence']<=MAX_EVENTS
                    or not instant(e['activated_at_utc']) or not isinstance(e['administrator'],str) or not 0<len(e['administrator'])<=128):raise ValueError()
                if needs_review(e['version']) and 'review_snapshot' not in e:raise ValueError()
                if 'review_snapshot' in e and not valid_snapshot(e['review_snapshot'],e['version']):raise ValueError()
                sequences.append(e['sequence'])
            if len(set(sequences))!=len(sequences) or max(events.values(),key=lambda e:e['sequence'])['event_sha256']!=pin['registry_revision']:raise ValueError()
            if 'runtime_binding' in pin:
                from .candidate_runtime_policy import reference_shape
                if not reference_shape(pin['runtime_binding'],pin):raise ValueError()
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError):raise VersionError('EXECUTION_VERSION_PIN_INVALID') from None
    return pin


def check_runtime_bindings(pin,bindings):
    verify_pin(pin)
    actual={b.task:binding_document(b) for b in bindings}
    if actual!={t:v['content']['binding'] for t,v in pin['tasks'].items()}:raise VersionError('PINNED_RUNTIME_BINDING_MISMATCH')

def pin_result_association(pin):
    """Worker/parent metadata echo for the same complete immutable pin."""
    verify_pin(pin)
    result=dict(version_pin_sha256=pin['pin_sha256'])
    if pin['schema_version']=='execution-version-pin-v2':result['activation_events_sha256']=digest(pin['activation_events'])
    if 'runtime_binding' in pin:result['runtime_binding_sha256']=digest(pin['runtime_binding'])
    return result

def verify_execution_result(pin,result):
    """No outputs from a worker with a different complete binding may be saved."""
    verify_pin(pin)
    from .execution_processing import public_task
    try:
        if any('training' in v['content'] for v in pin['tasks'].values()) and 'runtime_binding' not in pin:raise ValueError()
        if any(result.get(k)!=v for k,v in pin_result_association(pin).items()):raise ValueError()
        if 'runtime_binding' in pin:
            from .candidate_runtime_policy import runtime_association
            if result['loading']['candidate_runtime']!=runtime_association(pin):raise ValueError()
        for task,v in pin['tasks'].items():
            b=v['content']['binding'];item=result['tasks'][task];capture=result['processing_capture']['tasks'][task]
            if (item['model_id']!=b['configuration_id'] or item['processing']!=v['content']['probability_processing']
                or capture['model_configuration_sha256']!=b['configuration_sha256'] or capture['model_version_id']!=b['model_version_id']
                or capture['model_id']!=b['configuration_id'] or capture['artifact_sha256']!=b['pipelines'][0]['artifact']['sha256']
                or result['loading']['artifacts'][task]['sha256']!=capture['artifact_sha256']
                or result['loading']['artifacts'][task]['loaded'] is not True
                or capture['output_sha256']!=digest(public_task(item,task))
                or task=='ou' and (capture['calibration_link_verified'] is not True or result['loading']['ou_base_link_verified'] is not True)):
                raise ValueError()
    except (KeyError,TypeError,ValueError):raise VersionError('PINNED_EXECUTION_BINDING_MISMATCH') from None
