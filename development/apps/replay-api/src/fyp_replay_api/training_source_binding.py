"""Explicit FR43 local execution identity. Binding is not qualification.

These literals are the raw-byte identities inspected by the closure review.
Plan construction never discovers/accepts replacement file hashes. No numerical imports.
"""
from copy import deepcopy
from pathlib import Path
import tempfile
from .controlled_models import digest,sha

SCHEMA='training-execution-source-binding-v1'
SELECTION='reports/increment2-v1/published/selection_manifest-v1.json'
AMENDMENT='reports/increment2-v1/published/post_selection_security_amendment-v1.json'
HISTORICAL_REFERENCES={SELECTION:'ab5965ecca7c2db7f4e807a76e7b412f7c0dc9ea0d40b91a882f08701f082973',
    AMENDMENT:'cd3b7c7eb44328c22c6142be1454b53a28f654a691e1ca0c427daee80a138b8a'}
LIMITATIONS=[dict(code='EXACT_V1_FROZEN_EVIDENCE_BYTES_UNAVAILABLE',project_relative_path='src/epl_models/frozen_evidence.py',
    historical_sha256='6ea27576182e773803a440e1f566dbacc09926a00ba58647a142fa5dcca73fa9',availability='unavailable')]
REVIEWED_SOURCES={
    'src/epl_models/__init__.py':'8d529cf260c53efddc1d05acc0034fbc956897b075061e0099c44371f5697ef0',
    'src/epl_models/candidates.py':'e9e2e403d81605c370b87b9e2a4f1028e4e2d913bd34a254375b7adb9368421e',
    'src/epl_models/experiments.py':'5cf035f247cd269320a1596a679c5bbd7bfee8b5cf3e8dfe3ae6f7266df1e200',
    'src/epl_models/validation_data.py':'9fe5f1b74370c74c3f2ea9cfb13b3ba0b0c900a0c285e4c619ad34adf42a8ce8',
    'src/epl_models/data.py':'6de75dedd4f9adf8d3cdcacb83150585a54d7ed60d7ddb2c46c913db7c33e735',
    'src/epl_models/features.py':'e02213b359f14065011586f3963301005edf3993deedf4d031bf2ebecdec9451',
    'src/epl_models/preprocessing.py':'13ac5eeb765e0329fe233721bd47fe35b3353238933024326059a8d2e672a900',
    'src/epl_models/metrics.py':'c8be8d4f3c3d430ec9b2ddd1e1b504e78cf0054078fc0f830edfa5f6755e3e34',
    'src/epl_models/splits.py':'cf6066b24869c419dd4a7a99b9a14390fb770edd201c050377a7a3700b230528',
    'src/epl_models/baselines.py':'7e7c88a426e03a4182f984d45423796e96763ef737715bf26221046fc9b2a540',
    'src/epl_models/poisson.py':'0be4f6b3839ed7b14bbbf4b01efdf66d39eb02bcf455358fd50bb3077013a9ff',
    'src/epl_models/frozen_evidence.py':'6a41e210cc569519227bb3ea1037460879dffc96755ae09e444cdbdf0a36c5e8',
    'src/epl_models/git_metadata.py':'4292759f4db51204b60e26be6ab6889bb387ce3e8cd28070e480b61e9f32aa81',
    'src/epl_pipeline/__init__.py':'09f5ee4e976ea3d106db4745b0e3348e5e1354d05ad16d00d182f91995e62a1e',
    'src/epl_pipeline/features.py':'39e2f7aa29e12bff91fe305ea9947a2adb90f47ce9df5a5e3e75913f8f918f64',
    'requirements.lock':'cecf70be2990677d4ddcd7529b69fe7cfcb28cfeec95b7a6f842019a982ee1b6',
    'config/experiments/feature_sets-v1.json':'50cfacef928c1cb188ff467a0fd2be40dd38ebd8100573a23dfdf6be5b78800a',
}
OU_SOURCES={'src/epl_models/validation.py':'460d5d7f6a72a81d34ab147d0b22c273525971906ebabdc392aec84983d1cdf2',
    'config/experiments/validation_selection-v1.json':'6140855c16236284b3e37005fc2b075223aa782cd614f9686db556dcd56894ee'}
SYNTHETIC_QUALIFICATION=dict(kind='synthetic_test_only',scope='authored_sources_and_fake_execution')


class SourceBindingError(ValueError):
    def __init__(self,code):self.code=code;super().__init__(code)


def reviewed_sources(task):
    if task not in ('wdl','ou','goals'):raise SourceBindingError('TRAINING_EXECUTION_SOURCE_BINDING_INVALID')
    return {**REVIEWED_SOURCES,**(OU_SOURCES if task=='ou' else {})}


def development_binding(task):
    content=dict(task=task,project='original_fyp',sources=reviewed_sources(task),
        historical_references=deepcopy(HISTORICAL_REFERENCES),historical_limitations=deepcopy(LIMITATIONS))
    return dict(schema_version=SCHEMA,binding_id='development-'+task+'-source-closure-v1',content=content,
        content_sha256=digest(content),evidence_kind='development_candidate',review_state='review_pending',qualification=None)


def install_development_binding(spec):
    binding=development_binding(spec['task']);spec['execution_source_binding']=binding
    spec['execution_source_binding_sha256']=digest(binding)
    spec['historical_amendment_sha256']=HISTORICAL_REFERENCES[AMENDMENT]


