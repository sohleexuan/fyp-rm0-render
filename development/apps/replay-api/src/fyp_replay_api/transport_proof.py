"""Read a local HTTPS collector's signed observations and verify the peer against independent roots."""
import base64
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit


HOSTS = {'football-data.org': 'api.football-data.org', 'football-data.co.uk': 'football-data.co.uk',
         'oddspapi': 'api.oddspapi.io'}
ROLES = {'season_fixtures', 'season_results_csv', 'historical_completions', 'coverage_gap', 'completion_review'}
VERIFIED = 'SOURCE_CAPTURE_AUTHENTICATED'
UNTRUSTED = 'SOURCE_CAPTURE_PROOF_UNTRUSTED'


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime) or value.utcoffset() != timezone.utc.utcoffset(value):
        raise ValueError('UTC_REQUIRED')
    return value


def _directory(cycle, role):
    if role not in ROLES:
        raise ValueError('UNKNOWN_CAPTURE_ROLE')
    return Path(cycle) / 'captures' / role


def read_capture(cycle, role):
    directory = _directory(cycle, role)
    doc = json.loads((directory/'capture.json').read_bytes())
    raw = (directory/'response.raw').read_bytes()
    with closing(sqlite3.connect((Path(cycle)/'captures.sqlite').resolve().as_uri()+'?mode=ro', uri=True)) as db:
        row = db.execute('SELECT role, raw, capture FROM captures WHERE id=?', (doc['capture_id'],)).fetchone()
    if (row != (role, raw, canonical(doc)) or doc['role'] != role or sha(raw) != doc['raw_sha256']
            or not instant(doc['request_started_at_utc']) <= instant(doc['response_received_at_utc'])
            <= instant(doc['ingested_at_utc'])):
        raise ValueError('CAPTURE_ARCHIVE_MISMATCH')
    return doc, raw


def load_proof(cycle, role):
    try:
        return json.loads((_directory(cycle, role)/'proof.json').read_bytes())
    except FileNotFoundError:
        return None


class TransportVerifier:
    """Public key and CA roots are supplied by the server, never taken from a receipt."""
    def __init__(self, public_key_path, ca_bundle_path=None):
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.x509.verification import Store
        self.key = serialization.load_pem_public_key(Path(public_key_path).read_bytes())
        if not isinstance(self.key, Ed25519PublicKey):
            raise ValueError('UNEXPECTED_COLLECTOR_KEY')
        if ca_bundle_path is None:
            import certifi
            ca_bundle_path = certifi.where()
        roots = Path(ca_bundle_path).read_bytes()
        self.roots = Store(x509.load_pem_x509_certificates(roots))

    def with_public_key(self, pem):
        from copy import copy
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        key = serialization.load_pem_public_key(pem)
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError('UNEXPECTED_COLLECTOR_KEY')
        verifier = copy(self)
        verifier.key = key
        return verifier

    def verify_signature(self, envelope, kind):
        data = envelope['payload']
        self.key.verify(base64.b64decode(envelope['signature'], validate=True), canonical(data))
        if data['kind'] != kind:
            raise ValueError('OBSERVER_ENVELOPE_KIND_INVALID')
        return data

    def verify_peer(self, observation, host):
        from cryptography import x509
        from cryptography.x509.verification import PolicyBuilder
        chain = [x509.load_der_x509_certificate(base64.b64decode(v, validate=True))
                 for v in observation['peer_chain_der_b64']]
        if not chain or observation['tls_protocol'] not in ('TLSv1.2', 'TLSv1.3'):
            raise ValueError('INVALID_TLS_OBSERVATION')
        verifier = PolicyBuilder().store(self.roots).time(instant(observation['capture']['response_received_at_utc']))
        verifier.build_server_verifier(x509.DNSName(host)).verify(chain[0], chain[1:])


def verify_proof(expected, signed_receipt, verifier, cutoff):
    if signed_receipt is None:
        return 'unknown', 'SOURCE_CAPTURE_PROOF_MISSING'
    if verifier is None:
        return 'unknown', UNTRUSTED
    try:
        expected = expected.as_dict() if hasattr(expected, 'as_dict') else expected
        observation = verifier.verify_signature(signed_receipt['observation'], 'https-observation-v1')
        accepted = verifier.verify_signature(signed_receipt['admission'], 'https-proof-acceptance-v1')
        if accepted['observation_sha256'] != sha(canonical(signed_receipt['observation'])):
            return 'blocked', 'SOURCE_CAPTURE_BINDING_MISMATCH'
        seen = observation['capture']
        if not (instant(seen['request_started_at_utc']) <= instant(seen['response_received_at_utc'])
                <= instant(seen['ingested_at_utc']) <= instant(accepted['accepted_at_utc'])):
            return 'unknown', UNTRUSTED
        if instant(accepted['accepted_at_utc']) > instant(cutoff):
            return 'unknown', 'SOURCE_CAPTURE_PROOF_LATE'
        host = HOSTS[expected['source']]
        url = urlsplit(expected['endpoint'])
        if (url.scheme != 'https' or url.hostname != host or url.port not in (None, 443) or
                observation['peer_hostname'] != host or observation['sni'] != host):
            return 'blocked', 'SOURCE_CAPTURE_HOST_MISMATCH'
        if seen != expected:
            return 'blocked', 'SOURCE_CAPTURE_BINDING_MISMATCH'
        verifier.verify_peer(observation, host)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        return 'unknown', UNTRUSTED
    except Exception as error:
        from cryptography.exceptions import InvalidSignature
        from cryptography.x509.verification import VerificationError
        if isinstance(error, (InvalidSignature, VerificationError)):
            return 'unknown', UNTRUSTED
        raise
    return 'passed', VERIFIED
