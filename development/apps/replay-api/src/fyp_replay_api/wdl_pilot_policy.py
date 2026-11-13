"""Fixed WDL pilot authority. No approval, input grant or enablement is shipped."""
from copy import deepcopy
import json
from pathlib import Path
from .controlled_models import digest,sha,instant

DEVELOPMENT_ROOT=Path(__file__).resolve().parents[4]
PILOT_ID='wdl-raw-real-pilot-01'
PILOT_ROOT=DEVELOPMENT_ROOT/'.runtime/fr43-wdl-real-data-pilot-01'
QUALIFICATION_FILE=PILOT_ROOT/'authorization/source-qualification.json'
SOURCE_QUALIFICATION={'evidence_id': 'wdl-pilot-source-export-only-approval-20261024-01',
 'authorized_identity': "Project owner's explicit approval in this Codex conversation",
 'qualified_at_utc': '2026-10-24T12:02:10.343836Z',
 'scope': {'pilot_id': 'wdl-raw-real-pilot-01',
           'task': 'wdl',
           'model_id': 'lr_wdl_C_raw',
           'processing': 'raw',
           'dataset_snapshot_id': 'increment1-v1',
           'train_rows': 3040,
           'selection_rows': 184,
           'maximum_jobs': 1},
 'source_content_sha256': 'd91065e899a06d383ba5a1f17c7dcae74a957a8318815b0a4b845d992562a6d1',
 'configuration_sha256': '3b48665d5929ed3bd57f2310fc1c725204e443591649443925bef64366a2238e',
 'evidence_sha256': '8ae895f27465ef351f763660f22cbb1e14eb2091538f7671b22abcfecbffca2b'}
INPUT_AUTHORIZATION={'authorization_id': 'wdl-bounded-real-input-export-20261024-01',
 'authorized_identity': "Project owner's explicit approval in this Codex conversation",
 'scope': {'pilot_id': 'wdl-raw-real-pilot-01',
           'task': 'wdl',
           'model_id': 'lr_wdl_C_raw',
           'processing': 'raw',
           'dataset_snapshot_id': 'increment1-v1',
           'train_rows': 3040,
           'selection_rows': 184,
           'maximum_jobs': 1},
 'source_qualification_sha256': '8ae895f27465ef351f763660f22cbb1e14eb2091538f7671b22abcfecbffca2b',
 'input_hashes': {'train': '0f585149f581469da67fc10cd033e3e982bc334c82f7ffaf3a8e834a5c5e42d4',
                  'validation_selection': '1fa4744fdf8d62c47f84e795d7c74fca3aa933bdadcf44edc1c95548e9b578d3',
                  'lineage': '13ace98c825b2fed160071566fdf3dfa999b40507525f04502b4a957843567da'},
 'export_manifest_sha256': 'c79f3d23f38b58e2e6525efc0c81aafc7c8099ba8b8e54f77d13769e7b7485e3'}
EXPORT_ENABLED=False
EXECUTION_ENABLED=False
EXECUTION_AUTHORIZED=False
CONFIGURATION_SHA256='3b48665d5929ed3bd57f2310fc1c725204e443591649443925bef64366a2238e'
SCOPE=dict(pilot_id=PILOT_ID,task='wdl',model_id='lr_wdl_C_raw',processing='raw',
    dataset_snapshot_id='increment1-v1',train_rows=3040,selection_rows=184,maximum_jobs=1)
TOOL_SOURCES=('tools/export_wdl_pilot_inputs.py','tools/run_wdl_real_data_pilot.py')


