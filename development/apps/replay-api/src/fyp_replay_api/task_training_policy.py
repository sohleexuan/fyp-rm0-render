"""Two fixed FR43 pilots. Default closed; drafts and caller claims grant nothing.

Uses the existing WDL qualification/input-grant formats. This server-owned policy
is the trust anchor, independently pinned by the reviewed execution materials;
its own bytes are excluded from the qualification's application digest to avoid
a self-referential qualification hash. Parent and worker still pin its raw bytes.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from .controlled_models import digest, sha, instant
from .wdl_history import POLICY

DEVELOPMENT_ROOT = Path(__file__).resolve().parents[4]
PILOT_ROOT = DEVELOPMENT_ROOT / '.runtime/fr43-ou-goals-real-training-01'
SOURCE_ROOT = DEVELOPMENT_ROOT.parent / 'fyp/data/processed/increment1-v1'
EXPORT_ENABLED = False
EXECUTION_ENABLED = False
EXECUTION_AUTHORIZED = False
QUALIFICATIONS = {'goals': {'authorized_identity': "Project owner's explicit authorization in this Codex conversation (FR43 "
                                  'issuance/export preparation only)',
           'configuration_sha256': '837372408b0f63624c6e867f5bf0de1996b27598955599dfe472d3c22497f709',
           'evidence_id': 'fr43-goals-real-training-source-qualification-01',
           'evidence_sha256': '8abfddb868cce509b8b6dcc5ae34797e76297c63776c860c7195d14dfb47a133',
           'qualified_at_utc': '2026-10-29T13:30:58.911923Z',
           'scope': {'application_source_sha256': '28d02db41c2eada4cdd8295a2407265474a998f180dee0c2d20e787e7839fae7',
                     'calibration_rows': 0,
                     'dataset_snapshot_id': 'increment1-v1',
                     'estimator_fits': 2,
                     'job_store': '.runtime/fr43-ou-goals-real-training-01/jobs/wdl-jobs.json',
                     'limit_seconds': 120,
                     'maximum_jobs': 1,
                     'model_id': 'poisson_goals_CS_raw',
                     'model_serializations': 1,
                     'pilot_id': 'goals-real-training-pilot-01',
                     'processing': 'raw',
                     'request_id': 'f2dd1002-9ce0-4b9f-9ac1-5029b34dc002',
                     'selection_rows': 184,
                     'sigmoid_fits': 0,
                     'task': 'goals',
                     'train_rows': 3040},
           'source_content_sha256': '3b088563dd0872c01962287a9a9f7a74aed2e367f5272f854aac0bd092c0291e'},
 'ou': {'authorized_identity': "Project owner's explicit authorization in this Codex conversation (FR43 "
                               'issuance/export preparation only)',
        'configuration_sha256': '85d8d0a98f6542c5ef9388a270c27d61b52881325e4cbe4ae24080dda74a64a6',
        'evidence_id': 'fr43-ou-real-training-source-qualification-01',
        'evidence_sha256': 'e4445af8251e045983d253acda929cadb770ff34b0d8823a23a618a7e9543f5e',
        'qualified_at_utc': '2026-10-29T13:30:58.873755Z',
        'scope': {'application_source_sha256': '1efff9f3dfc278ac403c7c995caf92ea811dd49fd57ea22e858d29b764c42879',
                  'calibration_rows': 196,
                  'dataset_snapshot_id': 'increment1-v1',
                  'estimator_fits': 1,
                  'job_store': '.runtime/fr43-ou-goals-real-training-01/jobs/wdl-jobs.json',
                  'limit_seconds': 120,
                  'maximum_jobs': 1,
                  'model_id': 'lr_ou_C_sigmoid',
                  'model_serializations': 1,
                  'pilot_id': 'ou-real-training-pilot-01',
                  'processing': 'sigmoid',
                  'request_id': 'f2dd1001-9ce0-4b9f-9ac1-5029b34dc001',
                  'selection_rows': 184,
                  'sigmoid_fits': 1,
                  'task': 'ou',
                  'train_rows': 3040},
        'source_content_sha256': '914d014ef34694ad35663ceb8354addef4d03ad01932bff9b330b152eff4602d'}}
INPUT_AUTHORIZATIONS = {'goals': {'authorization_id': 'fr43-goals-bounded-input-export-01',
           'authorized_identity': "Project owner's explicit authorization in this Codex "
                                  'conversation (FR43 issuance/export preparation only)',
           'export_manifest_sha256': 'f461bdd9d1c8d9f90a7adb8fe56a2ae97ad751255786b05f739223d829ffdaf0',
           'input_hashes': {'lineage': 'f9a766744045eea71e74faf0b9bc2e0f03f983d1618ab2efdcab7545a81a3e32',
                            'train': '8d76c47c0dcfabd8e96f55e345f1718031e4f2f7597ba00ed37473cdd6919c9f',
                            'validation_selection': '73b3893046e759e9dd54b60125c0bd6b1c24f5c58c0a9c1437202272adb0a4e3'},
           'scope': {'calibration_rows': 0,
                     'dataset_snapshot_id': 'increment1-v1',
                     'estimator_fits': 2,
                     'job_store': '.runtime/fr43-ou-goals-real-training-01/jobs/wdl-jobs.json',
                     'limit_seconds': 120,
                     'maximum_jobs': 1,
                     'model_id': 'poisson_goals_CS_raw',
                     'model_serializations': 1,
                     'pilot_id': 'goals-real-training-pilot-01',
                     'processing': 'raw',
                     'request_id': 'f2dd1002-9ce0-4b9f-9ac1-5029b34dc002',
                     'selection_rows': 184,
                     'sigmoid_fits': 0,
                     'task': 'goals',
                     'train_rows': 3040},
           'source_qualification_sha256': '8abfddb868cce509b8b6dcc5ae34797e76297c63776c860c7195d14dfb47a133'},
 'ou': {'authorization_id': 'fr43-ou-bounded-input-export-01',
        'authorized_identity': "Project owner's explicit authorization in this Codex conversation "
                               '(FR43 issuance/export preparation only)',
        'export_manifest_sha256': 'b8b563af1032636edda8f6f02c60dbae7c0689d4aac5abeb8851e062b050f9a6',
        'input_hashes': {'lineage': '8d02110cf17b0114d9539f7867345de29409051e96ddc31888d39ee259c3ad4a',
                         'train': '844df2291b5f45c0cc08a2d0a0ef25a2ebbc4eace75b66691b298f5092543a15',
                         'validation_calibration': '6e48a29526c43560609f7d854f63a84bdfee176f8d88536dcb7012e92d9eb56d',
                         'validation_selection': 'fc3281e133fd5f4725d5c3de8d00ac9ac0596b5090e3b27c9874357820bc0e94'},
        'scope': {'calibration_rows': 196,
                  'dataset_snapshot_id': 'increment1-v1',
                  'estimator_fits': 1,
                  'job_store': '.runtime/fr43-ou-goals-real-training-01/jobs/wdl-jobs.json',
                  'limit_seconds': 120,
                  'maximum_jobs': 1,
                  'model_id': 'lr_ou_C_sigmoid',
                  'model_serializations': 1,
                  'pilot_id': 'ou-real-training-pilot-01',
                  'processing': 'sigmoid',
                  'request_id': 'f2dd1001-9ce0-4b9f-9ac1-5029b34dc001',
                  'selection_rows': 184,
                  'sigmoid_fits': 1,
                  'task': 'ou',
                  'train_rows': 3040},
        'source_qualification_sha256': 'e4445af8251e045983d253acda929cadb770ff34b0d8823a23a618a7e9543f5e'}}
PILOT_IDS = {'ou': 'ou-real-training-pilot-01', 'goals': 'goals-real-training-pilot-01'}
REQUEST_IDS = {'ou': 'f2dd1001-9ce0-4b9f-9ac1-5029b34dc001',
               'goals': 'f2dd1002-9ce0-4b9f-9ac1-5029b34dc002'}
TOOL_SOURCES = ('tools/export_fr43_task_inputs.py', 'src/fyp_replay_api/task_training_inputs.py')
EVIDENCE_KIND = 'bounded_task_training'


def scope(task):
    if task not in PILOT_IDS:
        raise ValueError('TASK_TRAINING_SCOPE_INVALID')
    return dict(pilot_id=PILOT_IDS[task], task=task,
        model_id='lr_ou_C_sigmoid' if task == 'ou' else 'poisson_goals_CS_raw',
        processing='sigmoid' if task == 'ou' else 'raw', dataset_snapshot_id='increment1-v1',
        train_rows=3040, calibration_rows=196 if task == 'ou' else 0, selection_rows=184,
        maximum_jobs=1, request_id=REQUEST_IDS[task], estimator_fits=1 if task == 'ou' else 2,
        sigmoid_fits=1 if task == 'ou' else 0, model_serializations=1, limit_seconds=120,
        job_store='.runtime/fr43-ou-goals-real-training-01/jobs/wdl-jobs.json')


def application_digest(spec):
    # The explicit policy anchor is separately authenticated, not recursively
    # embedded in its own grant. All other task wrappers and export tools bind.
    wrappers = {k: v for k, v in spec['adapter_source_hashes'].items() if k != 'task_training_policy.py'}
    tools = spec.get('pilot_application_source_hashes')
    if (not isinstance(tools, dict) or set(tools) != set(TOOL_SOURCES)
            or any(not sha(v) for v in [*wrappers.values(), *tools.values()])):
        raise ValueError('TASK_TRAINING_APPLICATION_PINS_MISSING')
    return digest(dict(wrappers=wrappers, tools=tools))


def qualification(spec):
    task = spec['task']; q = QUALIFICATIONS.get(task)
    if q is None:
        raise ValueError('TASK_TRAINING_QUALIFICATION_MISSING')
    expected_scope = dict(scope(task), application_source_sha256=application_digest(spec))
    if task == 'ou':
        from .ou_training_contract import require_ou_spec as require_spec
    else:
        from .poisson_training_contract import require_poisson_spec as require_spec
    require_spec(spec)
    if (not isinstance(q, dict) or set(q) != {'evidence_id', 'evidence_sha256', 'authorized_identity',
            'qualified_at_utc', 'scope', 'source_content_sha256', 'configuration_sha256'}
        or any(not isinstance(q[k], str) or not q[k].strip() or len(q[k]) > 200
               or any(ord(c) < 32 for c in q[k]) for k in ('evidence_id', 'authorized_identity'))
        or not instant(q['qualified_at_utc']) or not sha(q['evidence_sha256'])
        or digest(q['scope']) != digest(expected_scope)
        or spec['plan_id'] != PILOT_IDS[task] or spec['dataset_snapshot_id'] != 'increment1-v1'
        or spec['evidence_kind'] != 'authorized_training_inputs'
        or spec.get('subset_schema_version') != task+'-training-subset-v2'
        or spec.get('history_policy') != POLICY
        or q['configuration_sha256'] != spec['configuration_sha256']
        or q['source_content_sha256'] != spec['execution_source_binding']['content_sha256']):
        raise ValueError('TASK_TRAINING_QUALIFICATION_INVALID')
    return deepcopy(q)


def install_qualification(spec):
    from .training_source_binding import development_binding
    binding = development_binding(spec['task'])
    candidate = deepcopy(spec); candidate['execution_source_binding'] = binding
    q = qualification(candidate)
    binding.update(binding_id=spec['task']+'-real-training-source-closure-v1',
        evidence_kind=EVIDENCE_KIND, review_state='qualified_for_pilot', qualification=q)
    spec.update(execution_source_binding=binding, execution_source_binding_sha256=digest(binding))


def read_qualification(spec, reader):
    q = qualification(spec)
    raw = reader(PILOT_ROOT/'authorization'/(spec['task']+'-source-qualification.json'), q['evidence_sha256'], 262144)
    if json.loads(raw) != {k: v for k, v in q.items() if k != 'evidence_sha256'}:
        raise ValueError('TASK_TRAINING_QUALIFICATION_INVALID')


def verify_tools(spec, reader):
    application_digest(spec)
    for relative, expected in spec['pilot_application_source_hashes'].items():
        reader(DEVELOPMENT_ROOT/'apps/replay-api'/relative, expected, 2_000_000)


def input_grant(task, *, require_hashes=False):
    grant = INPUT_AUTHORIZATIONS.get(task)
    if grant is None:
        raise ValueError('TASK_TRAINING_INPUT_AUTHORIZATION_MISSING')
    q = QUALIFICATIONS.get(task)
    if (not isinstance(grant, dict) or set(grant) != {'authorization_id', 'authorized_identity', 'scope',
            'source_qualification_sha256', 'input_hashes', 'export_manifest_sha256'}
        or any(not isinstance(grant[k], str) or not grant[k].strip() or len(grant[k]) > 200
               or any(ord(c) < 32 for c in grant[k]) for k in ('authorization_id', 'authorized_identity'))
        or digest(grant['scope']) != digest(scope(task)) or q is None
        or grant['source_qualification_sha256'] != q['evidence_sha256']):
        raise ValueError('TASK_TRAINING_INPUT_AUTHORIZATION_INVALID')
    hashes = grant['input_hashes']
    roles = {'train', 'validation_selection', 'lineage'} | ({'validation_calibration'} if task == 'ou' else set())
    if require_hashes or hashes is not None:
        if (not isinstance(hashes, dict) or set(hashes) != roles or any(not sha(v) for v in hashes.values())
                or not sha(grant['export_manifest_sha256'])):
            raise ValueError('TASK_TRAINING_INPUT_PINS_MISSING')
    elif grant['export_manifest_sha256'] is not None:
        raise ValueError('TASK_TRAINING_INPUT_AUTHORIZATION_INVALID')
    return deepcopy(grant)


def verify_input_authorization(spec, reader):
    task = spec['task']; grant = input_grant(task, require_hashes=True)
    if spec.get('pilot_input_authorization') != grant or spec.get('input_hashes') != grant['input_hashes']:
        raise ValueError('TASK_TRAINING_INPUT_AUTHORIZATION_CHANGED')
    raw = reader(PILOT_ROOT/'inputs'/task/'export-manifest.json', grant['export_manifest_sha256'], 262144)
    manifest = json.loads(raw)
    if (manifest.get('schema_version') != 'fr43-task-export-v1' or manifest.get('task') != task
            or manifest.get('input_hashes') != grant['input_hashes'] or manifest.get('history_policy') != POLICY):
        raise ValueError('TASK_TRAINING_EXPORT_BINDING_INVALID')


def validate_lineage_authority(spec, lineage, export_grant=None):
    if spec.get('execution_source_binding', {}).get('evidence_kind') != EVIDENCE_KIND:
        return
    grant = input_grant(spec['task'], require_hashes=export_grant is None)
    if export_grant is not None:
        if export_grant != grant or grant['input_hashes'] is not None:
            raise ValueError('TASK_TRAINING_EXPORT_AUTHORITY_INVALID')
    elif spec.get('pilot_input_authorization') != grant or spec.get('input_hashes') != grant['input_hashes']:
        raise ValueError('TASK_TRAINING_SUBSET_AUTHORITY_INVALID')
    if (lineage.get('input_authorization_id') != grant['authorization_id']
        or lineage.get('authorized_identity') != grant['authorized_identity']
        or lineage.get('source_qualification_sha256') != grant['source_qualification_sha256']):
        raise ValueError('TASK_TRAINING_SUBSET_AUTHORITY_INVALID')


def assert_request(spec, value, store=None):
    if spec.get('execution_source_binding', {}).get('evidence_kind') == EVIDENCE_KIND:
        from .wdl_training_contract import TrainingError
        if EXECUTION_ENABLED is not True or EXECUTION_AUTHORIZED is not True:
            raise TrainingError('TASK_TRAINING_EXECUTION_DISABLED')
        if value.get('request_id') != REQUEST_IDS.get(spec['task']):
            raise TrainingError('TASK_TRAINING_REQUEST_SCOPE_INVALID')
        if store is None or Path(store.directory).absolute() != (PILOT_ROOT/'jobs').absolute():
            raise TrainingError('TASK_TRAINING_STORE_SCOPE_INVALID')


def template(task):
    """Metadata/code only, never a dataset read or an execution enablement."""
    from .admin_model_versions import ModelVersionService
    from .training_source_binding import verify_sources
    from .wdl_training_contract import read_pinned
    scope(task)
    if task == 'ou':
        from .ou_training_contract import selected_plan
    else:
        from .poisson_training_contract import selected_plan
    plan = selected_plan(ModelVersionService(root=DEVELOPMENT_ROOT.parent/'fyp'))
    plan.spec.update(plan_id=PILOT_IDS[task], evidence_kind='authorized_training_inputs',
        subset_schema_version=task+'-training-subset-v2', history_policy=POLICY,
        pilot_application_source_hashes={p: hashlib.sha256((DEVELOPMENT_ROOT/'apps/replay-api'/p).read_bytes()).hexdigest() for p in TOOL_SOURCES})
    install_qualification(plan.spec)
    verify_sources(plan.spec, plan.execution_root, read_pinned, require_inputs=False)
    for relative, expected in plan.spec['adapter_source_hashes'].items():
        read_pinned(plan.wrapper_files[relative], expected, 2_000_000)
    return plan


def retained_plan(task):
    plan = template(task); grant = input_grant(task, require_hashes=True)
    if task == 'ou':
        from .ou_training_contract import FILES
    else:
        from .poisson_training_contract import FILES
    plan.spec.update(input_hashes=deepcopy(grant['input_hashes']), pilot_input_authorization=grant)
    plan.input_files = {k: PILOT_ROOT/'inputs'/task/name for k, name in FILES.items()}
    plan.inputs_authorized = True
    return plan
