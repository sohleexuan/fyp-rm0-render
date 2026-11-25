"""Strict fixture composition from mounted configuration and accepted history."""
from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3

import pytest

from fyp_replay_api import strict_release_config as release
from fyp_replay_api.source_archive import _canonical, _digest


@pytest.fixture
def configured_release(tmp_path):
    def file(relative):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    for relative in (
        'configured/captures/captures.sqlite', 'configured/trust/collector.pem',
        'configured/trust/roots.pem', 'configured/ledger/completions.sqlite',
        'configured/bindings/evidence.sqlite', 'configured/completions/archive.sqlite',
        'configured/records/schedule.json', 'configured/records/export-receipt.json',
        'configured/policy/policy.sqlite',
    ):
        file(relative)

    accepted = '2026-11-19T08:20:00Z'
    fixtures = []
    for match_id, hour in ((560642, 15), (560643, 12)):
        history = file(f'configured/{match_id}/history.sqlite')
        document = {'fixture': {'provider_match_id': match_id, 'kickoff_at_utc': f'2026-11-21T{hour}:00:00Z'}}
        fingerprint = _digest(document)
        with closing(sqlite3.connect(history)) as connection, connection:
            connection.execute('''
                CREATE TABLE history (id INTEGER PRIMARY KEY, document BLOB, document_sha256 TEXT,
                                      accepted_at_utc TEXT, receipt_sha256 TEXT)
            ''')
            connection.execute('INSERT INTO history VALUES (1,?,?,?,?)',
                               (_canonical(document), fingerprint, accepted, _digest([fingerprint, accepted])))
        fixtures.append({
            'provider_match_id': match_id,
            'information_cutoff_utc': f'2026-11-19T08:{hour + 20}:00Z',
            'history_directory': str(match_id),
            'accepted_schedules': 'records/schedule.json',
            'freshness_policy': 'policy',
        })
    value = {
        'schema_version': 'strict-forecast-release-v1',
        'capture_directory': 'captures',
        'transport': {'public_key': 'trust/collector.pem', 'ca_bundle': 'trust/roots.pem'},
        'completion_archive': {
            'ledger': 'ledger/completions.sqlite',
            'binding_directory': 'bindings',
            'capture_directory': 'completions',
        },
        'schedule_fixture_id': 560642,
        'fixtures': fixtures,
    }
    return tmp_path/'configured/strict.json', value


def test_configured_release_resolves_relative_to_file_without_using_current_directory(
        configured_release, monkeypatch, tmp_path):
    path, config = configured_release
    path.write_text(json.dumps(config))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(release.CONFIG_ENV, 'configured/strict.json')
    keys = []

    def verifier(key, roots):
        keys.append((key, roots))
        return object()

    monkeypatch.setattr(release, 'TransportVerifier', verifier)
    selected = release.configured_strict_source()
    assert keys == [(path.parent/'trust/collector.pem', path.parent/'trust/roots.pem')]
    matches = selected.selections
    assert set(matches) == {560642, 560643}
    assert matches[560642].cutoff_utc == datetime(2026, 11, 19, 8, 35, tzinfo=timezone.utc)
    assert matches[560643].cutoff_utc == datetime(2026, 11, 19, 8, 32, tzinfo=timezone.utc)
    one, two = (matches[match].source for match in (560642, 560643))
    assert one.history_directory != two.history_directory
    assert one.cycle == two.cycle == path.parent/'captures'
    assert one.verifier is two.verifier


def test_bundle_requires_independent_trust_files(configured_release, monkeypatch, tmp_path):
    path, config = configured_release
    path.write_text(json.dumps(config))
    monkeypatch.setenv(release.CONFIG_ENV, str(path))
    monkeypatch.delenv(release.COLLECTOR_PUBLIC_KEY_ENV, raising=False)
    monkeypatch.delenv(release.CA_BUNDLE_ENV, raising=False)
    used = []

    def verifier(*paths):
        used.append(paths)
        return object()

    monkeypatch.setattr(release, 'TransportVerifier', verifier)
    with pytest.raises(ValueError, match='STRICT_RELEASE_TRANSPORT_INVALID'):
        release.configured_strict_source(require_external_transport=True)
    public_key, ca_bundle = tmp_path / 'collector.pem', tmp_path / 'roots.pem'
    for file in (public_key, ca_bundle):
        file.touch()
    monkeypatch.setenv(release.COLLECTOR_PUBLIC_KEY_ENV, str(public_key))
    monkeypatch.setenv(release.CA_BUNDLE_ENV, str(ca_bundle))
    assert set(release.configured_strict_source(require_external_transport=True).selections) == {560642, 560643}
    assert used == [(public_key, ca_bundle)]


