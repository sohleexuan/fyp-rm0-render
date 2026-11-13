"""Closed offline acquisition with a separately provisioned local trust anchor.

Synthetic byte capture is explicitly test evidence. Private startup functions are
trusted local code, not a sandbox against arbitrary code in this process.
"""
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import stat
from importlib.metadata import version

import joblib
from sklearn.linear_model import LogisticRegression, PoissonRegressor

from epl_models.features import feature_columns
from epl_prediction.bundle import Component, ComponentMetadata, Provenance
from epl_prediction.development import (DevelopmentBundleMetadata, ROLE_IDS, SELECTED,
                                       _seal_acquisition, fitted_state)
from epl_prediction.serialization import content_sha256

ROOT = Path(__file__).resolve().parents[2]
# Trusted operator startup configuration, never a prediction/CLI supplied digest.
# Provisioning this file does not edit any source covered by the approval.
REAL_AUTHORITY_FILE = Path('C:/ProgramData/fyp-stage1c-authority/approved-development.sha256')
_CAPTURES = {}
BASE_COMMIT = '3ebf0fe67abcaa03f52cf7e5142e33e1cd3f4d37'
MANIFEST_SHA256 = 'ab5965ecca7c2db7f4e807a76e7b412f7c0dc9ea0d40b91a882f08701f082973'
FREEZE_SHA256 = '6db030f610a8d20d5e3b7735c641be6f7287fcd24a9d7fd78ebaa1442fb5e275'
VERSIONS = {'python':'3.12.2','numpy':'2.2.6','pandas':'2.2.3','scipy':'1.15.3',
            'scikit-learn':'1.7.2','joblib':'1.5.2','threadpoolctl':'3.6.0'}


@dataclass(frozen=True)
class PayloadSpec:
    identifier: str
    path: str
    sha256: str
    size: int


_SPECS = (
    PayloadSpec('season_2023_24','data/raw/football-data-20260914/E0_2324.csv',
        'b2e057b0ed959f198b0f63d2391c01239f3608e6de5db68edab3f88e04d07ff3',172196),
    PayloadSpec('goals','artifacts/increment2-v1/validation-selection-v1-review/goals.joblib',
        'e4b7ebc2e69931867a8bc6fefe1a06cf6b881098f2f15d55c1646bc3765ffca7',6990),
    PayloadSpec('ou','artifacts/increment2-v1/validation-selection-v1-review/ou.joblib',
        '3b6de29f29c7ec74dbea7c2da5957f9e1b75061738ce0e3ba31c172e387ba7e9',5245),
    PayloadSpec('wdl','artifacts/increment2-v1/validation-selection-v1-review/wdl.joblib',
        '9f649f2102727bf7ce6d3df7e79df2ea1e580e8c47abc240ac7dc67c87b274a2',4772),
)
_METADATA = {
    'selection':('reports/increment2-v1/published/selection_manifest-v1.json', MANIFEST_SHA256),
    'freeze':('reports/increment2-v1/published/selection_review_freeze-v1.json', FREEZE_SHA256),
    'validation_metrics':('reports/increment2-v1/published/validation_metrics-v1.json',
                         '76673e9be4a2c55a246d9306efbe4867e407d22ff7f87f584dba3761a361763b'),
    'validation_config':('config/experiments/validation_selection-v1.json',
                         '6140855c16236284b3e37005fc2b075223aa782cd614f9686db556dcd56894ee'),
    'splits':('data/processed/increment1-v1/splits.csv',
              '5cbe200b77932b142e4c659224d37d5215f436693d39dee69a0d37e7dbafe93f'),
    'source':('data/processed/increment1-v1/source_metadata.json',
              '3b11b504a7120823cf470076ac5625ad13f0b355438d55267ee0385fef6a01e2'),
    'config':('config/pipeline.json','8c9353ae1fde3ee250713a8828e4f1be0c9bc4e70c4a75192df24efea65596a0'),
    'aliases':('data/reference/team_aliases.csv','f98ef07938dda40c8c8771b5644990d22a4b6e437707c439ca791edd0511c599'),
    'features':('config/experiments/feature_sets-v1.json',
                '50cfacef928c1cb188ff467a0fd2be40dd38ebd8100573a23dfdf6be5b78800a'),
}
THREAD_ENV = ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS')


