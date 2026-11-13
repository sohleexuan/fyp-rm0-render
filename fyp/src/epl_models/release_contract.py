"""Pure, closed release documents. Parsing never grants payload access."""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
import re
from urllib.parse import urlsplit


@dataclass(frozen=True)
class CanonicalDocument:
    value: dict
    raw: bytes
    sha256: str


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def _constant(value):
    raise ValueError('Non-finite JSON number')


def _finite(value):
    if type(value) is float and not math.isfinite(value):
        raise ValueError('Non-finite JSON number')
    if type(value) is dict:
        for child in value.values():
            _finite(child)
    elif type(value) is list:
        for child in value:
            _finite(child)


def canonical_bytes(value):
    _finite(value)
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False,
                       allow_nan=False) + '\n').encode('utf-8')


def _pattern(pattern, value):
    if type(value) is not str or re.fullmatch(pattern, value, flags=re.ASCII) is None:
        raise ValueError('Invalid release identifier')


def _sha256(value):
    _pattern(r'[0-9a-f]{64}', value)


def _oid(value):
    _pattern(r'[0-9a-f]{40}', value)


def _ledger_id(value):
    _pattern(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', value)


def _run_id(value):
    _pattern(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', value)
    if value.upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'{p}{i}' for p in ('COM', 'LPT') for i in range(1, 10))}:
        raise ValueError('Reserved Windows run ID')


