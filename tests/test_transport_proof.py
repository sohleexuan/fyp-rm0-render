"""Verify receipt attribution and time boundaries without a network connection."""
import base64
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from fyp_replay_api.transport_proof import TransportVerifier, canonical, sha, verify_proof
from fyp_replay_api.completed_score_archive import COMPLETION_FILTERS


@pytest.fixture
def sample(tmp_path):
    pytest.importorskip('cryptography.x509.verification')
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    from fyp_replay_api.collect_authenticated_sources import signed
    now = datetime.now(timezone.utc)
    def key_usage(ca):
        return x509.KeyUsage(True, False, False, False, False, ca, ca, False, False)
    def cert(name, key, issuer, signer, ca):
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer or subject)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now-timedelta(hours=1)).not_valid_after(now+timedelta(hours=1))
                   .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
                   .add_extension(key_usage(ca), critical=True)
                   .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                   .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), critical=False))
        if not ca:
            builder = (builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
                       .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False))
        return builder.sign(signer, hashes.SHA256())
    ca_key = ec.generate_private_key(ec.SECP256R1())
    root = cert('Synthetic sample root', ca_key, None, ca_key, True)
    peer = cert('api.oddspapi.io', ec.generate_private_key(ec.SECP256R1()), root.subject, ca_key, False)
    ca_file, public = tmp_path/'ca.pem', tmp_path/'key.pem'
    ca_file.write_bytes(root.public_bytes(serialization.Encoding.PEM))
    key = ed25519.Ed25519PrivateKey.generate()
    public.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                     serialization.PublicFormat.SubjectPublicKeyInfo))
    verifier = TransportVerifier(public, ca_file)
    expected = dict(capture_id='synthetic-a', endpoint='https://api.oddspapi.io/v4/fixtures',
                    parameters={k: str(v) for k, v in COMPLETION_FILTERS.items()},
                    raw_sha256=sha(b'[]'), role='historical_completions', source='oddspapi', http_status=200,
                    request_started_at_utc=now.isoformat(), response_received_at_utc=now.isoformat(),
                    ingested_at_utc=now.isoformat())
    def proof(capture, host='api.oddspapi.io', at=now, *, presented=peer):
        observation = signed(key, dict(kind='https-observation-v1', capture=capture, peer_hostname=host,
                    sni=host, tls_protocol='TLSv1.3', peer_chain_der_b64=[
                        base64.b64encode(presented.public_bytes(serialization.Encoding.DER)).decode()]))
        return dict(observation=observation, admission=signed(key, dict(kind='https-proof-acceptance-v1',
                    observation_sha256=sha(canonical(observation)), accepted_at_utc=at.isoformat())))
    return expected, verifier, proof, now, root, key


def test_verified_missing_late_and_same_body_different_request(sample):
    capture, verifier, prove, cutoff, _, _ = sample
    assert verify_proof(capture, prove(capture), verifier, cutoff) == ('passed', 'SOURCE_CAPTURE_AUTHENTICATED')
    assert verify_proof(capture, None, verifier, cutoff) == ('unknown', 'SOURCE_CAPTURE_PROOF_MISSING')
    assert verify_proof(capture, prove(capture, at=cutoff+timedelta(microseconds=1)), verifier, cutoff) == (
        'unknown', 'SOURCE_CAPTURE_PROOF_LATE')
    for fields in ({'capture_id': 'synthetic-b'}, {'parameters': {'statusId': '2'}},
                   {'role': 'completion_review'}, {'raw_sha256':sha(b'[1]')}, {'http_status': 404}):
        other = prove(dict(capture, **fields))
        assert verify_proof(capture, other, verifier, cutoff) == ('blocked', 'SOURCE_CAPTURE_BINDING_MISMATCH')


def test_rejects_wrong_host_invalid_chain_and_modified_unsigned_fields(sample):
    capture, verifier, prove, cutoff, root, _ = sample
    assert verify_proof(capture, prove(capture, host='other.invalid'), verifier, cutoff) == (
        'blocked', 'SOURCE_CAPTURE_HOST_MISMATCH')
    invalid = prove(capture, presented=root)
    assert verify_proof(capture, invalid, verifier, cutoff) == ('unknown', 'SOURCE_CAPTURE_PROOF_UNTRUSTED')
    damaged = deepcopy(prove(capture))
    damaged['observation']['payload']['sni'] = 'other.invalid'
    assert verify_proof(capture, damaged, verifier, cutoff) == ('unknown', 'SOURCE_CAPTURE_PROOF_UNTRUSTED')


