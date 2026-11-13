"""Historical byte scopes and release evidence; never grants evaluation access."""
import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit
from types import MappingProxyType

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from .frozen_evidence import HistoricalPublicationId, historical_bytes, repo_path
from .git_metadata import historical_checkout_crlf
from .release_contract import canonical_bytes, parse_canonical


HISTORICAL_BLOB_SHA256 = MappingProxyType(dict(zip(
    (member.value for member in HistoricalPublicationId), (
        '63cf92b161cd254f746a3a4b5392651e571ebe9667c61042067ae2457907c6ee',
        '4091e57c29e3da0ed7862992a107217258ab06b25e4d2ebc962901315201194a',
        '5622d1de4dbf9b5d7b98d002ca976e86db502e37a9f362199b986d77a7ec5f19',
        '48dc8e85dc7e3b99d3540c2ed9510e897e4d70ebbc76f3ca6fbe6055dc240367',
        '7acdc0ca7231230c46b33409e67abadb9c8f19f06db789fb83d1e3e4e176a284',
        'b4a572034f0614e237c1e2d431875e4747d0adc3cdb6c9aca3ccd0004e31e3fb',
        '0ce725e0c5661c4f5cbde0c190b77d9df57f8dd45844faec1e301b014d700538',
        'a5f587b752c999a9909cb3a540b575fc171c19fe4e4c842784e868bbb5e02347',
        'f84c73a05ea072c9cc961c6830fad947f4583b0b1e38e2543aa4e68ed5e00a66',
        '178e98875598678ddcae1e446efef24eee4da201a149523fa15236203de737c9',
        '289199b457dc1e86a24ff85ec86ce417fef5b4047db43bc4355ec18f8ea03ae4',
        'e8d1be9a72fb3b708e7683d16a0ec366455bf03cfe3e48fe4d42d55c6de9f40e',
        'cd3b7c7eb44328c22c6142be1454b53a28f654a691e1ca0c427daee80a138b8a',
        '77e4c33d268e540b520255381fc694cfbc7fd1a4bbc3c1a24e4af6b3d5d1dea6',
        '984ca5a27bd9ca95a0d7f5348d1d9df384f70262f6a1366bbd2bee86b25fe900',
        'ab5965ecca7c2db7f4e807a76e7b412f7c0dc9ea0d40b91a882f08701f082973',
        '6db030f610a8d20d5e3b7735c641be6f7287fcd24a9d7fd78ebaa1442fb5e275',
        '5e8375e5d5f21cd07ca6dc63a720dd7f2dec629bf57f82aa10ec9295a9bdd7fd',
        '76673e9be4a2c55a246d9306efbe4867e407d22ff7f87f584dba3761a361763b',
    ), strict=True)))


CRLF_HISTORICAL_PATHS = frozenset({
    'reports/increment2-v1/published/core_candidates-v1.json',
    'reports/increment2-v1/published/core_hyperparameters-v1.json',
    'reports/increment2-v1/published/development_baselines-v1.json',
    'reports/increment2-v1/published/experimental_validation_shortlist-v1.json',
    'reports/increment2-v1/published/feature_ablation-v1.json',
    'reports/increment1-v1/quality_summary.json',
})


def verify_historical_bytes(path, blob, working, expected_blob_sha256, *, checkout_crlf=False):
    """Pure comparison; the caller must verify the checkout policy independently."""
    if type(blob) is not bytes or type(working) is not bytes:
        raise ValueError('Historical evidence requires exact bytes')
    if blob.startswith(b'\xef\xbb\xbf') or working.startswith(b'\xef\xbb\xbf'):
        raise ValueError('Historical BOM rejected')
    blob_hash = hashlib.sha256(blob).hexdigest()
    if blob_hash != expected_blob_sha256:
        raise ValueError('Pinned historical blob hash mismatch')
    if working != blob:
        if (path not in CRLF_HISTORICAL_PATHS or checkout_crlf is not True
                or b'\r' in blob or b'\n' not in blob
                or working != blob.replace(b'\n', b'\r\n')):
            raise ValueError('Historical working representation mismatch')
    return {'blob_sha256': blob_hash,
            'working_sha256': hashlib.sha256(working).hexdigest(),
            'blob_scope': 'sha256_exact_pinned_git_blob_bytes',
            'working_scope': 'sha256_exact_working_bytes'}