def _utc(value):
    _pattern(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z', value)
    datetime.strptime(value, '%Y-%m-%dT%H:%M:%S.%fZ')


def _commit_utc(value):
    _pattern(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', value)
    datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ')


def _score(value):
    if type(value) is not float or not math.isfinite(value) or value < 0:
        raise ValueError('Metric must be a finite nonnegative JSON float')


def _check(value, specification):
    if type(specification) is dict:
        if type(value) is not dict or value.keys() != specification.keys():
            raise ValueError('Unexpected release fields')
        for key, child in specification.items():
            _check(value[key], child)
    elif callable(specification):
        specification(value)
    elif type(value) is not type(specification) or value != specification:
        raise ValueError('Invalid release field')


_PUB = 'reports/increment2-v1/published/'
_COMPONENTS = {'goals': 'poisson_goals_CS_raw', 'ou': 'lr_ou_C_sigmoid', 'wdl': 'lr_wdl_C_raw'}
_HASHES = {role: _sha256 for role in _COMPONENTS}
_DATASET_HASHES = {name: _sha256 for name in ('features', 'labels', 'matches', 'splits')}
_ENVELOPE = {'dataset_version': 'increment1-v1', 'dataset_hashes': _DATASET_HASHES,
             'match_metadata_roster': {'path': _PUB + 'final_test_match_metadata_roster-v1.json', 'sha256': _sha256}}
_RESULT = {
    'schema_version': 'final-test-execution-result-v1', 'ledger_id': _ledger_id,
    'authorization_sha256': _sha256, 'authorization_commit': _oid,
    'readiness_sha256': _sha256, 'readiness_commit': _oid,
    'implementation_commit': _oid, 'run_id': _run_id, 'state': 'completed',
    'event_sequence': 3, 'recorded_at_utc': _utc,
    'decoded_final_test_row_count': 2280, 'evaluated_match_count': 760, 'frozen_cohort_count': 760,
    'aggregate_metrics': {role: {'name': 'mean_poisson_deviance' if role == 'goals' else 'log_loss',
                                  'value': _score, 'sample_count': 760} for role in _COMPONENTS},
    'metric_contract': {'path': 'config/experiments/final_test_gate-v2.json', 'sha256': _sha256,
                        'commit': _oid, 'pointer': '/aggregate_result_contract'},
    'selected_components': _COMPONENTS, 'selected_artifact_hashes': _HASHES,
    'dataset_envelope': _ENVELOPE,
    'execution_invariants': {'fitting_performed': False, 'calibration_fitting_performed': False,
                             'candidate_selection_performed': False, 'reselection_performed': False},
    'counter_status': 'exact', 'failure_reason_code': None}


def _text(value):
    if type(value) is not str or not value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError('Expected nonempty auditable text')


def _evidence_uri(value):
    _text(value)
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or '\\' in value or any(c.isspace() for c in value)):
        raise ValueError('Expected HTTPS evidence reference without credentials')


def _hex16(value): _pattern(r'[0-9a-f]{16}', value)
def _hex32(value): _pattern(r'[0-9a-f]{32}', value)


def _ref(name, *, committed=False, tree=False):
    result = {'path': _PUB + name, 'sha256': _sha256}
    if committed: result['commit'] = _oid
    if tree: result['tree'] = _oid
    return result


_IMPLEMENTATION = {'commit': _oid, 'tree': _oid}
_AUTHORIZATION = {
    'schema_version': 'final-test-authorization-v1', 'decision': 'authorized', 'final_test_authorized': True,
    'readiness': _ref('final_test_readiness-v3.json', committed=True, tree=True),
    'reviewed_implementation': _IMPLEMENTATION,
    'human_decision': {'authorizer_role': 'human_user', 'statement': _text,
                       'evidence_ref': {'uri': _evidence_uri, 'record_locator': _text, 'statement_sha256': _sha256}},
    'scope': {'operation': 'evaluate_frozen_selected_components_once', 'run_id': _run_id,
              **_ENVELOPE, 'selected_components': _COMPONENTS, 'artifact_hashes': _HASHES},
    'execution': {'ledger_id': _ledger_id, 'journal_path': '.runtime/final_test/execution.sqlite3',
                  'journal_binding': {'initial_sha256': _sha256, 'volume_serial_number': _hex16,
                                      'repository_root_file_id': _hex32, 'journal_file_id': _hex32},
                  'max_attempts': 1, 'head_policy': 'authorization_commit_only',
                  'retry_policy': 'new_explicit_review_and_authorization'}}
_MANIFEST = {
    'schema_version': 'final-test-evaluation-manifest-v1', 'status': 'selection_frozen',
    'frozen_at_utc': _commit_utc, 'selection_code_commit': 'f69a3f2cf4f6569765507dfba7ff9c2955443f49',
    'working_tree_clean': True, 'dataset_version': 'increment1-v1',
    'dataset_hashes': {name + '.csv': _sha256 for name in _DATASET_HASHES},
    **{key: _sha256 for key in ('protocol_sha256', 'feature_sets_sha256', 'roster_sha256', 'dependency_lock_sha256')},
    'selected_components': _COMPONENTS, 'candidate_resolutions': _ref('candidate_resolutions-v1.json'),
    'artifact_hashes': _HASHES, 'validation_selection_completed': True, 'test_evaluation_started': False}
_ATTESTATION_REF = _ref('security_review_attestation-v2.json', committed=True, tree=True)
_READINESS = {
    'schema_version': 'final-test-readiness-v3', 'readiness_state': 'ready_for_separate_human_authorization',
    **{key: True for key in ('selection_review_passed', 'selection_frozen', 'implementation_security_review_passed',
                            'security_attestation_independent_review_passed', 'semantic_invariants_passed',
                            'readiness_checks_passed', 'ready_for_separate_human_authorization')},
    'final_test_authorized': False,
    'subject': {'parent_readiness': _ref('final_test_readiness-v2.json'),
                'historical_security_amendment': _ref('post_selection_security_amendment-v1.json'),
                'security_amendment': _ref('post_selection_security_amendment-v2.json'),
                'security_attestation': _ATTESTATION_REF, 'reviewed_implementation': _IMPLEMENTATION,
                'selection_manifest': _ref('selection_manifest-v1.json'),
                'selection_freeze': _ref('selection_review_freeze-v1.json'),
                'gate_contract': {'path': 'config/experiments/final_test_gate-v2.json', 'sha256': _sha256}},
    'evaluation_manifest': _MANIFEST,
    'validation_primary_metrics': {'goals': {'name': 'mean_poisson_deviance', 'value': 1.1651717438466576},
                                   'ou': {'name': 'log_loss', 'value': 0.6399379162076287},
                                   'wdl': {'name': 'log_loss', 'value': 0.9440383646073651}},
    'data_boundary': {'match_metadata_roster': _ENVELOPE['match_metadata_roster'],
                      'evidence_source': _ATTESTATION_REF, 'generation_scope': 'metadata_and_opaque_integrity_only',
                      'final_test_rows_decoded': 0, 'final_test_rows_evaluated': 0,
                      'training_performed': False, 'calibration_performed': False, 'reselection_performed': False}}


def _counter(value):
    if type(value) is not int or value < 0:
        raise ValueError('Expected nonnegative integer counter')


def _sequence(value):
    _counter(value)
    if value == 0: raise ValueError('Expected positive event sequence')


def _counter_status(value):
    if type(value) is not str or value not in ('exact', 'lower_bound'):
        raise ValueError('Unknown counter status')


def _failure_code(value):
    if type(value) is not str or value not in (
            'run_directory_creation_failed', 'runtime_layout_changed', 'input_integrity_failed',
            'payload_decode_failed', 'evaluation_failed', 'runtime_output_failed', 'interrupted', 'internal_error'):
        raise ValueError('Unknown failure reason code')


_FAILURE = {**{k: _RESULT[k] for k in ('ledger_id', 'authorization_sha256', 'authorization_commit',
                                     'readiness_sha256', 'readiness_commit', 'implementation_commit', 'run_id', 'recorded_at_utc')},
            'schema_version': 'final-test-execution-failure-v1', 'state': 'failed',
            'event_sequence': _sequence, 'decoded_row_count': _counter, 'evaluated_row_count': _counter,
            'counter_status': _counter_status, 'failure_reason_code': _failure_code}
_SUMMARY = {
    'schema_version': 'final-test-evaluation-summary-v1',
    'authorization': _ref('final_test_authorization-v1.json', committed=True, tree=True),
    'readiness': _ref('final_test_readiness-v3.json', committed=True, tree=True),
    'reviewed_implementation': _IMPLEMENTATION,
    'journal': {'path': '.runtime/final_test/execution.sqlite3', 'schema_version': 1, 'ledger_id': _ledger_id},
    'journal_result_sha256': _sha256,
    'completion_evidence': {'attempt_id': 1, 'event_sequence': 3, 'event_kind': 'evaluation_completed', 'recorded_at_utc': _utc},
    'result': _RESULT}


def threat_model():
    """Approach C: deterministic validation with bounded integrity safeguards."""
    return {
        'schema_version': 'bounded-environment-threat-model-v1',
        'trusted_components_and_startup': [
            'windows_os_and_enforcement', 'prescribed_cpython_interpreter_and_bootstrap',
            'reviewed_native_dependencies_at_approved_origins',
            'prescribed_native_search_environment_at_startup'],
        'excluded_attacker_capabilities': [
            'malicious_same_user_concurrent_dll_namespace_manipulation_and_new_name_planting',
            'arbitrary_hostile_native_code_already_executing_in_process'],
        'enforced_guarantees': [
            'exact_installation_manifest_validation',
            'verified_source_only_protected_python_execution',
            'exact_importer_sequence_and_identity', 'first_load_dependency_anchor',
            'protected_origin_and_loader_type_validation',
            'existing_file_identity_and_content_pins',
            'rejection_before_evaluation_on_supported_check_failure',
            'exception_safe_lease_cleanup',
            'persistent_mutations_at_explicit_verification_boundaries'],
        'unsupported_guarantees': {
            'native_code_sandbox': False, 'complete_transitive_dll_closure': False,
            'existing_file_pins_reserve_absent_filenames': False,
            'directory_membership_sealed': False,
            'arbitrary_future_loadlibrary_controlled': False},
        'residual_risks': [
            'dll_planting_between_validation_and_native_resolution_including_later_native_loads',
            'mutations_fully_restored_between_verification_boundaries'],
        'authorization': {'separate_human_authorization_required': True,
                          'human_authorization': 'absent', 'final_test_authorized': False}}


def environment_contract():
    """Reviewed installation policy; never an authorization or runtime token."""
    return {
        'schema_version': 'execution-environment-v1',
        'threat_model': threat_model(),
        'importer_policy': {
            "schema_version": "verified-six-importer-anchor-v1",
            "bootstrap_order": [
                "_frozen_importlib.BuiltinImporter",
                "_frozen_importlib.FrozenImporter",
                "_frozen_importlib_external.PathFinder"
            ],
            "additional_bootstrap_importers": 0,
            "distribution": "six",
            "version": "1.17.0",
            "normalized_path": "VERIFIED_VENV_PURELIB/six.py",
            "source_sha256": "c51c91f703d3d4b3696c923cb5fec213e05e75d9215393befac7f2fa6a3904df",
            "hook_object": "anchored_six._importer",
            "hook_class": "anchored_six._SixMetaPathImporter",
            "hook_index": 3,
            "hook_count": 1,
            "known_module_count": 55,
            "known_module_sha256": "b1ccb52f832e26d50827947cf144f7389f3a78c6d7e210fb700d8de83afddeff",
            "runtime_method_sha256": "61d3fee7cf769bf6ea8310d795b3d5073665f08a601a35a4671fb9daa6dc2b64",
            "anchor_before_lease_yield": True,
            "lazy_transition": "one_fixed_pre_yield_sequence_then_exact_identity_freeze",
            "approved_dependency_sequence": ["pandas", "dateutil.tz", "sklearn", "xgboost",
                "six.moves", "six.moves._thread", "six.moves.winreg", "six.moves.configparser", "six.moves.urllib.parse"],
            "establishment_mode": "same_process_verified_first_load_identity_anchor",
            "identity_storage": "retained_strong_references_compared_with_is",
            "identity_scope": [
                "environment_lease",
                "process",
                "establishment_thread",
                "six_module",
                "importer",
                "importer_class",
                "known_modules_dictionary",
                "all_55_key_value_objects",
                "covered_classes_methods_code_closures_globals"
            ],
            "establishment_attempts_per_lease": 1,
            "same_process_only": True,
            "cross_process_reuse_permitted": False,
            "serialization_permitted": False,
            "single_thread_establishment_required": True,
            "verification_boundaries": [
                "after_approved_dependency_loading",
                "before_payload_access",
                "verification_lease_exit"
            ],
            "monitoring_scope": "persistent_state_at_explicit_boundaries_not_restored_transient_mutations",
            "final_test_authorized": False
        },
        'project': {'name': 'epl-pipeline', 'version': '0.1.0'},
        'registration_count': 2,
        'registrations': [
            {'role': 'installed_dist_info', 'root': 'VERIFIED_VENV_PURELIB',
             'directory': 'epl_pipeline-0.1.0.dist-info', 'authoritative': True},
            {'role': 'source_egg_info_mirror', 'root': 'VERIFIED_REPOSITORY_SRC',
             'directory': 'epl_pipeline.egg-info', 'authoritative': False}],
        'semantic_comparison_fields': ['Name', 'Version', 'Requires-Python', 'Requires-Dist', 'top_level'],
        'python': {'implementation': 'cpython', 'version': '3.12.2'},
        'sqlite_version': '3.43.1',
        'runtime_binary_sha256': {
            'python312.dll': '789a42ac160cef98f8925cb347473eeeb4e70f5513242e7faba5139ba06edf2d',
            'DLLs/sqlite3.dll': 'd1fd3040acddf6551540c2be6ff2e3738f7bd4dfd73f0e90a9400ff784dd15e6',
            'DLLs/_sqlite3.pyd': '04f645a32b0c58760cc6c71d09224fe90e50409ef5c81d69c85d151dfe65aff9'},
        'runtime_version_binding': 'exact_prevalidated_interpreter_and_sqlite_binary_bytes',
        'editable_pth': {'filename': '__editable__.epl_pipeline-0.1.0.pth',
                         'root': 'VERIFIED_REPOSITORY_SRC',
                         'policy': 'single_plain_path_to_verified_repository_src'},
        'direct_url': {'editable': True, 'root': 'VERIFIED_REPOSITORY_ROOT',
                       'policy': 'editable_true_url_matches_verified_repository_root'},
        'installation_manifest': {'schema_version': 'normalized-installation-v1',
                                  'algorithm': 'sha256_canonical_utf8_json_final_lf',
                                  'entry_count': 8728,
                                  'sha256': '1c6c6eda67553d712ff3fdbad9cf789c3bb1243639abfbaa14ea6371c3be6e3c'},
        'dependency_lock': {'path': 'requirements.lock',
                            'sha256': 'cecf70be2990677d4ddcd7529b69fe7cfcb28cfeec95b7a6f842019a982ee1b6',
                            'policy': 'exact_names_versions_plus_pip24_and_authoritative_project'},
        'dependency_versions': {
            'colorama': '0.4.6', 'iniconfig': '2.3.0', 'packaging': '26.3', 'pluggy': '1.6.0',
            'pygments': '2.21.0', 'pytest': '8.4.2', 'numpy': '2.2.6', 'scipy': '1.15.3',
            'pandas': '2.2.3', 'scikit-learn': '1.7.2', 'xgboost': '3.0.2', 'joblib': '1.5.2',
            'matplotlib': '3.10.6', 'contourpy': '1.4.0', 'cycler': '0.12.1', 'fonttools': '4.65.0',
            'kiwisolver': '1.5.1', 'pillow': '12.3.0', 'pyparsing': '3.3.2',
            'python-dateutil': '2.9.0.post0', 'pytz': '2026.3.post1', 'six': '1.17.0',
            'threadpoolctl': '3.6.0', 'tzdata': '2026.4', 'pip': '24.0', 'epl-pipeline': '0.1.0'},
        'generated_cache_policy': 'cpython312_or_pytest842_validated_source_header_only',
        'generated_cache_count_is_trust_anchor': False,
        'source_mirror_grants_authority': False,
        'startup_import_lines_permitted': False,
        'additional_startup_entries_permitted': False,
        'absolute_paths_permitted': False,
        'order_dependent_project_lookup_permitted': False,
        'trust_model': 'prevalidated_local_execution_environment',
        'startup_limitation': 'in_process_checks_detect_drift_not_undo_prior_execution'}


def gate_policy():
    """Return the closed configuration contract; its presence grants nothing."""
    return {
        'schema_version': 'final-test-gate-v2', 'contract_only': True,
        'final_test_authorized': False, 'journal_schema_version': 1,
        'environment_contract': environment_contract(),
        'parent_gate': {'path': 'config/experiments/final_test_gate-v1.json',
                        'sha256': 'ff73231cae606de5814bb94b004ccee3a933043002b51b6ad6aa1637d432a7ec'},
        'required_manifest_fields': ['schema_version', 'status', 'frozen_at_utc', 'selection_code_commit',
                                     'working_tree_clean', 'dataset_version', 'dataset_hashes', 'protocol_sha256',
                                     'feature_sets_sha256', 'roster_sha256', 'dependency_lock_sha256',
                                     'selected_components', 'candidate_resolutions', 'artifact_hashes',
                                     'validation_selection_completed', 'test_evaluation_started'],
        'manifest_location': '/evaluation_manifest',
        'manifest_schema': 'final-test-evaluation-manifest-v1',
        'canonical_readiness_path': _PUB + 'final_test_readiness-v3.json',
        'authorization_path': _PUB + 'final_test_authorization-v1.json',
        'journal_path': '.runtime/final_test/execution.sqlite3',
        'required_status': 'selection_frozen', 'selected_components': dict(_COMPONENTS),
        'candidate_resolution_count': 55, 'max_attempts': 1, 'no_bypass': True,
        'development_runner_test_access': False,
        'retry_policy': 'new_explicit_review_and_authorization',
        'aggregate_result_contract': {
            'schema_version': 'final-test-execution-result-v1',
            'frozen_cohort_count': 760, 'decoded_final_test_row_count': 2280, 'evaluated_match_count': 760,
            'metrics': {'goals': 'mean_poisson_deviance', 'ou': 'log_loss', 'wdl': 'log_loss'},
            'sample_unit': 'match', 'sample_count_per_component': 760,
            'finite_float_values_only': True, 'rounding_for_storage': False,
            'per_match_outputs_permitted': False,
            'canonical_storage': 'sqlite_blob_exact_utf8_json_with_final_lf',
            'mirror_policy': 'stored_bytes_only_after_durable_completion'},
        'prohibited_operations': ['fitting', 'calibration_fitting', 'candidate_selection', 'reselection'],
        'validation_order': ['canonical_schema', 'historical_anchors', 'reviewed_C_A_R_U_chain',
                             'source_configuration_dependency_runtime_closure', 'explicit_authorization_scope',
                             'sealed_input_and_selected_artifact_bindings', 'clean_repository_and_runtime',
                             'preexisting_unused_journal', 'durable_single_attempt_reservation', 'payload_access']}


def _closure(value):
    if type(value) is not dict or not value:
        raise ValueError('Expected complete reviewed closure')
    for path, digest in value.items():
        _pattern(r'[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*', path)
        if any(part in ('.', '..') for part in path.split('/')):
            raise ValueError('Noncanonical closure path')
        if not (path.startswith(('src/', 'config/', 'tests/', 'docs/', 'reports/increment2-v1/published/'))
                or path in ('.gitignore', '.python-version', 'README.md', 'pyproject.toml', 'requirements.lock')):
            raise ValueError('Path outside reviewed source and evidence closure')
        _sha256(digest)


_ATTESTATION = {
    'schema_version': 'security-review-attestation-v2',
    'subject': {'implementation_commit': _oid, 'implementation_tree': _oid,
                'base_commit': '9ca89b0fc9e7867fc70cba7eb98ea156296a4779',
                'amendment': _ref('post_selection_security_amendment-v2.json'), 'reviewed_closure': _closure},
    'review': {'reviewer_role': 'independent_implementation_reviewer', 'verdict': 'passed',
               'evidence_ref': {'uri': _evidence_uri, 'record_locator': _text},
               'findings': {'critical': 0, 'important': 0, 'minor': 0}, 'attestation_independent_review_claimed': False},
    'verification': {'synthetic_only': True, 'tests_passed': _sequence, 'tests_failed': 0, 'required_tests_skipped': 0,
                     'historical_publications_unchanged': True, 'modeling_selection_semantics_unchanged': True,
                     'source_configuration_dependency_closure_verified': True},
    'data_boundary': {'final_test_rows_decoded': 0, 'final_test_rows_evaluated': 0,
                      'research_training_performed': False, 'research_calibration_performed': False,
                      'reselection_performed': False},
    'authorization': {'promotes_readiness': False, 'final_test_authorized': False, 'human_final_test_authorization': 'absent'}}


def _amendment_schema():
    # Imports occur only during pure schema validation, never for file access.
    from .security_amendment import AMENDMENT_V2, IMPLEMENTATION_INVENTORY
    from .release_history import HISTORICAL_BLOB_SHA256
    changes = {}
    for path, kind in IMPLEMENTATION_INVENTORY.items():
        entry = {'change_kind': kind, 'before_sha256': _sha256 if kind == 'modified' else None}
        if path == AMENDMENT_V2: entry['hash_scope'] = 'excluded_self_reference'
        else: entry['after_sha256'] = _sha256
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


def validate_document(value, schema):
    if schema == 'final-test-evaluation-manifest-v1':
        _check(value, _MANIFEST)
        return
    if schema == 'security-review-attestation-v2':
        _check(value, _ATTESTATION)
        return
    if schema == 'post-selection-security-amendment-v2':
        _check(value, _amendment_schema())
        return
    if schema == 'final-test-execution-failure-v1':
        _check(value, _FAILURE)
        return
    if schema == 'final-test-evaluation-summary-v1':
        _check(value, _SUMMARY)
        result = value['result']
        validate_document(result, 'final-test-execution-result-v1')
        if (hashlib.sha256(canonical_bytes(result)).hexdigest() != value['journal_result_sha256']
                or value['journal']['ledger_id'] != result['ledger_id']
                or value['completion_evidence']['recorded_at_utc'] != result['recorded_at_utc']
                or value['reviewed_implementation']['commit'] != result['implementation_commit']):
            raise ValueError('Summary result binding mismatch')
        for name in ('authorization', 'readiness'):
            if any(value[name][key] != result[name + '_' + key] for key in ('sha256', 'commit')):
                raise ValueError('Summary release binding mismatch')
        return
    if schema == 'final-test-readiness-v3':
        _check(value, _READINESS)
        if value['data_boundary']['evidence_source'] != value['subject']['security_attestation']:
            raise ValueError('Readiness boundary attestation mismatch')
        return
    if schema == 'final-test-authorization-v1':
        _check(value, _AUTHORIZATION)
        decision = value['human_decision']
        if hashlib.sha256(decision['statement'].encode('utf-8')).hexdigest() != decision['evidence_ref']['statement_sha256']:
            raise ValueError('Human statement hash mismatch')
        return
    if schema == 'final-test-execution-result-v1':
        _check(value, _RESULT)
        if value['metric_contract']['commit'] != value['implementation_commit']:
            raise ValueError('Metric contract implementation mismatch')
        return
    if schema != 'final-test-gate-v2':
        raise ValueError('Unknown release schema')
    if canonical_bytes(value) != canonical_bytes(gate_policy()):
        raise ValueError('Invalid release field')


def parse_canonical(raw, schema):
    if type(raw) is not bytes or raw.startswith(b'\xef\xbb\xbf'):
        raise ValueError('Expected UTF-8 bytes without BOM')
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs,
                           parse_constant=_constant)
        _finite(value)
        validate_document(value, schema)
        if canonical_bytes(value) != raw:
            raise ValueError('Noncanonical release bytes')
    except (UnicodeError, TypeError, OverflowError, RecursionError) as exc:
        raise ValueError('Invalid release document') from exc
    return CanonicalDocument(value, raw, hashlib.sha256(raw).hexdigest())
