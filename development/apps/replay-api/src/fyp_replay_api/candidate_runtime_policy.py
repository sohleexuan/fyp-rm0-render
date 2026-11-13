"""Server-owned candidate runtime authority; WDL wire formats remain compatible.

Metadata/hash operations only. Neither a request pin nor observed file hashes
can qualify code. Historical inspection identities are never repinned here.
"""
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime,timezone
import hashlib
import importlib.metadata
import os
from pathlib import Path
import platform
import re
import stat
import sys

from .controlled_models import canonical,digest,sha,instant,verify_pin,VersionError,PinnedEvidence,binding_reasons
from .wdl_candidate_review import parse,ReviewError

APP_PREFIX='development/apps/replay-api/src/fyp_replay_api/'
# Reached local imports, including the immutable candidate validator's contracts.
APPLICATION=('__init__.py','model_runtime.py','preview_worker.py','preview_process.py','execution_processing.py',
    'controlled_models.py','review_pinning.py','development_preview.py','candidate_runtime_policy.py','candidate_runtime_sources.py','candidate_runtime_initialization.py',
    'candidate_runtime_graph.py','wdl_candidate_review.py','candidate_handoff.py','schemas.py',
    'wdl_training.py','wdl_training_contract.py','wdl_training_adapter.py','training_source_binding.py',
    'wdl_pilot_policy.py','ou_training_contract.py','poisson_training_contract.py')
ORIGINAL=('src/epl_models/__init__.py','src/epl_models/preprocessing.py','src/epl_models/features.py',
    'src/epl_models/metrics.py','src/epl_models/poisson.py','src/epl_pipeline/__init__.py','src/epl_pipeline/features.py',
    'src/epl_prediction/__init__.py','src/epl_prediction/prospective_startup.py','src/epl_prediction/prospective_contracts.py',
    'src/epl_prediction/prospective_adapter.py','src/epl_prediction/serialization.py','src/epl_prediction/contracts.py',
    'src/epl_prediction/errors.py','src/epl_prediction/bundle.py','src/epl_prediction/prediction.py',
    'config/experiments/feature_sets-v1.json','reports/increment2-v1/published/selection_manifest-v1.json',
    'reports/increment2-v1/published/selection_review_freeze-v1.json')
RUNTIME_SOURCES=('Lib/site-packages/numpy/__init__.py','Lib/site-packages/pandas/__init__.py','Lib/site-packages/scipy/__init__.py',
    'Lib/site-packages/sklearn/__init__.py','Lib/site-packages/joblib/__init__.py','Lib/site-packages/threadpoolctl.py','Lib/site-packages/pydantic/__init__.py',
    'Lib/site-packages/sklearn/linear_model/_logistic.py','Lib/site-packages/sklearn/preprocessing/_data.py',
    'Lib/site-packages/sklearn/pipeline.py','Lib/site-packages/sklearn/base.py','Lib/site-packages/sklearn/utils/validation.py',
    'Lib/site-packages/joblib/numpy_pickle.py','Lib/site-packages/six.py')
SOURCES={APP_PREFIX+n for n in APPLICATION}|{'original/'+n for n in ORIGINAL}|{'runtime/'+n for n in RUNTIME_SOURCES}
MODULES=('numpy','pandas','scipy','sklearn','joblib','threadpoolctl','pydantic',
    'sklearn.linear_model._logistic','sklearn.preprocessing._data','sklearn.pipeline','sklearn.base','sklearn.utils.validation','joblib.numpy_pickle')
CRITICAL_MODULES=dict(zip(MODULES[7:],RUNTIME_SOURCES[7:]))
MODULE_SOURCES=dict(zip(MODULES,RUNTIME_SOURCES))
REFERENCE_FIELDS={'schema_version','policy_reference','policy_content_sha256','base_pin_sha256',
    'candidate_id','content_sha256','review_snapshot_sha256','source_capture_sha256','artifact_identity'}
