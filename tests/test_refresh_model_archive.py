from datetime import datetime, timedelta, timezone
import hashlib
import json
from zipfile import ZipFile

import pytest
from cryptography.hazmat.primitives import serialization
from test_transport_proof import sample

from fyp_replay_api import collect_authenticated_sources as collector
from fyp_replay_api.transport_proof import TransportVerifier, load_proof, read_capture, verify_proof
from tools import refresh_model_archive as archive


def test_supplied_pem_signs_actual_capture_without_windows_authority(sample, tmp_path, monkeypatch):
    capture, _, prove, _, _, key = sample
    role = capture['role']
    before_admission = {field: value for field, value in capture.items() if field != 'ingested_at_utc'}
    peer = {field: value for field, value in prove(capture)['observation']['payload'].items()
            if field not in ('capture', 'kind')}
    key_file = tmp_path / 'protected' / 'collector.pem'
    key_file.parent.mkdir()
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    authority, cycle = tmp_path / 'authority', tmp_path / 'cycle'
    monkeypatch.setattr(collector, 'dpapi', lambda *args: pytest.fail('Portable collection touched DPAPI'))
    monkeypatch.setattr(collector, 'TransportVerifier', lambda public: TransportVerifier(public, tmp_path/'ca.pem'))
    monkeypatch.setattr(collector, 'observe', lambda selected, filters: (before_admission, b'[]', peer))

    collector.collect(cycle, role, authority, private_key_file=key_file)

    public = authority/'observer-public.pem'
    proof, captured = load_proof(cycle, role), read_capture(cycle, role)
    verifier = TransportVerifier(public, tmp_path/'ca.pem')
    assert list(authority.iterdir()) == [public]
    assert captured[1] == b'[]'
    assert verify_proof(captured[0], proof, verifier, datetime.now(timezone.utc))[0] == 'passed'


def test_collect_only_builds_signed_relay_package_without_upload(tmp_path, monkeypatch):
    roles = ('season_fixtures', 'season_results_csv', 'historical_completions', 'coverage_gap')
    schedule = {'matches': [{'id': 123, 'status': 'TIMED',
                             'utcDate': (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}]}
    key_file = tmp_path / 'outside-output.pem'
    def collect_role(cycle, role, authority, **options):
        assert authority == tmp_path/'authority'
        assert options['private_key_file'] == key_file
        if role in roles[2:]:
            assert options['fixture_id'] == 123
        directory = cycle/'captures'/role
        directory.mkdir(parents=True)
        (directory/'capture.json').write_bytes(b'{}')
        (directory/'proof.json').write_bytes(b'{}')
        (directory/'response.raw').write_bytes(json.dumps(schedule).encode() if role == roles[0] else b'[]')

    monkeypatch.setattr(archive, 'collect_role', collect_role)
    monkeypatch.setattr(archive, 'read_capture', lambda cycle, role: ({}, (cycle/'captures'/role/'response.raw').read_bytes()))
    monkeypatch.setattr(archive, 'reconcile', lambda *args: {'conflicting_scores': [], 'extra_rows': [], 'missing': []})
    monkeypatch.setattr(archive, 'build_opener', lambda *args: pytest.fail('Collect-only mode contacted production'))
    monkeypatch.setattr(archive, 'upload', lambda *args: pytest.fail('Collect-only mode uploaded to production'))

    report = {}
    archive.refresh(tmp_path, report, collect_only=True, collector_key_file=key_file)

    package = tmp_path/'signed.zip'
    assert report['state'] == 'collected'
    assert report['package_sha256'] == hashlib.sha256(package.read_bytes()).hexdigest()
    assert 'import' not in report
    with ZipFile(package) as zip_file:
        assert set(zip_file.namelist()) == {f'captures/{role}/{name}' for role in roles
                                           for name in ('capture.json', 'proof.json', 'response.raw')}
    with pytest.raises(ValueError, match='PORTABLE_COLLECTOR_REQUIRES_COLLECT_ONLY'):
        archive.refresh(tmp_path, {}, collector_key_file=key_file)
