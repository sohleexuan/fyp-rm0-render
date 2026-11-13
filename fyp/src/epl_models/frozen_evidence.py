"""Only Git-blob gateway: closed domains bind a single historical snapshot and path."""
from enum import Enum
from dataclasses import dataclass
import re
from pathlib import Path, PureWindowsPath
from types import MappingProxyType
import stat
from subprocess import check_output as _subprocess_check_output
ROOT = Path(__file__).resolve().parents[2]
from .git_metadata import ReleasePosition, release_commit_metadata


class ReleaseEvidenceId(Enum):
    AMENDMENT_AT_C = (ReleasePosition.HEAD, 'reports/increment2-v1/published/post_selection_security_amendment-v2.json')
    AMENDMENT_AT_A = (ReleasePosition.PARENT, 'reports/increment2-v1/published/post_selection_security_amendment-v2.json')
    AMENDMENT_AT_R = (ReleasePosition.GRANDPARENT, 'reports/increment2-v1/published/post_selection_security_amendment-v2.json')
    AMENDMENT_AT_U = (ReleasePosition.GREATGRANDPARENT, 'reports/increment2-v1/published/post_selection_security_amendment-v2.json')
    ATTESTATION_AT_A = (ReleasePosition.HEAD, 'reports/increment2-v1/published/security_review_attestation-v2.json')
    ATTESTATION_AT_R = (ReleasePosition.PARENT, 'reports/increment2-v1/published/security_review_attestation-v2.json')
    ATTESTATION_AT_U = (ReleasePosition.GRANDPARENT, 'reports/increment2-v1/published/security_review_attestation-v2.json')
    READINESS_AT_R = (ReleasePosition.HEAD, 'reports/increment2-v1/published/final_test_readiness-v3.json')
    READINESS_AT_U = (ReleasePosition.PARENT, 'reports/increment2-v1/published/final_test_readiness-v3.json')
    AUTHORIZATION_AT_U = (ReleasePosition.HEAD, 'reports/increment2-v1/published/final_test_authorization-v1.json')


@dataclass(frozen=True)
class _ResolvedSnapshot:
    value: str

class FrozenSnapshotId(Enum):
    CORE = 'c8a561b991139b8db75fe82fb8f1ebdc5a20f64f'
    VALIDATION = 'af1b18e787063996482bb1d385a68e8641ace45f'
    SELECTION = 'f69a3f2cf4f6569765507dfba7ff9c2955443f49'
    ATTESTATION = '9ca89b0fc9e7867fc70cba7eb98ea156296a4779'

class HistoricalPublicationId(Enum):
    QUALITY = 'reports/increment1-v1/quality_summary.json'
    WARNINGS = 'reports/increment1-v1/warnings.csv'
    CALIBRATION = 'reports/increment2-v1/published/calibration_comparison-v1.json'
    RESOLUTIONS = 'reports/increment2-v1/published/candidate_resolutions-v1.json'
    CANDIDATES = 'reports/increment2-v1/published/core_candidates-v1.json'
    HYPERPARAMETERS = 'reports/increment2-v1/published/core_hyperparameters-v1.json'
    BASELINES = 'reports/increment2-v1/published/development_baselines-v1.json'
    SHORTLIST = 'reports/increment2-v1/published/experimental_validation_shortlist-v1.json'
    ABLATION = 'reports/increment2-v1/published/feature_ablation-v1.json'
    ROSTER = 'reports/increment2-v1/published/final_test_match_metadata_roster-v1.json'
    READINESS_V1 = 'reports/increment2-v1/published/final_test_readiness-v1.json'
    READINESS_V2 = 'reports/increment2-v1/published/final_test_readiness-v2.json'
    AMENDMENT = 'reports/increment2-v1/published/post_selection_security_amendment-v1.json'
    REPRODUCIBILITY = 'reports/increment2-v1/published/reproducibility.json'
    ATTESTATION = 'reports/increment2-v1/published/security_review_attestation-v1.json'
    SELECTION = 'reports/increment2-v1/published/selection_manifest-v1.json'
    FREEZE = 'reports/increment2-v1/published/selection_review_freeze-v1.json'
    SUPPORT = 'reports/increment2-v1/published/validation_feature_support-v1.json'
    METRICS = 'reports/increment2-v1/published/validation_metrics-v1.json'

class CandidateEvidenceId(Enum):
    ROSTER = 'config/experiments/final_test_roster-v1.json'
    SHORTLIST = 'reports/increment2-v1/published/experimental_validation_shortlist-v1.json'
    METRICS = 'reports/increment2-v1/published/validation_metrics-v1.json'
    MANIFEST = 'reports/increment2-v1/published/selection_manifest-v1.json'
    SUPPORT = 'reports/increment2-v1/published/validation_feature_support-v1.json'
    CORE = 'reports/increment2-v1/published/core_hyperparameters-v1.json'