CAPABILITY_REASONS=frozenset(('WDL_RUNTIME_DISABLED','WDL_RUNTIME_NOT_AUTHORIZED','WDL_RUNTIME_POLICY_UNVERIFIED',
    'WDL_RUNTIME_REVIEW_PENDING','WDL_RUNTIME_POLICY_EXPIRED','WDL_RUNTIME_POLICY_INVALID',
    'WDL_RUNTIME_CANDIDATE_MISMATCH','WDL_RUNTIME_REVIEW_UNVERIFIED','WDL_RUNTIME_REVIEW_MISMATCH',
    'WDL_RUNTIME_SOURCE_MAP_INVALID','WDL_RUNTIME_NAMESPACE_MISMATCH','WDL_RUNTIME_MODULE_ORIGIN_MISMATCH',
    'WDL_RUNTIME_VERSION_INCOMPATIBLE','WDL_RUNTIME_FILE_UNAVAILABLE','WDL_RUNTIME_UNSAFE_PATH',
    'WDL_RUNTIME_FILE_CHANGED','WDL_RUNTIME_BYTES_MISMATCH','WDL_RUNTIME_INVENTORY_MISMATCH'))


class RuntimePolicyError(ValueError):pass


def require(value,code='WDL_RUNTIME_POLICY_INVALID'):
    if not value:raise RuntimePolicyError(code)


def configured_policy():
    """Trusted server composition seam. No environment/request policy or default."""
    from .model_application import configured_application
    application=configured_application()
    return None if application is None else application.policy


def safe_path(path):
    path=Path(path).absolute()
    for p in (path,*path.parents):
        if p.exists() or p.is_symlink():
            require(not p.is_symlink() and not getattr(p.lstat(),'st_file_attributes',0)&0x400,'WDL_RUNTIME_UNSAFE_PATH')
    return path


def identity(st):
    # Match the retained inspection reader. Windows st_ctime can differ between
    # path and handle queries immediately after creation; it is not a stable ID.
    return {n:int(getattr(st,n)) for n in ('st_dev','st_ino','st_size','st_mtime_ns')}


def read_exact(path,expected,limit):
    p=safe_path(path)
    try:
        require(stat.S_ISREG(p.stat().st_mode),'WDL_RUNTIME_UNSAFE_PATH')
        # Descriptor reads remain real during nested captured-source contexts;
        # Path.open is reserved there for late authenticated config-buffer reads.
        with open(p,'rb') as f:
            before=identity(os.fstat(f.fileno()));require(before==identity(p.stat()),'WDL_RUNTIME_FILE_CHANGED')
            raw=f.read(limit+1);after=identity(os.fstat(f.fileno()))
        safe_path(p)
        require(before==after==identity(p.stat()),'WDL_RUNTIME_FILE_CHANGED')
        require(0<len(raw)<=limit and sha(expected) and hashlib.sha256(raw).hexdigest()==expected,'WDL_RUNTIME_BYTES_MISMATCH')
        return raw,before
    except OSError:raise RuntimePolicyError('WDL_RUNTIME_FILE_UNAVAILABLE') from None


@dataclass(frozen=True)
class RuntimeRoots:
    development:Path
    original:Path
    runtime:Path
    jobs:Path

    def document(self):return {k:str(Path(v).absolute()) for k,v in vars(self).items()}


def _single_reference_shape(value,pin,task):
    """Structural pin check only. The worker separately authenticates authority."""
    try:
        v=pin['tasks'][task];r=value['policy_reference'];a=value['artifact_identity']
        return (type(value) is dict and set(value)==REFERENCE_FIELDS and len(canonical(value))<=4096
            and value['schema_version']=='wdl-runtime-capture-v1' and type(r) is dict and set(r)=={'id','sha256'}
            and isinstance(r['id'],str) and 0<len(r['id'])<=240 and sha(r['sha256'])
            and all(sha(value[k]) for k in ('policy_content_sha256','base_pin_sha256','source_capture_sha256','review_snapshot_sha256'))
            and value['candidate_id']==v['version_id'] and value['content_sha256']==v['content_sha256']
            and value['review_snapshot_sha256']==digest(pin['activation_events'][task]['review_snapshot'])
            and type(a) is dict and set(a)=={'st_dev','st_ino','st_size','st_mtime_ns'}
            and all(type(n) is int and n>=0 for n in a.values()) and 0<a['st_size']<=16_000_000
            and value['base_pin_sha256']==digest({k:v for k,v in pin.items() if k not in ('pin_sha256','runtime_binding')}))
    except (KeyError,TypeError,ValueError):return False