def test_fixture_capture_override_keeps_shared_default_and_uses_selected_schedule(configured_release, monkeypatch):
    path, config = configured_release
    separate = path.parent/'second-cycle'
    separate.mkdir()
    (separate/'captures.sqlite').touch()
    config['fixtures'][1]['capture_directory'] = 'second-cycle'
    config['schedule_fixture_id'] = 560643
    path.write_text(json.dumps(config))
    monkeypatch.setattr(release, 'TransportVerifier', lambda *_: object())
    selected = release.load_strict_source(path)
    assert selected.selections[560642].source.cycle == path.parent/'captures'
    assert selected.selections[560643].source.cycle == separate
    assert selected._offline_schedule.__self__ is selected.selections[560643].source
    assert selected.selections[560642].cutoff_utc == datetime(2026, 11, 19, 8, 35, tzinfo=timezone.utc)
    assert selected.selections[560643].cutoff_utc == datetime(2026, 11, 19, 8, 32, tzinfo=timezone.utc)


def test_override_capture_cannot_supply_the_trusted_key(configured_release, monkeypatch):
    path, config = configured_release
    separate = path.parent/'second-cycle'
    separate.mkdir()
    (separate/'captures.sqlite').touch()
    (separate/'collector.pem').touch()
    config['fixtures'][1]['capture_directory'] = 'second-cycle'
    config['transport']['public_key'] = 'second-cycle/collector.pem'
    path.write_text(json.dumps(config))
    monkeypatch.setattr(release, 'TransportVerifier', lambda *_: object())
    with pytest.raises(ValueError, match='STRICT_RELEASE_TRANSPORT_INVALID'):
        release.load_strict_source(path)


@pytest.mark.parametrize(('change', 'reason'), [
    ('duplicate_fixture', 'STRICT_RELEASE_FIXTURE_INVALID'),
    ('other_binding', 'STRICT_RELEASE_FIXTURE_INVALID'),
    ('cutoff_before_acceptance', 'STRICT_RELEASE_FIXTURE_INVALID'),
    ('cutoff_at_kickoff', 'STRICT_RELEASE_FIXTURE_INVALID'),
    ('naive_cutoff', 'STRICT_RELEASE_FIXTURE_INVALID'),
    ('unknown_schedule', 'STRICT_RELEASE_FIXTURE_INVALID'),
    ('unavailable_key', 'STRICT_RELEASE_PATH_UNAVAILABLE'),
    ('archive_supplied_key', 'STRICT_RELEASE_TRANSPORT_INVALID'),
])
def test_rejects_bad_release_bindings(configured_release, monkeypatch, change, reason):
    path, config = configured_release
    target = config['fixtures'][0]
    if change == 'duplicate_fixture':
        config['fixtures'].append(target.copy())
    elif change == 'other_binding':
        target['history_directory'] = config['fixtures'][1]['history_directory']
    elif change == 'cutoff_before_acceptance':
        target['information_cutoff_utc'] = '2026-11-19T08:19:59Z'
    elif change == 'cutoff_at_kickoff':
        target['information_cutoff_utc'] = '2026-11-21T15:00:00Z'
    elif change == 'naive_cutoff':
        target['information_cutoff_utc'] = '2026-11-19T08:35:00'
    elif change == 'unknown_schedule':
        config['schedule_fixture_id'] = 560645
    elif change == 'unavailable_key':
        config['transport']['public_key'] = 'missing.pem'
    else:
        (path.parent/'captures/collector.pem').touch()
        config['transport']['public_key'] = 'captures/collector.pem'
    path.write_text(json.dumps(config))
    monkeypatch.setattr(release, 'TransportVerifier', lambda *_: object())
    with pytest.raises(ValueError, match=f'^{reason}$'):
        release.load_strict_source(path)


def test_release_config_can_be_disabled_but_rejects_duplicate_json_keys(tmp_path, monkeypatch):
    monkeypatch.delenv(release.CONFIG_ENV, raising=False)
    assert release.configured_strict_source() is None
    path = tmp_path/'strict.json'
    path.write_text('{"schema_version": "strict-forecast-release-v1", "schema_version": "spoofed"}')
    monkeypatch.setenv(release.CONFIG_ENV, str(path))
    with pytest.raises(ValueError, match='STRICT_RELEASE_CONFIG_INVALID'):
        release.configured_strict_source()