def verify_historical_publications():
    """Read immutable content only through the closed pinned-blob gateway."""
    results = {}
    for member in HistoricalPublicationId:
        path = member.value
        blob = historical_bytes(member)
        working = repo_path(path, HISTORICAL_BLOB_SHA256, ROOT).read_bytes()
        # Reject content changes before consulting mutable checkout metadata.
        verify_historical_bytes(path, blob, working, HISTORICAL_BLOB_SHA256[path],
                                checkout_crlf=True)
        checkout = False
        if working != blob and path in CRLF_HISTORICAL_PATHS:
            checkout = historical_checkout_crlf()
        results[path] = verify_historical_bytes(
            path, blob, working, HISTORICAL_BLOB_SHA256[path], checkout_crlf=checkout)
    return results


_RELEASE_PATHS = MappingProxyType({
    'A': 'reports/increment2-v1/published/security_review_attestation-v2.json',
    'R': 'reports/increment2-v1/published/final_test_readiness-v3.json',
    'U': 'reports/increment2-v1/published/final_test_authorization-v1.json'})


def _object_id(value):
    if type(value) is not str or re.fullmatch('[0-9a-f]{40}', value) is None:
        raise ValueError('Expected full Git object ID, not a content SHA-256')


def _git_oid(kind, raw):
    # Git object identity is intentionally separate from content SHA-256.
    return hashlib.sha1(kind.encode('ascii') + b' ' + str(len(raw)).encode('ascii') + b'\0' + raw).hexdigest()


def _tree_oid(entries):
    if type(entries) is not dict or not entries:
        raise ValueError('Missing complete tree inventory')
    root = {}
    case_names = set()
    for path, entry in entries.items():
        if (type(path) is not str or re.fullmatch(r'[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*', path) is None
                or any(p in ('.', '..', '.git') for p in path.split('/')) or path.lower() in case_names):
            raise ValueError('Ambiguous tree path')
        case_names.add(path.lower())
        if type(entry) is not tuple or len(entry) != 2 or entry[0] not in ('100644', '100755'):
            raise ValueError('Nonregular or malformed tree entry')
        _object_id(entry[1])
        node = root
        parts = path.split('/')
        for part in parts[:-1]:
            node = node.setdefault(part, {})
            if type(node) is not dict: raise ValueError('Conflicting tree paths')
        if parts[-1] in node: raise ValueError('Conflicting tree paths')
        node[parts[-1]] = entry
    def digest(node):
        encoded = []
        for name, entry in node.items():
            if type(entry) is dict:
                mode, oid, order = '40000', digest(entry), name + '/'
            else:
                mode, oid = entry
                order = name
            encoded.append((order.encode('ascii'), mode.encode('ascii') + b' ' + name.encode('ascii') + b'\0' + bytes.fromhex(oid)))
        return _git_oid('tree', b''.join(raw for _, raw in sorted(encoded)))
    return digest(root)


def _review_trailers(body, expected_key, expected_value):
    # Process evidence is recorded externally to the artifact. This is not proof of a person's identity.
    trailer_block = body.rstrip('\n').split('\n\n')[-1].splitlines()
    fields = {}
    for line in trailer_block:
        key, separator, value = line.partition(': ')
        if not separator or key in fields: raise ValueError('Malformed or duplicate review trailer')
        fields[key] = value
    expected = {'Independent-Review-Role', 'Independent-Review-Evidence', 'Independent-Review-Verdict', expected_key}
    if set(fields) != expected or fields['Independent-Review-Verdict'] != 'passed' or fields[expected_key] != expected_value:
        raise ValueError('Review does not bind exact content')
    if fields['Independent-Review-Role'] not in ('independent_implementation_reviewer', 'independent_evidence_reviewer'):
        raise ValueError('Unexpected reviewer role')
    uri = fields['Independent-Review-Evidence']
    parsed = urlsplit(uri)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None or parsed.password is not None
            or '\\' in uri or any(c.isspace() or ord(c) < 32 for c in uri)):
        raise ValueError('Missing auditable review evidence')