class ProtectedFileId(Enum):
    FILE_000 = '.python-version'
    FILE_001 = 'config/experiments/ablation-v1.json'
    FILE_002 = 'config/experiments/core_search-v1.json'
    FILE_003 = 'config/experiments/feature_sets-v1.json'
    FILE_004 = 'config/experiments/final_test_gate-v1.json'
    FILE_005 = 'config/experiments/increment2-v1.json'
    FILE_006 = 'config/experiments/validation_selection-v1.json'
    FILE_007 = 'config/pipeline.json'
    FILE_008 = 'docs/increment2_protocol.md'
    FILE_009 = 'docs/increment2_validation_selection.md'
    FILE_010 = 'pyproject.toml'
    FILE_011 = 'reports/increment2-v1/published/calibration_comparison-v1.json'
    FILE_012 = 'reports/increment2-v1/published/core_candidates-v1.json'
    FILE_013 = 'reports/increment2-v1/published/development_baselines-v1.json'
    FILE_014 = 'reports/increment2-v1/published/feature_ablation-v1.json'
    FILE_015 = 'reports/increment2-v1/published/reproducibility.json'
    FILE_016 = 'requirements.lock'
    FILE_017 = 'src/epl_models/__init__.py'
    FILE_018 = 'src/epl_models/__main__.py'
    FILE_019 = 'src/epl_models/ablation.py'
    FILE_020 = 'src/epl_models/ablation_cli.py'
    FILE_021 = 'src/epl_models/baselines.py'
    FILE_022 = 'src/epl_models/candidates.py'
    FILE_023 = 'src/epl_models/cli.py'
    FILE_024 = 'src/epl_models/core_cli.py'
    FILE_025 = 'src/epl_models/core_experiments.py'
    FILE_026 = 'src/epl_models/data.py'
    FILE_027 = 'src/epl_models/experiments.py'
    FILE_028 = 'src/epl_models/features.py'
    FILE_029 = 'src/epl_models/metrics.py'
    FILE_030 = 'src/epl_models/poisson.py'
    FILE_031 = 'src/epl_models/preprocessing.py'
    FILE_032 = 'src/epl_models/splits.py'
    FILE_033 = 'src/epl_models/validation.py'
    FILE_034 = 'src/epl_models/validation_cli.py'
    FILE_035 = 'src/epl_models/validation_data.py'
    FILE_036 = 'src/epl_pipeline/__init__.py'
    FILE_037 = 'src/epl_pipeline/__main__.py'
    FILE_038 = 'src/epl_pipeline/acquisition.py'
    FILE_039 = 'src/epl_pipeline/cleaning.py'
    FILE_040 = 'src/epl_pipeline/cli.py'
    FILE_041 = 'src/epl_pipeline/features.py'
    FILE_042 = 'src/epl_pipeline/io.py'
    FILE_043 = 'src/epl_pipeline/pipeline.py'
    FILE_044 = 'tests/conftest.py'
    FILE_045 = 'tests/fixtures/README.md'
    FILE_046 = 'tests/fixtures/real/manifest.json'
    FILE_047 = 'tests/models/test_ablation.py'
    FILE_048 = 'tests/models/test_candidates.py'
    FILE_049 = 'tests/models/test_foundation.py'
    FILE_050 = 'tests/models/test_validation.py'
    FILE_051 = 'tests/test_cleaning.py'
    FILE_052 = 'tests/test_dependency_smoke.py'
    FILE_053 = 'tests/test_features.py'
    FILE_054 = 'tests/test_leakage.py'
    FILE_055 = 'tests/test_pipeline.py'
    FILE_056 = 'tests/test_protocol_freeze.py'
    FILE_057 = 'tests/test_synthetic_pipeline.py'

class AblationEvidenceId(Enum):
    SOURCE_000 = 'config/experiments/core_search-v1.json'
    FEATURES = 'config/experiments/feature_sets-v1.json'
    SOURCE_002 = 'config/experiments/increment2-v1.json'
    CORE = 'reports/increment2-v1/published/core_candidates-v1.json'
    FREEZE = 'reports/increment2-v1/published/core_hyperparameters-v1.json'
    SOURCE_005 = 'requirements.lock'
    SOURCE_006 = 'src/epl_models/__init__.py'
    SOURCE_007 = 'src/epl_models/__main__.py'
    SOURCE_008 = 'src/epl_models/baselines.py'
    SOURCE_009 = 'src/epl_models/candidates.py'
    SOURCE_010 = 'src/epl_models/cli.py'
    SOURCE_011 = 'src/epl_models/core_cli.py'
    SOURCE_012 = 'src/epl_models/core_experiments.py'
    SOURCE_013 = 'src/epl_models/data.py'
    SOURCE_014 = 'src/epl_models/experiments.py'
    SOURCE_015 = 'src/epl_models/features.py'
    SOURCE_016 = 'src/epl_models/metrics.py'
    SOURCE_017 = 'src/epl_models/poisson.py'
    SOURCE_018 = 'src/epl_models/preprocessing.py'
    SOURCE_019 = 'src/epl_models/splits.py'

