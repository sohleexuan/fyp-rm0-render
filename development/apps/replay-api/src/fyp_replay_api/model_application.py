"""Server-owned application composition; no request/env paths or default install.

This is the privileged host composition, outside the guarded model source set.
Installation must review this module and pin APPLICATION_REFERENCE explicitly.
Reading status on a constructed application reuses captured review documents;
it never opens the historical row-result, a model, or a dataset.
"""
from __future__ import annotations
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from .candidate_runtime_policy import RuntimeRoots,WdlRuntimePolicy,read_exact
from .controlled_models import (ActivationStore,ControlledModelService,PinnedEvidence,VersionError,
    candidate_versions,identifier,sha)
from .wdl_candidate_review import WdlReviewBinding,WdlReviewResolver,parse

# Deliberate trust anchor. Neither a JSON request nor an environment variable can
# install it. The fixed application file does not exist in the default setup.
APPLICATION_REFERENCE={'id': 'fr43-task-application-15-configuration-01', 'sha256': '7e284758bbefad8f29c9cebac31cfeb4e362c2ce3637b406aa36516e0da6a243'}
APPLICATION_FILE='apps/replay-api/config/model-control-application.json'
DIRECTORY='.runtime/fr42-application-model-control-01'
CATALOGUE='.runtime/fr43-wdl-real-data-pilot-01/fr42-handoff-01/candidate-catalogue.json'
REVIEW_METADATA='.fr42-wdl-real-review-check/verified-binding-metadata.json'
DECISIONS={'wdl_qualification':'.runtime/fr42-wdl-candidate-qualification-01.json',
    **{k:DIRECTORY+'/'+k.replace('_','-')+'.json' for k in
        ('wdl_approval','runtime','ou_qualification','ou_approval','goals_qualification','goals_approval')}}
DECISIONS['runtime']=DIRECTORY+'/runtime-task-integration-03.json'
RETAINED_WDL_DECISIONS={k:DIRECTORY+'/'+k.replace('_','-')+'.json' for k in
    ('retained_wdl_qualification','retained_wdl_approval')}
HISTORY=dict(authorization='.runtime/fr42-wdl-candidate-inspection-approval-02.json',
    result='.runtime/fr42-wdl-candidate-verification-02/result.json',
    receipt='.runtime/fr42-wdl-candidate-verification-02/technical-receipt.json',
    worker='.runtime/fr42-wdl-candidate-verification-02/process.json',
    controller='.qualification-result-02/cli-process.json',
    claim='.runtime/fr42-wdl-candidate-verification-02/claim.json',
    started='.runtime/fr42-wdl-candidate-verification-02/worker-started.json',
    settings='.qualification-result-02/execution-time-settings.json')
# Fixed, server-owned future slots. No file discovery, draft adoption or default
# installation. A reviewed configuration must pin every decision/inspection byte.
TRAINING_DECISIONS={t:{k:DIRECTORY+'/training-'+t+'-'+k+'.json' for k in ('qualification','approval','runtime')} for t in ('ou','goals')}
TRAINING_METADATA={t:DIRECTORY+'/training-'+t+'-review-binding.json' for t in ('ou','goals')}
TRAINING_HISTORY={t:{r:DIRECTORY+'/training-'+t+'-inspection-'+r+'.json' for r in HISTORY} for t in ('ou','goals')}
TRAINING_HISTORY_V2={t:{r:DIRECTORY+'/training-'+t+'-inspection-'+r.replace('_','-')+'.json' for r in
    ('authorization','manifest','result','controller','claim','settings','disabled_settings')} for t in ('ou','goals')}
# These exact issued bytes were authorized ONLY for isolated offline checking.
# An id alias cannot turn them into application approval/runtime authority.
OFFLINE_ONLY=frozenset(('ea643af9c2607eea3d7c9283a600a34a82f9a82dc54c88f039eb7326d0b0a380',
    'f1bd2903d45fd928462d20ddc1e11077f563d8d737525e9f730e680df9884439'))


def require(value,code='MODEL_APPLICATION_CONFIGURATION_INVALID'):
    if not value:raise VersionError(code,503)