def training_tasks(pin):
    return {t for t,v in pin['tasks'].items() if 'training' in v['content']}


def reference_shape(value,pin):
    try:
        tasks=training_tasks(pin)
        if value.get('schema_version')=='wdl-runtime-capture-v1':
            return tasks=={'wdl'} and _single_reference_shape(value,pin,'wdl')
        return (type(value) is dict and set(value)=={'schema_version','base_pin_sha256','tasks'}
            and value['schema_version']=='task-runtime-capture-v1' and bool(tasks) and tasks!={'wdl'}
            and value['base_pin_sha256']==digest({k:v for k,v in pin.items() if k not in ('pin_sha256','runtime_binding')})
            and type(value['tasks']) is dict and set(value['tasks'])==tasks
            and all(_single_reference_shape(r,pin,t) for t,r in value['tasks'].items()))
    except (KeyError,TypeError,ValueError,AttributeError):return False


def runtime_association(pin):
    ref=pin['runtime_binding']
    if ref['schema_version']=='wdl-runtime-capture-v1':
        return dict(binding_sha256=digest(ref),policy_reference=deepcopy(ref['policy_reference']),
            policy_content_sha256=ref['policy_content_sha256'],state_verified=True)
    return dict(binding_sha256=digest(ref),tasks={t:dict(policy_reference=deepcopy(r['policy_reference']),
        policy_content_sha256=r['policy_content_sha256'],state_verified=True) for t,r in ref['tasks'].items()})