class ValidationEvidenceId(Enum):
    PROTOCOL = 'config/experiments/increment2-v1.json'
    FREEZE = 'reports/increment2-v1/published/core_hyperparameters-v1.json'
    FEATURES = 'config/experiments/feature_sets-v1.json'
    SHORTLIST = 'reports/increment2-v1/published/experimental_validation_shortlist-v1.json'

_SNAPSHOTS = MappingProxyType({CandidateEvidenceId:FrozenSnapshotId.SELECTION,
    ProtectedFileId:FrozenSnapshotId.SELECTION, AblationEvidenceId:FrozenSnapshotId.CORE,
    ValidationEvidenceId:FrozenSnapshotId.VALIDATION,
    HistoricalPublicationId:FrozenSnapshotId.ATTESTATION})
_cache = {}

def validate_relative(value):
    if not isinstance(value,str) or not value or '\\' in value:raise ValueError('Expected canonical repository-relative path')
    windows=PureWindowsPath(value)
    if windows.drive or windows.root or value.startswith('/') or any(c in ('','..','.') for c in value.split('/')) or ':' in value:
        raise ValueError('Absolute, rooted, drive-relative or traversal path rejected')


def repo_path(value,allowlist,root=None):
    """Check original canonical syntax and every descendant before file I/O."""
    validate_relative(value)
    if value not in allowlist:raise ValueError('Path outside explicit trust-domain allowlist')
    root=Path(ROOT if root is None else root).resolve()
    target=root
    for component in value.split('/'):
        target=target/component
        if target.is_symlink() or target.is_junction():raise ValueError('Repository descendant redirection rejected')
        try:info=target.lstat()
        except FileNotFoundError:raise ValueError('Missing allowlisted path') from None
        try:attributes=info.st_file_attributes
        except AttributeError:attributes=0
        if attributes&stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('Repository descendant reparse point rejected')
    if not target.resolve().is_relative_to(root):raise ValueError('Path escapes trusted root')
    return target


def _binding(identifier):
    domain=type(identifier)
    # Validate the actual declared object before snapshot, cache or I/O access.
    if (not any(domain is allowed for allowed in
                (CandidateEvidenceId,ProtectedFileId,AblationEvidenceId,ValidationEvidenceId,HistoricalPublicationId,ReleaseEvidenceId))
            or not any(identifier is member for member in domain.__members__.values())):
        raise ValueError('Expected a closed evidence identifier, never a path, snapshot or revision')
    if domain is ReleaseEvidenceId:
        position, path = identifier.value
        commit = release_commit_metadata(position)['commit']
        if type(commit) is not str or re.fullmatch('[0-9a-f]{40}', commit) is None:
            raise ValueError('Release snapshot must resolve to a full Git object ID')
        return _ResolvedSnapshot(commit), path
    return _SNAPSHOTS[domain],identifier.value


def path_for(identifier):
    return _binding(identifier)[1]


def _read(identifier):
    snapshot,path=_binding(identifier)
    # Re-check mutable working-path redirection before any cached content access.
    allowed = ({member.value[1] for member in ReleaseEvidenceId} if type(identifier) is ReleaseEvidenceId
               else {member.value for member in type(identifier)})
    repo_path(path,allowed)
    key=(snapshot,identifier)
    if key not in _cache:
        _cache[key]=_subprocess_check_output(['git','show',snapshot.value+':'+path],cwd=ROOT,timeout=30)
    return _cache[key]


def candidate_bytes(identifier):
    if type(identifier) is not CandidateEvidenceId:raise ValueError('Expected CandidateEvidenceId')
    return _read(identifier)


def protected_bytes(identifier):
    if type(identifier) is not ProtectedFileId:raise ValueError('Expected ProtectedFileId')
    return _read(identifier)


def ablation_bytes(identifier):
    if type(identifier) is not AblationEvidenceId:raise ValueError('Expected AblationEvidenceId')
    return _read(identifier)


def validation_bytes(identifier):
    if type(identifier) is not ValidationEvidenceId:raise ValueError('Expected ValidationEvidenceId')
    return _read(identifier)


def historical_bytes(identifier):
    if type(identifier) is not HistoricalPublicationId:raise ValueError('Expected HistoricalPublicationId')
    return _read(identifier)


def release_bytes(identifier):
    if type(identifier) is not ReleaseEvidenceId:raise ValueError('Expected ReleaseEvidenceId')
    return _read(identifier)