def validate_release_chain(chain, publications, implementation):
    """Compatibility entry point for strict U-stage C/A/R/U validation."""
    return validate_authorization_chain(chain, publications, implementation)


def validate_authorization_chain(chain, publications, implementation):
    """Require exact C/A/R/U objects; never downgrade to a pre-authorization stage."""
    return _validate_chain(chain, publications, implementation, ('C', 'A', 'R', 'U'))


def validate_readiness_chain(chain, publications, implementation):
    """Require exact pre-authorization C/A/R objects; any supplied U is rejected."""
    return _validate_chain(chain, publications, implementation, ('C', 'A', 'R'))


def _validate_chain(chain, publications, implementation, roles):
    if (type(chain) is not dict or tuple(chain) != roles
            or type(publications) is not dict or tuple(publications) != roles[1:]
            or type(implementation) is not dict or set(implementation) != {'commit', 'tree'}):
        raise ValueError('Expected exact ' + '/'.join(roles) + ' evidence')
    for oid in implementation.values(): _object_id(oid)
    if type(chain['C']) is not dict or any(chain['C'].get(k) != v for k, v in implementation.items()):
        raise ValueError('Reviewed implementation binding mismatch')
    previous = None
    parent = '9ca89b0fc9e7867fc70cba7eb98ea156296a4779'
    for role in roles:
        record = chain[role]
        if type(record) is not dict or set(record) != {'commit', 'tree', 'commit_bytes', 'entries'}:
            raise ValueError('Malformed release commit record')
        _object_id(record['commit']); _object_id(record['tree'])
        raw = record['commit_bytes']
        if type(raw) is not bytes or _git_oid('commit', raw) != record['commit']:
            raise ValueError('Commit object mismatch')
        try: header, body = raw.decode('utf-8').split('\n\n', 1)
        except (UnicodeError, ValueError): raise ValueError('Invalid commit object') from None
        parents = [line[7:] for line in header.splitlines() if line.startswith('parent ')]
        trees = [line[5:] for line in header.splitlines() if line.startswith('tree ')]
        if parents != [parent] or trees != [record['tree']] or _tree_oid(record['entries']) != record['tree']:
            raise ValueError('Wrong tree, parent, merge or intermediate commit')
        if role == 'C':
            if any(p in record['entries'] for p in _RELEASE_PATHS.values()):
                raise ValueError('Future publication already present in implementation')
            _review_trailers(body, 'Reviewed-Tree', record['tree'])
        else:
            path = _RELEASE_PATHS[role]
            changed = {p for p in set(previous) | set(record['entries']) if previous.get(p) != record['entries'].get(p)}
            blob = publications[role]
            if (changed != {path} or path in previous or type(blob) is not bytes
                    or record['entries'].get(path) != ('100644', _git_oid('blob', blob))):
                raise ValueError('Release commit must add exactly its prescribed artifact blob')
            _review_trailers(body, 'Reviewed-Artifact-SHA256', hashlib.sha256(blob).hexdigest())
        previous = record['entries']
        parent = record['commit']
    names = {'C': 'implementation_commit', 'A': 'attestation_commit',
             'R': 'readiness_commit', 'U': 'authorization_commit'}
    return {names[role]: chain[role]['commit'] for role in roles}