def test_recover_from_signed_wire_and_restore_proof_projection_without_network(sample, tmp_path, monkeypatch):
    from fyp_replay_api import collect_authenticated_sources as background
    from fyp_replay_api.transport_proof import load_proof, read_capture
    capture, verifier, prove, _, _, key = sample
    role = 'historical_completions'
    peer = prove(capture)['observation']['payload'].copy()
    peer.pop('capture')
    peer.pop('kind')
    before_commit = dict(capture)
    before_commit.pop('ingested_at_utc')
    cycle = tmp_path/'cycle'
    monkeypatch.setattr(background, 'observer', lambda authority: key)
    monkeypatch.setattr(background, 'TransportVerifier', lambda public: verifier)
    monkeypatch.setattr(background, 'observe', lambda r, filters: (before_commit, b'[]', peer))
    with monkeypatch.context() as crash:
        def stop(*args):
            raise RuntimeError('simulated process interruption')
        crash.setattr(background, 'admission', stop)
        with pytest.raises(RuntimeError, match='interruption'):
            background.collect(cycle, role, tmp_path)
    def no_requests(*args):
        pytest.fail('Existing signed acquisition must be replayed')
    monkeypatch.setattr(background, 'observe', no_requests)
    background.collect(cycle, role, tmp_path)
    expected = load_proof(cycle, role)
    files = cycle / 'captures' / role
    (files/'proof.json').unlink()
    (files/'response.raw').unlink()
    background.collect(cycle, role, tmp_path)
    assert load_proof(cycle, role) == expected
    assert read_capture(cycle, role)[1] == b'[]'


def test_unsigned_legacy_row_is_quarantined_through_rate_limited_recollection(sample, tmp_path, monkeypatch):
    import sqlite3
    from uuid import uuid4
    from fyp_replay_api import collect_authenticated_sources as background
    from fyp_replay_api.transport_proof import load_proof, read_capture

    capture, verifier, prove, _, _, key = sample
    role = capture['role']
    old_id, new_id = str(uuid4()), str(uuid4())
    peer = prove(capture)['observation']['payload'].copy()
    peer.pop('kind')
    peer.pop('capture')
    fresh = dict(capture, capture_id=new_id)
    fresh.pop('ingested_at_utc')
    cycle = tmp_path/'cycle'
    directory = cycle/'captures'/role
    directory.mkdir(parents=True)
    (directory/'response.raw').write_bytes(b'[]')
    with sqlite3.connect(cycle/'captures.sqlite') as db:
        db.execute('CREATE TABLE captures (id TEXT PRIMARY KEY, role TEXT UNIQUE, raw BLOB, capture BLOB, '
                   'acquisition BLOB, peer BLOB)')
        db.execute('INSERT INTO captures VALUES(?,?,?,?,?,?)',
                   (old_id, role, b'[]', canonical(dict(capture, capture_id=old_id)), b'{}', canonical(peer)))
    monkeypatch.setattr(background, 'observer', lambda authority: key)
    monkeypatch.setattr(background, 'TransportVerifier', lambda pin: verifier)
    def limited(role, filters):
        raise background.RateLimited(65)
    monkeypatch.setattr(background, 'observe', limited)
    with pytest.raises(background.RateLimited):
        background.collect(cycle, role, tmp_path)
    assert load_proof(cycle, role) is None
    with sqlite3.connect(cycle/'captures.sqlite') as db:
        assert db.execute('SELECT id, role FROM captures').fetchall() == [(old_id, 'incomplete-' + old_id)]
        assert db.execute('SELECT COUNT(*) FROM tls_evidence').fetchone() == (0,)
    monkeypatch.setattr(background, 'observe', lambda selected, filters: (fresh, b'[]', peer))
    background.collect(cycle, role, tmp_path)
    assert read_capture(cycle, role)[0]['capture_id'] == new_id
    assert load_proof(cycle, role)['observation']['payload']['capture']['capture_id'] == new_id
    assert (directory.with_name('incomplete-' + old_id)/'response.raw').read_bytes() == b'[]'


@pytest.mark.parametrize('status, raw, outcome', [
    (200, b'[]', 'captured'), (200, b'[{"fixtureId":"present"}]', 'captured'),
    (404, b'{"error":{"code":"UNRELATED"}}', 'invalid'), (429, b'{}', 'limited'),
])
def test_gap_query_transport_keeps_http_evidence(sample, monkeypatch, status, raw, outcome):
    from unittest.mock import MagicMock
    import ssl
    from fyp_replay_api import collect_authenticated_sources as background

    capture, _, prove, *_ = sample
    chain = prove(capture)['observation']['payload']['peer_chain_der_b64']
    der = base64.b64decode(chain[0])
    connection, certificate = MagicMock(), MagicMock()
    certificate.public_bytes.return_value = ssl.DER_cert_to_PEM_cert(der)
    connection.sock._sslobj.get_unverified_chain.return_value = [certificate]
    connection.sock.getpeercert.return_value = der
    connection.sock.server_hostname = 'api.oddspapi.io'
    connection.sock.version.return_value = 'TLSv1.3'
    response = connection.getresponse.return_value.__enter__.return_value
    response.status = status
    response.read.return_value = raw
    response.getheader.return_value = '27'
    monkeypatch.setattr(background, 'HTTPSConnection', lambda *a, **k: connection)
    monkeypatch.setattr(background, 'secret', lambda name: 'synthetic-credential')
    if outcome == 'limited':
        with pytest.raises(background.RateLimited) as exc:
            background.observe('coverage_gap')
        assert exc.value.delay == 27
    elif outcome == 'invalid':
        with pytest.raises(ValueError):
            background.observe('coverage_gap')
    else:
        retained, body, _ = background.observe('coverage_gap')
        assert (retained['http_status'], body, retained['raw_sha256']) == (status, raw, sha(raw))
