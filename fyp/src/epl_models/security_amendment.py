"""Exact pending security amendment; cannot grant readiness or test authorization."""
import hashlib
import json

from .frozen_evidence import CandidateEvidenceId, FrozenSnapshotId, ProtectedFileId, candidate_bytes, protected_bytes
from .frozen_evidence import repo_path
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from .frozen_evidence import HistoricalPublicationId, historical_bytes
from .release_history import HISTORICAL_BLOB_SHA256
from .release_contract import canonical_bytes
from types import MappingProxyType

AMENDMENT='reports/increment2-v1/published/post_selection_security_amendment-v1.json'
PROTECTED_CHANGES=('src/epl_models/ablation.py','src/epl_models/validation_data.py',
                   'src/epl_models/experiments.py','tests/models/test_validation.py',
                   'src/epl_models/cli.py','src/epl_models/core_cli.py',
                   'src/epl_models/ablation_cli.py','src/epl_models/validation_cli.py')
IMPLEMENTATION_FILES=('src/epl_models/frozen_evidence.py','src/epl_models/security_amendment.py',
                      'src/epl_models/readiness.py','src/epl_models/resolutions.py',
                      'tests/models/test_frozen_evidence.py','tests/models/test_security_amendment.py',
                      'tests/models/test_candidate_resolution.py','tests/models/test_readiness.py',
                      'src/epl_models/git_metadata.py','tests/models/test_git_metadata.py')
LEDGER_HASH='48dc8e85dc7e3b99d3540c2ed9510e897e4d70ebbc76f3ca6fbe6055dc240367'
MATCH_HASH='178e98875598678ddcae1e446efef24eee4da201a149523fa15236203de737c9'

AMENDMENT_V2='reports/increment2-v1/published/post_selection_security_amendment-v2.json'
_MODIFIED_V2=(
    '.gitignore', 'README.md',
    'src/epl_models/readiness.py', 'src/epl_models/security_amendment.py',
    'src/epl_models/frozen_evidence.py', 'src/epl_models/git_metadata.py',
    'tests/models/test_readiness.py', 'tests/models/test_security_amendment.py',
    'tests/models/test_frozen_evidence.py', 'tests/models/test_git_metadata.py',
    'docs/increment2_readiness.md', 'docs/increment2_security_amendment.md')
_ADDED_V2=(
    'src/epl_models/release_contract.py', 'src/epl_models/release_history.py',
    'src/epl_models/release_gate.py', 'src/epl_models/release_readiness.py',
    'src/epl_models/release_authorization.py', 'src/epl_models/release_cli.py',
    'src/epl_models/execution_environment.py', 'src/epl_models/runtime_windows.py',
    'src/epl_models/execution_journal.py', 'src/epl_models/final_test_data.py',
    'src/epl_models/final_test_metrics.py', 'src/epl_models/final_test.py',
    'src/epl_models/release_results.py', 'config/experiments/final_test_gate-v2.json',
    'docs/increment2_final_test_gate.md', AMENDMENT_V2,
    'tests/models/conftest.py', 'tests/models/test_release_contract.py',
    'tests/models/test_release_history.py', 'tests/models/test_release_gate.py',
    'tests/models/test_release_readiness.py', 'tests/models/test_release_authorization.py',
    'tests/models/test_release_cli.py', 'tests/models/test_execution_environment.py',
    'tests/models/test_runtime_windows.py', 'tests/models/test_execution_journal.py',
    'tests/models/test_final_test_data.py', 'tests/models/test_final_test_metrics.py',
    'tests/models/test_final_test.py', 'tests/models/test_release_results.py',
    'tests/models/test_release_security.py')
IMPLEMENTATION_INVENTORY = MappingProxyType({**dict.fromkeys(_MODIFIED_V2, 'modified'),
                                          **dict.fromkeys(_ADDED_V2, 'added')})


def sha(raw):return hashlib.sha256(raw).hexdigest()


def expected_amendment():
    """Validate v1 against its exact historical subject, never today's source."""
    raw = historical_bytes(HistoricalPublicationId.AMENDMENT)
    if sha(raw) != HISTORICAL_BLOB_SHA256[AMENDMENT]:
        raise ValueError('Historical amendment blob mismatch')
    return json.loads(raw)


def validate_amendment(record):
    # Exact keys/values: no extra files, wildcard, status promotion or mutable
    # research values. Before review, after hashes describe only a proposal.
    if canonical_bytes(record)!=canonical_bytes(expected_amendment()):raise ValueError('Invalid or stale exact security amendment')
    return 'security_review_pending'


def load_amendment():
    raw=repo_path(AMENDMENT,{AMENDMENT},ROOT).read_bytes()
    if sha(raw)!=HISTORICAL_BLOB_SHA256[AMENDMENT]:
        raise ValueError('Historical amendment working bytes differ from pinned publication')
    record=json.loads(raw)
    validate_amendment(record)
    return record


def validate_semantics(ledger_bytes,match_roster_bytes):
    if sha(ledger_bytes)!=LEDGER_HASH or sha(match_roster_bytes)!=MATCH_HASH:
        raise ValueError('Security amendment semantic outputs changed')


def build_amendment_v2(before, after):
    """Pure proposal from exact reviewed bytes; no file or future commit creation."""
    if (type(before) is not dict or set(before) != set(_MODIFIED_V2)
            or type(after) is not dict or set(after) != set(IMPLEMENTATION_INVENTORY) - {AMENDMENT_V2}
            or any(type(raw) is not bytes for raw in (*before.values(), *after.values()))):
        raise ValueError('Amendment requires the exact planned byte inventory')
    changes = {}
    for path, kind in IMPLEMENTATION_INVENTORY.items():
        entry = {'change_kind': kind, 'before_sha256': sha(before[path]) if kind == 'modified' else None}
        if path == AMENDMENT_V2:
            entry['hash_scope'] = 'excluded_self_reference'
        else:
            entry['after_sha256'] = sha(after[path])
        changes[path] = entry
    return {
        'schema_version': 'post-selection-security-amendment-v2',
        'base_commit': '9ca89b0fc9e7867fc70cba7eb98ea156296a4779',
        'previous_implementation': {'commit': '52d88851672492fcc58764e2a4c3235ec6fe9fa6',
                                    'tree': '6218b3f5aa5f10cd81235afe4f2b67891bbfc2c5'},
        'historical_blob_sha256': dict(HISTORICAL_BLOB_SHA256),
        'change_classification': 'final_test_release_gate_implementation',
        'hash_scope': 'before: exact pinned Git blob; after: exact reviewed candidate bytes',
        'changes': changes, 'review_status': 'review_pending', 'security_commit_bound': False,
        'modeling_selection_semantics_unchanged': True,
        'ready_for_separate_human_authorization': False, 'final_test_authorized': False,
        'human_final_test_authorization': 'absent'}


def validate_amendment_v2(record, before, after):
    expected = build_amendment_v2(before, after)
    if canonical_bytes(record) != canonical_bytes(expected):
        raise ValueError('Invalid exact pending amendment-v2 inventory or bindings')
    return 'security_review_pending'