class WdlRuntimePolicy:
    def __init__(self,roots,reference,raw,*,review_resolver,evidence,enabled=False,authorized=False,clock=None,task_authorities=()):
        require(type(roots) is RuntimeRoots and type(enabled) is bool and type(authorized) is bool)
        self.roots=roots;self.reference=deepcopy(reference);self.raw=bytes(raw)
        self.resolver=review_resolver;self.evidence=evidence;self.enabled=enabled;self.authorized=authorized
        self.clock=clock or (lambda:datetime.now(timezone.utc))
        authorities=list(task_authorities)
        require(len(authorities)<=2 and all(t in ('ou','goals') for t,_,_ in authorities))
        self.task_authorities={t:(deepcopy(r),bytes(b)) for t,r,b in authorities}
        require(len(self.task_authorities)==len(authorities))


    def namespace(self,development=None):
        """The same fixed namespaces used by parent admission and execution."""
        dev=Path(self.roots.development).absolute()
        require((development is None or dev==Path(development).absolute())
            and Path(self.roots.runtime).absolute()==dev/'.fr3-provider-inference/runtime'
            and Path(self.roots.original).absolute()==dev.parent/'fyp'
            and Path(self.roots.jobs).absolute().is_relative_to(dev/'.runtime'),'WDL_RUNTIME_NAMESPACE_MISMATCH')

    def candidate_metadata(self,v):
        """Authenticate a candidate BEFORE activation; never invent an event/pin.

        Only captured authority documents are consumed here. No model/data read,
        scientific import, artifact capture, job or process is reachable.
        """
        require(self.enabled,'WDL_RUNTIME_DISABLED');require(self.authorized,'WDL_RUNTIME_NOT_AUTHORIZED')
        require(type(v) is dict and v.get('task') in ('wdl','ou','goals') and not binding_reasons(v)
            and 'training' in v['content'],'WDL_RUNTIME_CANDIDATE_MISMATCH')
        task=v['task']
        reference,raw=(self.reference,self.raw) if task=='wdl' else self.task_authorities.get(task,(None,None))
        require(type(self.evidence) is PinnedEvidence,'WDL_RUNTIME_POLICY_UNVERIFIED')
        require(raw is not None and self.evidence.captured(reference)==raw,'WDL_RUNTIME_POLICY_UNVERIFIED')
        d=parse(raw,65536)
        fields={'kind','status','scope','reviewer','recorded_at_utc','content'}
        require(set(d) in (fields,fields|{'expires_at_utc'}))
        require(d['kind']==('wdl_candidate_runtime_qualification' if task=='wdl' else 'task_candidate_runtime_qualification')
            and d['scope']==('local_development_wdl_runtime_v1' if task=='wdl' else 'local_development_task_runtime_v1'))
        require(d['status']=='passed','WDL_RUNTIME_REVIEW_PENDING')
        require(type(d['reviewer']) is str and 0<len(d['reviewer'])<=128 and not any(ord(c)<32 for c in d['reviewer']) and instant(d['recorded_at_utc']))
        recorded=datetime.fromisoformat(d['recorded_at_utc'].replace('Z','+00:00'))
        now=self.clock();require(type(now) is datetime and now.tzinfo is not None)
        require(recorded<=now,'WDL_RUNTIME_POLICY_INVALID')
        # No implicit TTL is imposed on existing decisions. If a trusted runtime
        # document declares an expiry, every admission/worker check enforces it.
        if 'expires_at_utc' in d:
            require(instant(d['expires_at_utc']))
            expiry=datetime.fromisoformat(d['expires_at_utc'].replace('Z','+00:00'))
            require(recorded<expiry and now<expiry,'WDL_RUNTIME_POLICY_EXPIRED')
        c=d['content'];require(set(c)=={'schema_version','candidate_id','content_sha256','review_snapshot','fitted_state_sha256',
            'sources','runtime','namespace_sha256'}|({'task','state_protocol'} if task!='wdl' else set()))
        if task!='wdl':require(c['task']==task and c['state_protocol']=='task-fitted-primitive-v1')
        require(c['schema_version']==('wdl-qualified-runtime-v1' if task=='wdl' else 'task-qualified-runtime-v1') and c['candidate_id']==v['version_id'] and c['content_sha256']==v['content_sha256'],
            'WDL_RUNTIME_CANDIDATE_MISMATCH')
        # Captured server documents, not the untrusted snapshot, establish authority.
        from .wdl_candidate_review import WdlReviewResolver
        require(type(self.resolver) is WdlReviewResolver,'WDL_RUNTIME_REVIEW_UNVERIFIED')
        snapshot=self.resolver.activation_snapshot(v,self.evidence);review=self.resolver.review(v,self.evidence)
        require(snapshot is not None and canonical(snapshot)==canonical(c['review_snapshot']),
            'WDL_RUNTIME_REVIEW_MISMATCH')
        require(c['fitted_state_sha256']==review['technical_inspection']['fitted_state_sha256'] and sha(c['fitted_state_sha256']))
        require(type(c['sources']) is dict and set(c['sources'])==SOURCES and all(sha(h) for h in c['sources'].values()),'WDL_RUNTIME_SOURCE_MAP_INVALID')
        self.namespace()
        require(c['namespace_sha256']==digest(self.roots.document()),'WDL_RUNTIME_NAMESPACE_MISMATCH')
        r=c['runtime'];require(set(r)=={'python_version','interpreter_sha256','configuration_sha256','inventory','module_origins'})
        require(type(r['inventory']) is dict and r['inventory'] and set(r['module_origins'])==set(MODULES)
            and all(isinstance(n,str) and isinstance(ver,str) and n and ver for n,ver in r['inventory'].items()))
        for module,path in r['module_origins'].items():
            require(type(path) is str and not Path(path).is_absolute() and '..' not in Path(path).parts and path.startswith('Lib/site-packages/'))
        require(r['module_origins']==MODULE_SOURCES,'WDL_RUNTIME_MODULE_ORIGIN_MISMATCH')
        require(sha(r['interpreter_sha256']) and sha(r['configuration_sha256']) and isinstance(r['python_version'],str))
        versions=v['content']['training']['job']['plan']['runtime_versions']
        require(r['python_version']==versions['python'] and all(r['inventory'].get(n)==ver for n,ver in versions.items() if n!='python'),
            'WDL_RUNTIME_VERSION_INCOMPATIBLE')
        return deepcopy(c)

    def capability(self,version,*,review_resolver,evidence):
        """Passive capability from trusted authority AND current source identity.

        capture_sources(worker=False) reads only fixed source/runtime metadata;
        artifact(), prepare_pin(), startup() and scientific imports are excluded.
        """
        try:
            content=self.candidate_metadata(version)
            from .wdl_candidate_review import WdlReviewResolver
            require(type(review_resolver) is WdlReviewResolver and type(evidence) is PinnedEvidence,'WDL_RUNTIME_REVIEW_UNVERIFIED')
            snapshot=review_resolver.activation_snapshot(version,evidence)
            require(snapshot is not None and canonical(snapshot)==canonical(content['review_snapshot']),'WDL_RUNTIME_REVIEW_MISMATCH')
            self.capture_sources(content,worker=False)
            return dict(state='supported',reason=None)
        except (RuntimePolicyError,VersionError,ReviewError,OSError,TypeError,KeyError,AttributeError,ValueError,RecursionError,UnicodeError) as error:
            code=str(error) if str(error) in CAPABILITY_REASONS else 'WDL_RUNTIME_POLICY_INVALID'
            return dict(state='unsupported',reason=code)

    def metadata(self,pin):
        verify_pin(pin)
        require(pin['schema_version']=='execution-version-pin-v2','WDL_RUNTIME_V2_REQUIRED')
        content=self.versions_metadata(pin['tasks'])
        contents={'wdl':content} if training_tasks(pin)=={'wdl'} else content['tasks']
        for task,content in contents.items():
            require(canonical(content['review_snapshot'])==canonical(pin['activation_events'][task]['review_snapshot']),
                'WDL_RUNTIME_REVIEW_MISMATCH')
        return self._combine_contents(contents)

    def _combine_contents(self,contents):
        tasks=set(contents)
        if tasks=={'wdl'}:return contents['wdl']
        first=next(iter(contents.values()))
        require(all(all(c[k]==first[k] for k in ('sources','runtime','namespace_sha256')) for c in contents.values()),
            'WDL_RUNTIME_PARENT_WORKER_MISMATCH')
        return dict(schema_version='task-runtime-set-v1',tasks=contents,
            **{k:first[k] for k in ('sources','runtime','namespace_sha256')})

    def versions_metadata(self,versions):
        """Same authority rules for offline verification, without invented events."""
        require(type(versions) is dict and set(versions)=={'wdl','ou','goals'} and all(
            type(v) is dict and v.get('task')==t and not binding_reasons(v) for t,v in versions.items()),'WDL_RUNTIME_CANDIDATE_MISMATCH')
        tasks={t for t,v in versions.items() if 'training' in v['content']};require(tasks,'WDL_RUNTIME_TASK_UNSUPPORTED')
        return self._combine_contents({t:self.candidate_metadata(versions[t]) for t in sorted(tasks)})

    def capture_sources(self,content,*,worker=True):
        r=content['runtime'];runtime=safe_path(self.roots.runtime)
        if worker:require(Path(sys.executable).absolute()==runtime/'Scripts/python.exe' and platform.python_version()==r['python_version'],'WDL_RUNTIME_INTERPRETER_MISMATCH')
        read_exact(runtime/'Scripts/python.exe',r['interpreter_sha256'],32_000_000)
        read_exact(runtime/'pyvenv.cfg',r['configuration_sha256'],16384)
        site=safe_path(runtime/'Lib/site-packages');inventory={}
        for distribution in importlib.metadata.distributions(path=[str(site)]):
            name=re.sub(r'[-_.]+','-',distribution.metadata['Name']).lower()
            require(name not in inventory,'WDL_RUNTIME_INVENTORY_MISMATCH');inventory[name]=distribution.version
        require(inventory==r['inventory'],'WDL_RUNTIME_INVENTORY_MISMATCH')
        buffers={}
        for name,h in content['sources'].items():
            root,relative=name.split('/',1);path=getattr(self.roots,root)/relative
            raw,_=read_exact(path,h,2_000_000);buffers[str(path.absolute())]=raw
        if worker:
            from .candidate_runtime_sources import verify_preloaded
            verify_preloaded(content,buffers,self.roots)
        return buffers

    def artifact(self,pin):
        tasks=training_tasks(pin)
        if tasks=={'wdl'}:return self.candidate_artifact(pin['tasks']['wdl'])
        captured={t:self.candidate_artifact(pin['tasks'][t]) for t in sorted(tasks)}
        return {t:b for t,(b,_) in captured.items()},{t:i for t,(_,i) in captured.items()}

    def candidate_artifact(self,version):
        """Same fixed artifact capture for admitted jobs and offline verification.

        The caller must authenticate candidate_metadata first. This helper does
        not issue a runtime qualification, execution pin or activation event.
        """
        j=version['content']['training']['job']
        from uuid import UUID
        require(str(UUID(j['job_id']))==j['job_id'],'WDL_RUNTIME_JOB_MISMATCH')
        from .candidate_handoff import artifact_layout
        task=version['task'];layout=artifact_layout(task)
        require(version['content']['artifact_resolution']==layout,'WDL_RUNTIME_CANDIDATE_MISMATCH')
        jobs=self.roots.jobs if task=='wdl' else self.roots.development/'.runtime/fr43-ou-goals-real-training-01/jobs'
        path=jobs/'staging'/j['job_id']/layout['filename']
        raw,observed=read_exact(path,j['outputs']['artifact_sha256'],16_000_000)
        return raw,observed

    def _references(self,content,pin,file_ids,buffers):
        contents={'wdl':content} if training_tasks(pin)=={'wdl'} else content['tasks']
        references={}
        for task,c in contents.items():
            reference=self.reference if task=='wdl' else self.task_authorities[task][0]
            references[task]=dict(schema_version='wdl-runtime-capture-v1',policy_reference=deepcopy(reference),
                policy_content_sha256=digest(c),base_pin_sha256=digest({k:v for k,v in pin.items() if k not in ('pin_sha256','runtime_binding')}),
                candidate_id=c['candidate_id'],content_sha256=c['content_sha256'],review_snapshot_sha256=digest(c['review_snapshot']),
                source_capture_sha256=digest({p:hashlib.sha256(b).hexdigest() for p,b in buffers.items()}),
                artifact_identity=file_ids if training_tasks(pin)=={'wdl'} else file_ids[task])
        return references['wdl'] if training_tasks(pin)=={'wdl'} else dict(schema_version='task-runtime-capture-v1',
            base_pin_sha256=next(iter(references.values()))['base_pin_sha256'],tasks=references)

    def prepare_pin(self,pin):
        require('runtime_binding' not in pin,'WDL_RUNTIME_ALREADY_CAPTURED')
        content=self.metadata(pin);buffers=self.capture_sources(content,worker=False);_,file_ids=self.artifact(pin)
        bound=deepcopy(pin);bound['runtime_binding']=self._references(content,pin,file_ids,buffers)
        bound['pin_sha256']=digest({k:v for k,v in bound.items() if k!='pin_sha256'})
        return verify_pin(bound)

    def startup(self,pin,*,worker=True):
        content=self.metadata(pin);ref=pin.get('runtime_binding');require(reference_shape(ref,pin),'WDL_RUNTIME_CAPTURE_MISSING')
        references={'wdl':ref} if training_tasks(pin)=={'wdl'} else ref['tasks']
        contents={'wdl':content} if training_tasks(pin)=={'wdl'} else content['tasks']
        # Authenticate the worker's own authority BEFORE any artifact is opened.
        for task,r in references.items():
            expected=self.reference if task=='wdl' else self.task_authorities[task][0]
            require(r['policy_reference']==expected and r['policy_content_sha256']==digest(contents[task]),
                'WDL_RUNTIME_PARENT_WORKER_MISMATCH')
        buffers=self.capture_sources(content,worker=worker)
        require(all(r['source_capture_sha256']==digest({p:hashlib.sha256(b).hexdigest() for p,b in buffers.items()}) for r in references.values()),
            'WDL_RUNTIME_PARENT_WORKER_MISMATCH')
        raw,file_ids=self.artifact(pin)
        for task,r in references.items():
            require((file_ids if training_tasks(pin)=={'wdl'} else file_ids[task])==r['artifact_identity'],'WDL_RUNTIME_FILE_CHANGED')
        return content,buffers,raw
