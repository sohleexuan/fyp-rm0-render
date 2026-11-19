"""Read-only, cutoff-specific authentication of the captures supporting a strict snapshot."""
from dataclasses import dataclass

from epl_prediction.serialization import content_sha256

from .archive_authentication import CaptureInventory, ExpectedCapture
from .source_archive import _require, _utc


REQUIRED = {
    'football-data.org': ('season_fixtures',),
    'football-data.co.uk': ('season_results_csv',),
    'oddspapi': ('historical_completions', 'coverage_gap'),
}
OVERALL = {
    'passed': 'SOURCE_AUTHENTICATION_PASSED',
    'unknown': 'SOURCE_AUTHENTICATION_UNVERIFIED',
    'blocked': 'SOURCE_AUTHENTICATION_BLOCKED',
}


@dataclass(frozen=True)
class AuthenticationResult:
    status: str
    reason_code: str
    items: dict


def _aggregate(checks):
    states = {check['status'] for check in checks}
    if 'blocked' in states:
        return 'blocked'
    if states == {'passed'}:
        return 'passed'
    return 'unknown'


def _check_capture(capture, proof_loader, verifier, cutoff):
    try:
        proof = proof_loader(capture.role) if proof_loader is not None else None
        if proof is None:
            return 'unknown', 'SOURCE_CAPTURE_PROOF_MISSING'
        if verifier is not None:
            from .transport_proof import verify_proof
            return verify_proof(capture.as_dict(), proof, verifier, cutoff)
    except FileNotFoundError:
        return 'unknown', 'SOURCE_CAPTURE_PROOF_MISSING'
    except (ImportError, ValueError, OSError, KeyError, TypeError):
        pass
    return 'unknown', 'SOURCE_CAPTURE_PROOF_UNTRUSTED'


def check_source_authentication(snapshot, inventory, proof_loader=None, verifier=None):
    _require(type(inventory) is CaptureInventory and inventory.snapshot_sha256 == content_sha256(snapshot),
             'AUTH_SNAPSHOT_BINDING_MISMATCH')
    cutoff = snapshot.information_cutoff_utc
    pairs = {(c.source, c.role): c for c in inventory.captures if type(c) is ExpectedCapture}
    keys = {(source, role) for source, roles in REQUIRED.items() for role in roles}
    _require(set(pairs) == keys and len(inventory.captures) == len(keys), 'AUTH_CAPTURE_INVENTORY_INVALID')
    items = {}
    for source, roles in REQUIRED.items():
        evidence = []
        for role in roles:
            capture = pairs[source, role]
            if not (_utc(capture.request_started_at_utc) <= _utc(capture.response_received_at_utc)
                    <= _utc(capture.ingested_at_utc) <= cutoff):
                status, reason = 'blocked', 'SOURCE_CAPTURE_BINDING_MISMATCH'
            else:
                status, reason = _check_capture(capture, proof_loader, verifier, cutoff)
            evidence.append(dict(role=role, capture_id=capture.capture_id, status=status, reason_code=reason))
        status = _aggregate(evidence)
        items[source] = dict(status=status, reason_code=OVERALL[status], evidence=evidence)
    status = _aggregate(items.values())
    return AuthenticationResult(status, OVERALL[status], items)