def reference(value):
    require(type(value) is dict and set(value)=={'id','sha256'}
        and identifier(value['id']) and sha(value['sha256']))
    return value


@dataclass(frozen=True)
class ApplicationModels:
    reader:ModelVersionService
    candidates:CandidateStore
    registry:ActivationStore
    evidence:PinnedEvidence
    resolver:WdlReviewResolver
    policy:WdlRuntimePolicy
    grants:dict
    selected:dict
    flags:dict
    retained_wdl:dict|None=None

    def catalogue(self):
        # Project approved references onto the retained metadata view. The
        # original selected files and immutable handoff receipt are unchanged.
        entries=deepcopy(candidate_versions(self.reader))
        selected=deepcopy(self.selected)
        if self.retained_wdl is not None:selected['wdl']=self.retained_wdl
        for task,target in selected.items():
            matches=[v for v in entries if v['task']==task]
            require(len(matches)==1,'MODEL_APPLICATION_VERSION_MISMATCH')
            v=matches[0]
            require({k:v[k] for k in ('version_id','content_sha256')}==target,
                'MODEL_APPLICATION_VERSION_MISMATCH')
            if task=='wdl':
                require(v.get('evidence_kind')=='retained_candidate' and 'training' not in v['content'],
                    'MODEL_APPLICATION_VERSION_MISMATCH')
            slot='retained_wdl' if task=='wdl' else task
            q=self.grants[slot+'_qualification'];a=self.grants[slot+'_approval']
            require(self.evidence.verifies(q,v,'qualification') and self.evidence.verifies(a,v,
                'activation_approval',qualification_reference=q),'MODEL_APPLICATION_DECISION_UNVERIFIED')
            v.update(review_state='validated',qualification=deepcopy(q),approval=deepcopy(a))
        return entries

    def service(self):
        return ControlledModelService(self.catalogue,candidate_store=self.candidates,store=self.registry,
            evidence=self.evidence,review_resolver=self.resolver,runtime_policy=self.policy,clock=self.policy.clock,**self.flags)