def binding_reasons(spec):
    b=spec.get('execution_source_binding')
    if b is None:return ['TRAINING_EXECUTION_SOURCE_BINDING_MISSING']
    try:
        expected=development_binding(spec['task']);c=b['content']
        if (set(b)!=set(expected) or b['schema_version']!=SCHEMA or not isinstance(c,dict)
            or set(c)!=set(expected['content']) or c['task']!=spec['task'] or c['project']!='original_fyp'
            or b['content_sha256']!=digest(c) or spec.get('execution_source_binding_sha256')!=digest(b)
            or c['historical_limitations']!=LIMITATIONS):raise ValueError()
        if (not isinstance(c['sources'],dict) or set(c['sources'])!=set(expected['content']['sources'])
            or any(not sha(v) for v in c['sources'].values())):return ['TRAINING_EXECUTION_SOURCE_MAP_MISMATCH']
        refs=c['historical_references']
        if (not isinstance(refs,dict) or set(refs)!=set(HISTORICAL_REFERENCES) or any(not sha(v) for v in refs.values())
            or spec['selection_sha256']!=refs[SELECTION] or spec.get('historical_amendment_sha256')!=refs[AMENDMENT]):raise ValueError()
        if (spec['feature_configuration_sha256']!=c['sources']['config/experiments/feature_sets-v1.json']
            or spec['split_source_sha256']!=c['sources']['src/epl_models/splits.py']
            or spec['task']=='ou' and spec['calibration_source_sha256']!=c['sources']['src/epl_models/validation.py']):raise ValueError()
        if b['evidence_kind']=='development_candidate':
            if c!=expected['content'] or b['binding_id']!=expected['binding_id']:raise ValueError()
            if b['review_state']=='review_pending' and b['qualification'] is None:return ['TRAINING_EXECUTION_SOURCE_REVIEW_PENDING']
            return ['TRAINING_EXECUTION_SOURCE_UNQUALIFIED']
        if b['evidence_kind']=='wdl_pilot':
            from .wdl_pilot_policy import qualification
            if (spec['task']!='wdl' or c!=expected['content'] or b['binding_id']!='wdl-pilot-source-closure-v1'
                or b['review_state']!='qualified_for_pilot'):return ['TRAINING_EXECUTION_SOURCE_UNQUALIFIED']
            try:
                if digest(b['qualification'])!=digest(qualification(spec)):raise ValueError('WDL_PILOT_SOURCE_QUALIFICATION_INVALID')
            except ValueError as error:return [str(error)]
            return []
        if b['evidence_kind']=='bounded_task_training':
            from .task_training_policy import qualification
            if (spec['task'] not in ('ou','goals') or c!=expected['content']
                or b['binding_id']!=spec['task']+'-real-training-source-closure-v1'
                or b['review_state']!='qualified_for_pilot'):return ['TRAINING_EXECUTION_SOURCE_UNQUALIFIED']
            try:
                if digest(b['qualification'])!=digest(qualification(spec)):raise ValueError('TASK_TRAINING_QUALIFICATION_INVALID')
            except ValueError as error:return [str(error)]
            return []
        if (b['evidence_kind']!='synthetic_test' or spec.get('evidence_kind')!='synthetic_test'
            or b['binding_id']!='synthetic-'+spec['task']+'-source-closure-v1' or b['review_state']!='synthetic_qualified'
            or b['qualification']!=SYNTHETIC_QUALIFICATION):return ['TRAINING_EXECUTION_SOURCE_UNQUALIFIED']
        return []
    except (KeyError,ValueError,TypeError,AttributeError):return ['TRAINING_EXECUTION_SOURCE_BINDING_INVALID']


def verify_sources(spec,root,reader,*,require_inputs=True):
    reasons=binding_reasons(spec)
    if reasons:raise SourceBindingError(reasons[0])
    if root is None:raise SourceBindingError('TRAINING_EXECUTION_SOURCE_ROOT_MISSING')
    root=Path(root)
    if spec['execution_source_binding']['evidence_kind']=='wdl_pilot':
        from .wdl_pilot_policy import read_qualification,verify_tools
        try:read_qualification(spec,reader);verify_tools(spec,reader)
        except (ValueError,OSError):raise SourceBindingError('WDL_PILOT_QUALIFICATION_OR_APPLICATION_CHANGED') from None
    if spec['execution_source_binding']['evidence_kind']=='bounded_task_training':
        from .task_training_policy import read_qualification,verify_tools,verify_input_authorization,EXECUTION_ENABLED,EXECUTION_AUTHORIZED
        if require_inputs and (EXECUTION_ENABLED is not True or EXECUTION_AUTHORIZED is not True):
            raise SourceBindingError('TASK_TRAINING_EXECUTION_DISABLED')
        try:
            read_qualification(spec,reader);verify_tools(spec,reader)
            if require_inputs:verify_input_authorization(spec,reader)
        except (ValueError,OSError):raise SourceBindingError('TASK_TRAINING_QUALIFICATION_OR_INPUT_CHANGED') from None
    if spec['execution_source_binding']['evidence_kind']=='synthetic_test':
        # This is a fake-execution test qualification, never a production approval route.
        temporary=Path(tempfile.gettempdir()).resolve()
        if root.resolve()==temporary or not root.resolve().is_relative_to(temporary):raise SourceBindingError('TRAINING_EXECUTION_SOURCE_TEST_SCOPE_REQUIRED')
    c=spec['execution_source_binding']['content']
    for path,h in {**c['sources'],**c['historical_references']}.items():
        try:reader(root/path,h,2_000_000)
        except (ValueError,OSError):raise SourceBindingError('TRAINING_EXECUTION_SOURCE_CHANGED') from None
