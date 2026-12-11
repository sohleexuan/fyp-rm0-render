"""Background-only batch collector for archived EPL strict forecast inputs."""
import argparse
import base64
from contextlib import closing
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import sqlite3
import ssl
import time
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4

import certifi
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .completed_score_archive import COMPLETION_FILTERS, GAP_FILTERS
from .completion_ledger import BULK, SCOPE
from .transport_proof import HOSTS, TransportVerifier, _directory, canonical, load_proof, read_capture, sha, verify_proof


QUERIES = {
    'season_fixtures': ('football-data.org', 'https://api.football-data.org/v4/competitions/PL/matches', {'season':'2026'}),
    'season_results_csv': ('football-data.co.uk', 'https://football-data.co.uk/mmz4281/2627/E0.csv', {}),
    'historical_completions': ('oddspapi', BULK, COMPLETION_FILTERS),
    'coverage_gap': ('oddspapi', BULK, GAP_FILTERS),
    'completion_review': ('oddspapi', BULK, SCOPE),
}


class RateLimited(Exception):
    def __init__(self, delay):
        self.delay = delay


def now():
    return datetime.now(timezone.utc).isoformat()


def exclusive(path, raw):
    with Path(path).open('xb') as file:
        file.write(raw)
        file.flush()
        os.fsync(file.fileno())


def authority_dir():
    return Path(os.environ['LOCALAPPDATA']) / 'FYP' / 'strict-source-collector' / 'v1'


def dpapi(raw, protect):
    """Windows CurrentUser binding for the local observer's private signing key."""
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('ptr', ctypes.c_void_p)]
    buf = ctypes.create_string_buffer(raw)
    source, dest = Blob(len(raw), ctypes.cast(buf, ctypes.c_void_p)), Blob()
    function = (ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData)
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)):
        raise OSError('OBSERVER_KEY_UNAVAILABLE')
    try:
        return ctypes.string_at(dest.ptr, dest.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.ptr))