def validate_attestation_v2(raw, implementation, amendment, reviewed_closure):
    """Bind the artifact to independently obtained committed subject metadata."""
    document = parse_canonical(raw, 'security-review-attestation-v2')
    subject = document.value['subject']
    expected_implementation = {'commit': subject['implementation_commit'], 'tree': subject['implementation_tree']}
    if (canonical_bytes(implementation) != canonical_bytes(expected_implementation)
            or canonical_bytes(amendment) != canonical_bytes(subject['amendment'])
            or canonical_bytes(reviewed_closure) != canonical_bytes(subject['reviewed_closure'])):
        raise ValueError('Attestation does not bind the exact reviewed implementation and closure')
    return document.value


def validate_release_evidence(chain, publications, implementation, amendment, reviewed_closure):
    """Compatibility entry point for strict U-stage cross-document validation."""
    return validate_authorization_evidence(chain, publications, implementation, amendment, reviewed_closure)


def validate_readiness_evidence(chain, publications, implementation, amendment, reviewed_closure):
    """Validate all C/A/R bindings before U exists; neither require nor parse U.

    Exact role inventories are checked before parsing. A U commit/blob cannot be
    supplied as extra evidence or substituted for R. This grants no access.
    """
    result = validate_readiness_chain(chain, publications, implementation)
    _validate_readiness_bindings(chain, publications, implementation, amendment, reviewed_closure)
    return result


def _reference(chain, publications, role):
    return {'path': _RELEASE_PATHS[role], 'sha256': hashlib.sha256(publications[role]).hexdigest(),
            'commit': chain[role]['commit'], 'tree': chain[role]['tree']}


def _validate_readiness_bindings(chain, publications, implementation, amendment, reviewed_closure):
    validate_attestation_v2(publications['A'], implementation, amendment, reviewed_closure)
    readiness = parse_canonical(publications['R'], 'final-test-readiness-v3').value
    if (readiness['subject']['security_attestation'] != _reference(chain, publications, 'A')
            or readiness['subject']['reviewed_implementation'] != implementation
            or readiness['subject']['security_amendment'] != amendment):
        raise ValueError('Release artifact subject binding mismatch')
    header = chain['A']['commit_bytes'].split(b'\n\n', 1)[0]
    committers = [line for line in header.split(b'\n') if line.startswith(b'committer ')]
    try:
        if len(committers) != 1: raise ValueError('Expected one committer')
        timestamp = int(committers[0].rsplit(b' ', 2)[1])
        frozen_at = datetime.fromtimestamp(timestamp, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except (ValueError, OverflowError, OSError, IndexError):
        raise ValueError('Malformed attestation commit time') from None
    manifest = readiness['evaluation_manifest']
    if manifest['frozen_at_utc'] != frozen_at:
        raise ValueError('Release freeze must use accepted attestation commit time')
    return readiness


def validate_authorization_evidence(chain, publications, implementation, amendment, reviewed_closure):
    """Require C/A/R/U and every authorization schema, status, scope and binding.

    Shared C/A/R checks do not relax the complete U-stage inventory. Passing
    this pure validator does not consume authorization or permit payload access.
    """
    result = validate_authorization_chain(chain, publications, implementation)
    readiness = _validate_readiness_bindings(chain, publications, implementation, amendment, reviewed_closure)
    authorization = parse_canonical(publications['U'], 'final-test-authorization-v1').value
    if (authorization['readiness'] != _reference(chain, publications, 'R')
            or authorization['reviewed_implementation'] != implementation):
        raise ValueError('Release artifact subject binding mismatch')
    manifest = readiness['evaluation_manifest']
    scope = authorization['scope']
    envelope = {key.removesuffix('.csv'): digest for key, digest in manifest['dataset_hashes'].items()}
    if (scope['dataset_version'] != manifest['dataset_version'] or scope['dataset_hashes'] != envelope
            or scope['selected_components'] != manifest['selected_components']
            or scope['artifact_hashes'] != manifest['artifact_hashes']
            or scope['match_metadata_roster'] != readiness['data_boundary']['match_metadata_roster']):
        raise ValueError('Authorization scope differs from frozen readiness')
    return result