def load_application(expected,*,development=None,clock=None):
    """Explicit trusted installation capture; never discovers authority by hash.

    Called once by the application factory, and afresh only in the execution
    worker. The eight existing review documents are captured here; passive API
    calls operate on the resolver's captured bytes instead of opening them.
    """
    from .admin_model_versions import ModelVersionService
    from .candidate_handoff import CandidateStore
    reference(expected)
    dev=Path(development).absolute() if development is not None else Path(__file__).absolute().parents[4]
    roots=RuntimeRoots(dev,dev.parent/'fyp',dev/'.fr3-provider-inference/runtime',dev/'.runtime/fr43-wdl-real-data-pilot-01/jobs')
    def read(relative,h,limit=65536):return read_exact(dev/relative,h,limit)[0]
    config=parse(read(APPLICATION_FILE,expected['sha256']),65536)
    fields={'schema_version','purpose','roots','flags','references','candidate_catalogue_sha256',
        'review_metadata_sha256','wdl_version','selected_versions'}
    extra=set(config)-fields
    require(fields<=set(config) and extra<={'retained_wdl_version','training_versions','training_review_metadata_sha256'}
        and ('training_versions' in extra)==('training_review_metadata_sha256' in extra))
    training=config.get('training_versions',{});review_hashes=config.get('training_review_metadata_sha256',{})
    require(type(training) is dict and set(training)<={'ou','goals'} and type(review_hashes) is dict and set(review_hashes)==set(training)
        and all(sha(h) for h in review_hashes.values()))
    decisions={**DECISIONS,**(RETAINED_WDL_DECISIONS if 'retained_wdl_version' in config else {})}
    decisions.update({t+'_training_'+k:path for t in training for k,path in TRAINING_DECISIONS[t].items()})
    require(config['schema_version']=='fr42-application-model-control-v1' and config['purpose']=='three_task_application'
        and config['roots']==roots.document())
    flags=config['flags'];grants=config['references']
    require(type(flags) is dict and set(flags)=={'enabled','activation_authorized','execution_authorized'}
        and all(type(v) is bool for v in flags.values()))
    require(type(grants) is dict and set(grants)==set(decisions))
    for ref in grants.values():
        reference(ref);require(ref['sha256'] not in OFFLINE_ONLY,'OFFLINE_DECISION_NOT_APPLICATION_APPROVED')
    require(len({r['id'] for r in grants.values()})==len(grants))
    require(type(config['selected_versions']) is dict and set(config['selected_versions'])=={'ou','goals'})
    versions=[config['wdl_version'],*config['selected_versions'].values(),*training.values()]
    if 'retained_wdl_version' in config:versions.append(config['retained_wdl_version'])
    for v in versions:
        require(type(v) is dict and set(v)=={'version_id','content_sha256'} and identifier(v['version_id']) and sha(v['content_sha256']))
    raw_decisions={k:read(path,grants[k]['sha256']) for k,path in decisions.items()}
    evidence=PinnedEvidence([(grants[k]['id'],raw,grants[k]['sha256']) for k,raw in raw_decisions.items()])
    read(CATALOGUE,config['candidate_catalogue_sha256'],2_000_000)
    candidates=CandidateStore(dev/CATALOGUE);state=candidates.read()
    matches=[e['version'] for e in state['entries'] if {k:e['version'][k] for k in ('version_id','content_sha256')}==config['wdl_version']]
    require(len(matches)==1,'MODEL_APPLICATION_VERSION_MISMATCH');version=matches[0]
    data=parse(read(REVIEW_METADATA,config['review_metadata_sha256']),65536)['binding']
    binding=WdlReviewBinding(**{**data,'controller_argv':tuple(data['controller_argv']),
        'qualification':deepcopy(grants['wdl_qualification']),'approval':deepcopy(grants['wdl_approval'])})
    documents=[]
    for role,path in HISTORY.items():
        ref=reference(binding.references[role]);documents.append((ref['id'],read(path,ref['sha256'],1_000_000),ref['sha256']))
    bindings=[binding]
    for task,target in training.items():
        matches=[e['version'] for e in state['entries'] if e['version']['task']==task and {k:e['version'][k] for k in ('version_id','content_sha256')}==target]
        require(len(matches)==1,'MODEL_APPLICATION_VERSION_MISMATCH')
        data=parse(read(TRAINING_METADATA[task],review_hashes[task]),65536)['binding']
        b=WdlReviewBinding(**{**data,'controller_argv':tuple(data['controller_argv']),
            'qualification':deepcopy(grants[task+'_training_qualification']),'approval':deepcopy(grants[task+'_training_approval'])})
        require(b.version_id==target['version_id'] and b.content_sha256==target['content_sha256'],'MODEL_APPLICATION_VERSION_MISMATCH')
        bindings.append(b)
        history=TRAINING_HISTORY_V2 if b.association.get('schema_version')=='task-artifact-inspection-binding-v1' else TRAINING_HISTORY
        for role,path in history[task].items():
            ref=reference(b.references[role]);documents.append((ref['id'],read(path,ref['sha256'],1_000_000),ref['sha256']))
    resolver=WdlReviewResolver(bindings,documents)
    policy=WdlRuntimePolicy(roots,grants['runtime'],raw_decisions['runtime'],review_resolver=resolver,
        evidence=evidence,enabled=True,authorized=True,clock=clock,
        task_authorities=[(t,grants[t+'_training_runtime'],raw_decisions[t+'_training_runtime']) for t in training])
    # Same actual pre-activation rules used by status, activate and startup(pin).
    # No artifact(), prepare_pin(), science import or process is reachable here.
    policy.candidate_metadata(version)
    for task,target in training.items():
        policy.candidate_metadata(next(e['version'] for e in state['entries'] if e['version']['task']==task and e['version']['version_id']==target['version_id']))
    app=ApplicationModels(ModelVersionService(root=roots.original),candidates,ActivationStore(dev/DIRECTORY/'activations.json'),
        evidence,resolver,policy,deepcopy(grants),deepcopy(config['selected_versions']),deepcopy(flags),
        retained_wdl=deepcopy(config.get('retained_wdl_version')))
    app.catalogue()
    return app


def configured_application():
    if APPLICATION_REFERENCE is None:return None
    return load_application(deepcopy(APPLICATION_REFERENCE))