def payload_spec(identifier):
    if type(identifier) is not str:
        raise ValueError('INVALID_INPUT_IDENTIFIER')
    for spec in _SPECS:
        if identifier == spec.identifier:
            return spec
    raise ValueError('INVALID_INPUT_IDENTIFIER')


@dataclass(frozen=True)
class _Policy:
    root: Path
    anchor_path: Path
    evidence_mode: str
    payloads: tuple
    metadata: tuple
    roster_hashes: tuple

    @property
    def scope(self):
        return ('stage1c_real_development' if self.evidence_mode=='development_validation'
                else 'stage1c_synthetic_development')


def _real_policy():
    from .reference import ROSTER_HASHES
    return _Policy(ROOT,REAL_AUTHORITY_FILE,'development_validation',_SPECS,
                   tuple((k,p,h) for k,(p,h) in sorted(_METADATA.items())),
                   tuple(sorted(ROSTER_HASHES.items())))


def synthetic_policy(root, payloads, metadata, roster_hashes):
    """Isolated generated fixtures only; this route cannot issue real evidence.

    Logical roles/paths and validators are shared with real startup. Only fixture
    byte identities and roster pins differ, and known real payload identities fail.
    """
    root=Path(root).resolve()
    if (root.is_relative_to(ROOT.resolve()) or ROOT.resolve().is_relative_to(root)
            or not root.name.startswith('synthetic-')):
        raise ValueError('ISOLATED_SYNTHETIC_ROOT_REQUIRED')
    if set(payloads)!={s.identifier for s in _SPECS} or set(metadata)!=set(_METADATA):
        raise ValueError('FIXED_INPUT_SCOPE_REQUIRED')
    if set(roster_hashes)!={'validation_calibration','validation_selection'}:
        raise ValueError('FIXED_ROSTER_SCOPE_REQUIRED')
    specs=tuple(PayloadSpec(s.identifier,s.path,*payloads[s.identifier]) for s in _SPECS)
    if {s.sha256 for s in specs} & {s.sha256 for s in _SPECS}:
        raise ValueError('REAL_PAYLOAD_IN_SYNTHETIC_SCOPE')
    if (any(not _is_digest(s.sha256) or type(s.size) is not int or s.size<=0 for s in specs)
            or any(not _is_digest(h) for h in [*metadata.values(),*roster_hashes.values()])):
        raise ValueError('INVALID_INPUT_IDENTITY')
    return _Policy(root,root.parent/'synthetic-authority'/'approval.sha256','synthetic_validation',specs,
        tuple((k,_METADATA[k][0],h) for k,h in sorted(metadata.items())),tuple(sorted(roster_hashes.items())))


def policy_input_manifest(policy):
    """Immutable input description by value; never an authorization/proposal."""
    return dict(schema_version='stage1c-input-manifest-v2', base_commit=BASE_COMMIT,
        final_test_authorized=False,
        input_origin='frozen_development_inputs' if policy.evidence_mode=='development_validation' else 'synthetic_fixture',
        selected_components=dict(SELECTED),
        payloads=[dict(identifier=s.identifier,path=s.path,sha256=s.sha256,size=s.size) for s in policy.payloads],
        metadata={k:dict(path=p,sha256=h) for k,p,h in policy.metadata},
        runtime_versions=VERSIONS.copy(), partition_counts=dict(calibration=196,selection=184),
        ordered_id_sha256=dict(policy.roster_hashes),
        limitations=['historical receipts unverified','local pins are not upstream authentication'])


def input_manifest():
    return policy_input_manifest(_real_policy())


def proposal_record():
    return dict(scope='implementation_and_synthetic_verification',authorization_status='not_requested',
        real_development_authorized=False,synthetic_development_authorized=False,final_test_authorized=False,
        notice='This proposal cannot grant real-development permission')


def _is_digest(value):
    return type(value) is str and len(value)==64 and all(c in '0123456789abcdef' for c in value)


def _implementation_paths(root):
    paths={p.relative_to(root).as_posix() for directory in ('epl_development','epl_prediction','epl_models','epl_pipeline')
           for p in (root/'src'/directory).glob('*.py')}
    paths.update(p.relative_to(root).as_posix() for p in (root/'tests').rglob('*.py'))
    paths.update(('src/epl_development/inputs.py','src/epl_development/cli.py',
                  'docs/stage1_prediction_contract.md','pyproject.toml','requirements.lock'))
    return paths