def qualification(spec):
    """Metadata-only comparison with a future explicit server-pinned grant."""
    q=SOURCE_QUALIFICATION
    if q is None:raise ValueError('WDL_PILOT_SOURCE_QUALIFICATION_MISSING')
    if (not isinstance(q,dict) or set(q)!={'evidence_id','evidence_sha256','authorized_identity','qualified_at_utc','scope','source_content_sha256','configuration_sha256'}
        or not isinstance(q['evidence_id'],str) or not q['evidence_id'].strip() or len(q['evidence_id'])>200
        or not isinstance(q['authorized_identity'],str) or not q['authorized_identity'].strip() or len(q['authorized_identity'])>200
        or not instant(q['qualified_at_utc']) or not sha(q['evidence_sha256']) or digest(q['scope'])!=digest(SCOPE)
        or q['configuration_sha256']!=CONFIGURATION_SHA256 or spec['configuration_sha256']!=CONFIGURATION_SHA256
        or spec['plan_id']!=PILOT_ID or spec['dataset_snapshot_id']!='increment1-v1'
        or spec['evidence_kind']!='authorized_training_inputs'
        or q['source_content_sha256']!=spec['execution_source_binding']['content_sha256']):raise ValueError('WDL_PILOT_SOURCE_QUALIFICATION_INVALID')
    return deepcopy(q)


def read_qualification(spec,reader):
    q=qualification(spec)
    body=reader(QUALIFICATION_FILE,q['evidence_sha256'],262144)
    value=json.loads(body)
    if value!={k:v for k,v in q.items() if k!='evidence_sha256'}:raise ValueError('WDL_PILOT_SOURCE_QUALIFICATION_INVALID')


def install_qualification(spec):
    from .training_source_binding import development_binding
    binding=development_binding('wdl')
    candidate=deepcopy(spec);candidate['execution_source_binding']=binding
    retained=qualification(candidate)  # Rejection must not relabel the caller's plan.
    binding.update(binding_id='wdl-pilot-source-closure-v1',evidence_kind='wdl_pilot',review_state='qualified_for_pilot')
    binding['qualification']=retained
    spec['execution_source_binding']=binding
    spec['execution_source_binding_sha256']=digest(binding)


def verify_tools(spec,reader):
    pins=spec.get('pilot_application_source_hashes')
    if not isinstance(pins,dict) or set(pins)!=set(TOOL_SOURCES) or any(not sha(v) for v in pins.values()):raise ValueError('WDL_PILOT_APPLICATION_PINS_MISSING')
    for name,h in pins.items():reader(DEVELOPMENT_ROOT/'apps/replay-api'/name,h,2_000_000)


def input_grant(*,require_hashes=False):
    grant=INPUT_AUTHORIZATION
    if grant is None:raise ValueError('WDL_PILOT_INPUT_AUTHORIZATION_MISSING')
    if (not isinstance(grant,dict) or set(grant)!={'authorization_id','authorized_identity','scope','source_qualification_sha256','input_hashes','export_manifest_sha256'}
        or not isinstance(grant['authorization_id'],str) or not grant['authorization_id'].strip()
        or not isinstance(grant['authorized_identity'],str) or not grant['authorized_identity'].strip()
        or digest(grant['scope'])!=digest(SCOPE) or SOURCE_QUALIFICATION is None
        or grant['source_qualification_sha256']!=SOURCE_QUALIFICATION['evidence_sha256']):raise ValueError('WDL_PILOT_INPUT_AUTHORIZATION_INVALID')
    hashes=grant['input_hashes']
    if require_hashes or hashes is not None:
        if not isinstance(hashes,dict) or set(hashes)!={'train','validation_selection','lineage'} or any(not sha(v) for v in hashes.values()) or not sha(grant['export_manifest_sha256']):raise ValueError('WDL_PILOT_INPUT_PINS_MISSING')
    elif grant['export_manifest_sha256'] is not None:raise ValueError('WDL_PILOT_INPUT_AUTHORIZATION_INVALID')
    return deepcopy(grant)


def verify_input_authorization(spec):
    grant=input_grant(require_hashes=True)
    if spec.get('pilot_input_authorization')!=grant or spec.get('input_hashes')!=grant['input_hashes']:raise ValueError('WDL_PILOT_INPUT_AUTHORIZATION_CHANGED')