def observer(authority, *, private_key_file=None):
    authority.mkdir(parents=True, exist_ok=True)
    public = authority / 'observer-public.pem'
    if private_key_file is not None:
        key = serialization.load_pem_private_key(private_key_file.read_bytes(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError('UNEXPECTED_COLLECTOR_KEY')
    else:
        private = authority / 'observer-private.dpapi'
        if private.exists():
            key = Ed25519PrivateKey.from_private_bytes(dpapi(private.read_bytes(), False))
        else:
            key = Ed25519PrivateKey.generate()
            exclusive(private, dpapi(key.private_bytes_raw(), True))
    pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    if not public.exists():
        exclusive(public, pem)
    if public.read_bytes() != pem:
        raise ValueError('OBSERVER_PIN_CONFLICT')
    return key


def signed(key, data):
    return dict(payload=data, signature=base64.b64encode(key.sign(canonical(data))).decode('ascii'))


def admission(observation, key):
    return dict(observation=observation, admission=signed(key, dict(kind='https-proof-acceptance-v1',
                observation_sha256=sha(canonical(observation)), accepted_at_utc=now())))


def import_proof(original, authority, destination):
    """Admit an existing signed observation into a separate store at the actual time of import."""
    authority = Path(authority)
    key = observer(authority)
    TransportVerifier(authority/'observer-public.pem').verify_signature(original['observation'], 'https-observation-v1')
    result = admission(original['observation'], key)
    exclusive(Path(destination), canonical(result))
    return result


def secret(name):
    value = os.environ.get(name)
    if not value and os.name == 'nt':
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as registry:
            value = winreg.QueryValueEx(registry, name)[0]
    if not value:
        raise ValueError('MISSING_LOCAL_API_KEY')
    return value


def requested_filters(cycle, role, fixture_id, verifier, *, as_of=None):
    source, _, defaults = QUERIES[role]
    if fixture_id is None or source != 'oddspapi':
        return defaults
    from .completed_score_archive import cutoff_query_scopes, fixture_query_scopes
    season, raw = read_capture(cycle, 'season_fixtures')
    season_source, endpoint, parameters = QUERIES['season_fixtures']
    if (season['source'], season['endpoint'], season['parameters'], season['http_status']) != (
            season_source, endpoint, parameters, 200):
        raise ValueError('COLLECTED_REQUEST_MISMATCH')
    status, reason = verify_proof(season, load_proof(cycle, 'season_fixtures'), verifier, now())
    if status != 'passed':
        raise ValueError(reason)
    payload = json.loads(raw)
    completion, gap = (fixture_query_scopes(payload, fixture_id) if as_of is None
                       else cutoff_query_scopes(payload, fixture_id, as_of))
    if role == 'coverage_gap':
        return gap
    if role == 'completion_review':
        return {key: value for key, value in completion.items() if key != 'statusId'}
    return completion


def observe(role, filters=None, *, on_provider_request=None):
    source, endpoint, defaults = QUERIES[role]
    if filters is None:
        filters = defaults
    url = urlsplit(endpoint)
    if url.hostname != HOSTS[source] or url.scheme != 'https':
        raise ValueError('UNEXPECTED_HOST')
    parameters = {k:str(v) for k,v in filters.items()}
    query = parameters.copy()
    headers = {'Accept':'text/csv' if source == 'football-data.co.uk' else 'application/json',
               'User-Agent':'FYP-local-evidence-acceptance/2', 'Accept-Encoding':'identity'}
    credential = None
    if source == 'football-data.org':
        credential = secret('FOOTBALL_DATA_API_KEY')
        headers['X-Auth-Token'] = credential
    elif source == 'oddspapi':
        credential = secret('ODDSPAPI_API_KEY')
        query['apiKey'] = credential
    started = now()
    connection = HTTPSConnection(url.hostname, timeout=45, context=ssl.create_default_context(cafile=certifi.where()))
    with closing(connection):
        connection.connect()
        sock = connection.sock
        # CPython 3.12 exposes the presented chain on the underlying SSL object.
        chain = sock._sslobj.get_unverified_chain()
        leaf = sock.getpeercert(binary_form=True)
        chain_der = [ssl.PEM_cert_to_DER_cert(cert.public_bytes()) for cert in chain]
        if not chain_der or chain_der[0] != leaf:
            raise ValueError('TLS_CHAIN_UNAVAILABLE')
        observation = dict(peer_hostname=url.hostname, sni=sock.server_hostname, tls_protocol=sock.version(),
                           peer_chain_der_b64=[base64.b64encode(v).decode('ascii') for v in chain_der])
        tls_session = sock
        if on_provider_request is not None:
            on_provider_request()
        connection.request('GET', url.path + ('?' + urlencode(query) if query else ''), headers=headers)
        if connection.sock is not tls_session:
            raise ValueError('TLS_SESSION_CHANGED')
        with connection.getresponse() as response:
            raw = response.read(5_000_001)
            received = now()
            if response.status == 429:
                retry = response.getheader('Retry-After') or '65'
                raise RateLimited(max(5, int(retry)) if retry.isdecimal() else 65)
            if role == 'coverage_gap' and response.status == 404:
                if json.loads(raw) != {'error': {'message': 'No fixtures found for the specified criteria.',
                        'code': 'FIXTURE_NOT_FOUND', 'details': 'Please check your filters and try again.'}}:
                    raise ValueError('UNRECOGNIZED_GAP_RESPONSE')
            elif response.status != 200:
                raise ValueError('HTTP_' + str(response.status))
            if len(raw) > 5_000_000 or (credential and credential.encode() in raw):
                raise ValueError('RESPONSE_REJECTED')
        capture = dict(source=source, role=role, capture_id=str(uuid4()), endpoint=endpoint,
                       parameters=parameters, http_status=response.status, raw_sha256=sha(raw),
                       request_started_at_utc=started, response_received_at_utc=received)
    return capture, raw, observation


def collect(cycle, role, authority, *, fixture_id=None, as_of=None, on_provider_request=None,
            private_key_file=None):
    directory = _directory(cycle, role)
    key = observer(authority) if private_key_file is None else observer(authority, private_key_file=private_key_file)
    verifier = TransportVerifier(authority/'observer-public.pem')
    filters = (requested_filters(cycle, role, fixture_id, verifier) if as_of is None
               else requested_filters(cycle, role, fixture_id, verifier, as_of=as_of))
    source, endpoint, _ = QUERIES[role]
    expected_request = (source, endpoint, {k: str(v) for k, v in filters.items()})
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(cycle/'captures.sqlite', timeout=90)) as db:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('CREATE TABLE IF NOT EXISTS captures (id TEXT PRIMARY KEY, role TEXT UNIQUE NOT NULL, '
                   'raw BLOB NOT NULL,capture BLOB,acquisition BLOB NOT NULL,peer BLOB NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS tls_evidence (id TEXT PRIMARY KEY, wire BLOB, admitted BLOB)')
        with db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT id FROM captures WHERE role=?', (role,)).fetchone()
            if current and not db.execute('SELECT id FROM tls_evidence WHERE id=?', current).fetchone():
                # Older stores only had a signed file. Import the signed observation or recollect.
                proof = load_proof(cycle, role)
                if proof is not None:
                    capture, _ = read_capture(cycle, role)
                    if verify_proof(capture, proof, verifier, now())[0] != 'passed':
                        raise ValueError('ARCHIVED_PROOF_INVALID')
                    db.execute('INSERT INTO tls_evidence VALUES (?, NULL, ?)', (current[0], canonical(proof)))
                else:
                    partial = 'incomplete-' + str(UUID(current[0]))
                    db.execute('UPDATE captures SET role=? WHERE id=?', (partial, current[0]))
                    if any(directory.iterdir()):
                        directory.rename(directory.with_name(partial))
                        directory.mkdir()
                    # Quarantine is durable even if the replacement request fails. Re-read
                    # the role after reacquiring the writer lock in case a peer filled it.
                    db.commit()
                    db.execute('BEGIN IMMEDIATE')
                    current = db.execute('SELECT id FROM captures WHERE role=?', (role,)).fetchone()
            if not current:
                capture, raw, peer = (observe(role, filters) if on_provider_request is None else
                                      observe(role, filters, on_provider_request=on_provider_request))
                verifier.verify_peer(dict(peer, capture=capture), HOSTS[capture['source']])
                db.execute('INSERT INTO captures VALUES (?,?,?,NULL,?,?)',
                           (capture['capture_id'], role, raw, canonical(capture), canonical(peer)))
                wire = signed(key, dict(peer, capture=capture, kind='https-wire-observation-v1'))
                db.execute('INSERT INTO tls_evidence VALUES (?,?,NULL)', (capture['capture_id'], canonical(wire)))
        with db:
            db.execute('BEGIN IMMEDIATE')
            cid, raw, capture_doc, wire, admitted = db.execute(
                'SELECT c.id,c.raw,c.capture,t.wire,t.admitted FROM captures c JOIN tls_evidence t '
                'ON t.id=c.id WHERE c.role=?', (role,)).fetchone()
            if admitted is None:
                # Resume only from a signature made on the actual socket, with unchanged bytes.
                packet = verifier.verify_signature(json.loads(wire), 'https-wire-observation-v1')
                capture = dict(packet['capture'])
                if (capture['capture_id'] != cid or capture['role'] != role
                        or capture['raw_sha256'] != sha(raw)):
                    raise ValueError('ARCHIVED_ACQUISITION_MISMATCH')
                capture['ingested_at_utc'] = now()
                proof = admission(signed(key, dict(packet, capture=capture, kind='https-observation-v1')), key)
                db.execute('UPDATE captures SET capture=? WHERE id=? AND capture IS NULL',
                           (canonical(capture), capture['capture_id']))
                db.execute('UPDATE tls_evidence SET admitted=? WHERE id=?', (canonical(proof), cid))
            else:
                capture, proof = json.loads(capture_doc), json.loads(admitted)
            if (capture['source'], capture['endpoint'], capture['parameters']) != expected_request:
                raise ValueError('COLLECTED_REQUEST_MISMATCH')
    status, reason = verify_proof(capture, proof, verifier, now())
    if status != 'passed':
        raise ValueError(reason)
    if capture['raw_sha256'] != sha(raw) or capture['role'] != role:
        raise ValueError('ARCHIVE_BYTES_MISMATCH')
    for name, value in (('response.raw', raw), ('capture.json', canonical(capture)), ('proof.json', canonical(proof))):
        path = directory/name
        if not path.exists():
            temporary = directory/(name + '.' + str(uuid4()) + '.tmp')
            exclusive(temporary, value)
            os.replace(temporary, path)
        if path.read_bytes() != value:
            raise ValueError('ARCHIVE_BYTES_MISMATCH')
    read_capture(cycle, role)
    print(role, capture['capture_id'], capture['http_status'], capture['raw_sha256'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cycle', type=Path)
    parser.add_argument('--role', choices=tuple(QUERIES))
    parser.add_argument('--fixture-id', type=int,
                        help='Derive OddsPapi windows from this fixture in the signed season capture.')
    args = parser.parse_args()
    for role in ((args.role,) if args.role else QUERIES):
        for attempt in range(3):
            try:
                collect(args.cycle, role, authority_dir(), fixture_id=args.fixture_id)
                break
            except RateLimited as error:
                print(role, 'HTTP 429, retry delay in seconds', error.delay, flush=True)
                if attempt == 2 or error.delay > 300:
                    raise SystemExit(role + ': HTTP_429') from None
                time.sleep(error.delay)
            except Exception as error:
                # HTTP exception messages can include request targets. Expose only safe codes.
                diagnostic = str(error) if type(error) is ValueError and str(error).replace('_','').isalnum() else type(error).__name__
                raise SystemExit(role + ': ' + diagnostic) from None