def implementation_inventory(root):
    """Source/configuration only, including the authorization implementation itself."""
    root=Path(root)
    return {p:hashlib.sha256(_read_bounded(root,p)).hexdigest() for p in sorted(_implementation_paths(root))}


def runtime_versions():
    return tuple(sorted((name,platform.python_version() if name=='python' else version(name))
                        for name in VERSIONS))


def _safe_path(root, relative):
    root = Path(root)
    if (type(relative) is not str or not relative or '\\' in relative or ':' in relative
            or any(p in ('','..','.') for p in relative.split('/')) or '*' in relative):
        raise ValueError('INVALID_PATH')
    target = root / relative
    if not root.is_absolute() or Path(relative).is_absolute():
        raise ValueError('INVALID_PATH')
    for path in (target, *target.parents):
        info = path.lstat()
        if path.is_symlink() or getattr(info,'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('REDIRECTED_PATH')
    if not target.resolve().is_relative_to(root.resolve()) or not target.is_file():
        raise ValueError('INVALID_PATH')
    return target


def _read_bounded(root, relative, size=None):
    """Capture one regular file without following a redirect or reopening it."""
    path = _safe_path(root, relative)
    before = path.stat()
    if size is not None and before.st_size != size:
        raise ValueError('INPUT_SIZE_MISMATCH')
    if before.st_size > 10_000_000:
        raise ValueError('INPUT_TOO_LARGE')
    with path.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        data = stream.read(10_000_001)
        closed = os.fstat(stream.fileno())
    after = path.stat()
    identity = lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
    if not (identity(before)==identity(opened)==identity(closed)==identity(after)):
        raise ValueError('INPUT_CHANGED_DURING_CAPTURE')
    return data


def _read_captured(root, relative, digest, size=None):
    """Verify and consume the same bounded buffer; reject path/file replacement."""
    data=_read_bounded(root,relative,size)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('INPUT_DIGEST_MISMATCH')
    return data


def _read_anchor(policy):
    """The fixed local authority file is trusted startup input, not self-attestation.

    Its operator must protect the directory from request/input writers. Filesystem
    identity checks do not replace that ownership boundary or authenticate users.
    """
    try:
        raw=_read_bounded(policy.anchor_path.parent,policy.anchor_path.name,65)
        digest=raw[:-1].decode('ascii')
        if raw[-1:]!=b'\n' or not _is_digest(digest):
            raise ValueError('INVALID_AUTHORITY_RECORD')
        return digest
    except (OSError,ValueError,UnicodeError) as error:
        code='REAL_DEVELOPMENT_NOT_AUTHORIZED' if policy.evidence_mode=='development_validation' else 'SYNTHETIC_DEVELOPMENT_NOT_AUTHORIZED'
        raise ValueError(code) from error


def require_real_anchor():
    return _read_anchor(_real_policy())


def acquire_real(approval):
    """Only the fixed real policy/externally provisioned anchor can authorize this."""
    return _acquire(approval,_real_policy())


def acquire_synthetic(approval, policy):
    if type(policy) is not _Policy or policy.evidence_mode!='synthetic_validation':
        raise ValueError('SYNTHETIC_SCOPE_REQUIRED')
    return _acquire(approval,policy)


def _acquire(approval, policy):
    approved_digest=_read_anchor(policy)
    if type(approval) is not bytes or hashlib.sha256(approval).hexdigest()!=approved_digest:
        raise ValueError('APPROVAL_DIGEST_MISMATCH')
    record=json.loads(approval)
    keys={'schema_version','scope','evidence_mode','real_development_authorized','synthetic_development_authorized',
          'final_test_authorized','repository_root','base_commit','implementation_sha256',
          'implementation_inventory_sha256','input_manifest','input_manifest_sha256'}
    real=policy.evidence_mode=='development_validation'
    description=policy_input_manifest(policy)
    if (type(record) is not dict or set(record)!=keys or record['schema_version']!='stage1c-authorization-v1'
            or record['scope']!=policy.scope or record['evidence_mode']!=policy.evidence_mode
            or record['final_test_authorized'] is not False or record['real_development_authorized'] is not real
            or record['synthetic_development_authorized'] is not (not real)
            or record['repository_root']!=str(policy.root.resolve()) or record['base_commit']!=BASE_COMMIT
            or record['input_manifest']!=description or record['input_manifest_sha256']!=content_sha256(description)):
        raise ValueError('APPROVAL_SCOPE_OR_INPUT_MISMATCH')
    if dict(runtime_versions())!=VERSIONS or any(os.environ.get(k)!='1' for k in THREAD_ENV):
        raise ValueError('RUNTIME_MISMATCH')
    # Reviewed source bindings are checked before any data/model payload.
    bindings=record.get('implementation_sha256')
    if not isinstance(bindings,dict) or not bindings:
        raise ValueError('SOURCE_BINDINGS_REQUIRED')
    if (set(bindings)!=_implementation_paths(policy.root) or any(not _is_digest(h) for h in bindings.values())
            or record['implementation_inventory_sha256']!=content_sha256(bindings)):
        raise ValueError('SOURCE_BINDINGS_MISMATCH')
    for path,digest in sorted(bindings.items()):
        _read_captured(policy.root,path,digest)
    metadata={k:_read_captured(policy.root,p,h) for k,p,h in policy.metadata}
    manifest=json.loads(metadata['selection'])
    _check_manifest(manifest)
    freeze=json.loads(metadata['freeze'])
    if (freeze['selected_components']!=dict(SELECTED) or freeze['final_test_authorized'] is not False
            or freeze['selection_manifest_sha256']!=hashlib.sha256(metadata['selection']).hexdigest()
            or manifest['artifact_hashes']!={s.identifier:s.sha256 for s in policy.payloads[1:]}):
        raise ValueError('SELECTION_FREEZE_MISMATCH')
    from .reference import id_digest, validate_routing
    routes=validate_routing(metadata['splits'], frozen=real)
    ordered=sorted(routes.values(),key=lambda r:(r['match_date'],r['match_id']))
    if {role:id_digest([r['match_id'] for r in ordered if r['partition']==role])
            for role,_ in policy.roster_hashes}!=dict(policy.roster_hashes):
        raise ValueError('ROUTING_ROSTER_MISMATCH')
    # No final-test or mixed-payload names enter this loop.
    captured={s.identifier:_read_captured(policy.root,s.path,s.sha256,s.size) for s in policy.payloads}
    context = dict(metadata=metadata,manifest=manifest,routes=routes,captured=captured,
        approval_bytes=approval,approval_sha256=approved_digest,approval_record=record,
        input_manifest=description,evidence_mode=policy.evidence_mode,final_test_authorized=False)
    _CAPTURES[id(context)] = (context,policy,_context_witness(context))
    return context


def _context_witness(context):
    plain={k:v for k,v in context.items() if k not in ('metadata','captured','approval_bytes')}
    plain.update(metadata={k:hashlib.sha256(v).hexdigest() for k,v in context['metadata'].items()},
                 captured={k:hashlib.sha256(v).hexdigest() for k,v in context['captured'].items()},
                 approval_bytes_sha256=hashlib.sha256(context['approval_bytes']).hexdigest())
    return content_sha256(plain)


def context_policy(context, *, mode=None):
    binding=_CAPTURES.get(id(context))
    if (binding is None or binding[0] is not context or mode is not None and binding[1].evidence_mode!=mode):
        raise ValueError('REAL_DEVELOPMENT_NOT_AUTHORIZED')
    if _context_witness(context)!=binding[2]:
        raise ValueError('AUTHORIZED_CAPTURE_MUTATION')
    return binding[1]


def authorization_record(context):
    policy=context_policy(context)
    return dict(json.loads(context['approval_bytes']),status='authorized',
        approval_sha256=context['approval_sha256'],trust_anchor_path=str(policy.anchor_path))


def load_models(context):
    policy=context_policy(context)
    return _deserialize_verified({s.identifier:context['captured'][s.identifier] for s in policy.payloads[1:]},
                                 context['manifest'],policy.evidence_mode,authorization=context)


def recheck_inputs(context):
    policy=context_policy(context)
    if _read_anchor(policy)!=context['approval_sha256']:
        raise ValueError('AUTHORITY_CHANGED_DURING_RUN')
    bindings=context['approval_record']['implementation_sha256']
    # Rediscover with startup's exact scope; never adopt new paths as approved.
    if set(bindings)!=_implementation_paths(policy.root):
        raise ValueError('SOURCE_BINDINGS_MISMATCH')
    for path,digest in sorted(bindings.items()):
        _read_captured(policy.root,path,digest)
    for name,path,digest in policy.metadata:
        _read_captured(policy.root,path,digest)
    for spec in policy.payloads:
        _read_captured(policy.root,spec.path,spec.sha256,spec.size)
    return dict(source_inventory_sha256=context['approval_record']['implementation_inventory_sha256'],
                approval_sha256=context['approval_sha256'],inputs_unchanged=True,final_test_authorized=False)


def _check_manifest(manifest):
    if type(manifest) is not dict or manifest.get('final_test_authorized') is not False:
        raise ValueError('INVALID_SELECTION_MANIFEST')
    if {k:v['id'] for k,v in manifest['selected_components'].items()} != dict(SELECTED):
        raise ValueError('SELECTED_IDS_MISMATCH')


def _check_artifact(artifact, role, manifest):
    selected=manifest['selected_components'][role]
    if type(artifact) is not dict:
        raise ValueError('INVALID_ARTIFACT')
    c=artifact['candidate']
    if c['id']+'_'+artifact['variant'] != selected['id']:
        raise ValueError('ARTIFACT_ID_MISMATCH')
    for key in ('family','task','feature_set','parameters','feature_count'):
        if c[key]!=selected[key]:
            raise ValueError('ARTIFACT_METADATA_MISMATCH')
    fs='CS' if role=='goals' else 'C'
    if (c['feature_set']!=fs or artifact['feature_columns']!=feature_columns(fs)
            or artifact['feature_columns']!=manifest['feature_columns'][role]
            or artifact['output_order']!=manifest['output_orders'][role]
            or artifact['kind']!=('goals' if role=='goals' else 'classifier')):
        raise ValueError('ARTIFACT_ORDER_MISMATCH')
    pipelines=artifact['models'] if role=='goals' else {role:artifact.get('base_pipeline',artifact['model'])}
    expected_names={'home_goals','away_goals'} if role=='goals' else {role}
    if set(pipelines)!=expected_names:
        raise ValueError('ARTIFACT_TARGET_MISMATCH')
    for name,pipeline in pipelines.items():
        estimator=pipeline.named_steps['estimator']
        if type(estimator) is not (PoissonRegressor if role=='goals' else LogisticRegression):
            raise ValueError('ESTIMATOR_TYPE_MISMATCH')
        if any(estimator.get_params()[k]!=v for k,v in c['parameters'].items()):
            raise ValueError('ESTIMATOR_PARAMETER_MISMATCH')
        actual=pipeline.named_steps['preprocess'].summary()
        recorded=manifest['preprocessing_metadata'][role][name]
        # Historical JSON records no dtype or object identity. Do not invent either.
        if set(recorded)!=set(actual) or recorded!=actual:
            raise ValueError('PREPROCESSING_SUMMARY_MISMATCH')


@dataclass
class AcquiredArtifacts:
    bundle: object
    reference_artifacts: dict
    _application_artifacts: dict
    _buffers: dict
    _hashes: dict
    _witness: dict

    def check(self):
        # Each original graph root and all nested mutable identities are retained.
        actual=fitted_state(self._application_artifacts),fitted_state(self.reference_artifacts)
        if actual!=self._witness['graphs']:
            raise ValueError('ARTIFACT_STATE_MUTATION')
        if {k:hashlib.sha256(v).hexdigest() for k,v in self._buffers.items()}!=self._hashes:
            raise ValueError('ARTIFACT_BYTES_MUTATION')
        return dict(fitted_state='exact', historical_comparison='recorded_fields_only',
                    graphs=[{'object_hash':s['object_hash']} for s in actual])


def _deserialize_verified(buffers, manifest, mode, *, authorization=None):
    if mode == 'development_validation':
        context_policy(authorization,mode='development_validation')
        if (hashlib.sha256(authorization['metadata']['selection']).hexdigest()!=MANIFEST_SHA256
                or json.loads(authorization['metadata']['selection'])!=manifest):
            raise ValueError('REAL_DEVELOPMENT_NOT_AUTHORIZED')
    elif mode != 'synthetic_validation':
        raise ValueError('INVALID_EVIDENCE_MODE')
    if authorization is not None:
        policy=context_policy(authorization,mode=mode)
        if (buffers!={s.identifier:authorization['captured'][s.identifier] for s in policy.payloads[1:]}
                or manifest!=authorization['manifest']):
            raise ValueError('AUTHORIZED_CAPTURE_MUTATION')
    _check_manifest(manifest)
    if set(buffers)!=set(dict(SELECTED)) or any(type(v) is not bytes for v in buffers.values()):
        raise ValueError('INVALID_CAPTURE')
    expected=manifest['artifact_hashes']
    if mode=='synthetic_validation' and set(expected.values()) & {s.sha256 for s in _SPECS[1:]}:
        raise ValueError('REAL_ARTIFACT_IN_SYNTHETIC_CAPTURE')
    actual={k:hashlib.sha256(v).hexdigest() for k,v in buffers.items()}
    if actual!=expected:
        raise ValueError('ARTIFACT_DIGEST_MISMATCH')
    if mode=='development_validation' and actual!={s.identifier:s.sha256 for s in _SPECS[1:]}:
        raise ValueError('UNAPPROVED_ARTIFACT_DIGEST')
    app={k:joblib.load(io.BytesIO(buffers[k])) for k in sorted(buffers)}
    ref={k:joblib.load(io.BytesIO(buffers[k])) for k in sorted(buffers)}
    initial=(fitted_state(app),fitted_state(ref))
    for graph in (app,ref):
        for role in sorted(graph):
            _check_artifact(graph[role],role,manifest)
    if (fitted_state(app),fitted_state(ref))!=initial:
        raise ValueError('ARTIFACT_STATE_MUTATION')
    provenance=json.dumps(manifest['provenance'],sort_keys=True,separators=(',',':'))
    metadata=DevelopmentBundleMetadata(
        'development-selection-bundle' if mode=='development_validation' else 'synthetic-validation-bundle',
        tuple(sorted(actual.items())),MANIFEST_SHA256 if mode=='development_validation' else content_sha256(manifest),
        provenance,runtime_versions(),mode)
    graph_models={'wdl_classifier':app['wdl']['model'],'ou_base':app['ou']['base_pipeline'],
                  'ou_calibrated':app['ou']['model'],'home_goals':app['goals']['models']['home_goals'],
                  'away_goals':app['goals']['models']['away_goals']}
    components=[]
    for role,model in graph_models.items():
        parent='goals' if role.endswith('goals') else 'wdl' if role=='wdl_classifier' else 'ou'
        pipeline=app['ou']['base_pipeline'] if role=='ou_calibrated' else model
        fs='CS' if parent=='goals' else 'C'
        raw=tuple(feature_columns(fs))
        estimator=pipeline.named_steps['estimator']
        cm=ComponentMetadata(ROLE_IDS[role],role,fs,raw,tuple(pipeline.named_steps['preprocess'].get_feature_names_out()),
            ROLE_IDS['ou_base']+'/preprocess' if parent=='ou' else ROLE_IDS[role]+'/preprocess',True,
            () if parent=='goals' else tuple(enumerate(['H','D','A'] if parent=='wdl' else [0,1])),
            type(estimator).__module__+'.'+type(estimator).__qualname__,
            content_sha256(manifest['feature_columns']),content_sha256(manifest['provenance']),
            Provenance('selected-artifact/'+parent,'Verified capture; historical training provenance retained',actual[parent]),
            ROLE_IDS['ou_base'] if role=='ou_calibrated' else None,
            'sigmoid' if role=='ou_calibrated' else 'none')
        components.append(Component(cm,model))
    bundle=_seal_acquisition(metadata,tuple(components))
    result=AcquiredArtifacts(bundle,ref,app,dict(buffers),dict(actual),dict(graphs=initial))
    result.check()
    return result


def capture_synthetic(buffers, manifest):
    """Test-only in-memory bytes; never issues real-development evidence."""
    return _deserialize_verified(buffers,manifest,'synthetic_validation')
