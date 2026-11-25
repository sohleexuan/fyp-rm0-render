"""The release bundle preserves independent collection cycles and shared evidence."""
from contextlib import closing
import hashlib
import json
import sqlite3

from pack_strict_forecast import CAPTURE_ROLES, archived_files


def write(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)


def database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute('CREATE TABLE original (value TEXT)')
        connection.execute('INSERT INTO original VALUES (?)', (path.parent.name,))


def pair(directory, name, receipt, field, raw):
    write(directory/name, raw)
    write(directory/receipt, json.dumps({field: hashlib.sha256(raw).hexdigest()}).encode())


def test_pack_preserves_distinct_cycles_and_only_copies_the_shared_cycle_once(tmp_path):
    for cycle in ('original-cycle', 'new-cycle'):
        directory = tmp_path/cycle
        database(directory/'captures.sqlite')
        for role in CAPTURE_ROLES:
            packet = directory/'captures'/role
            pair(packet, 'response.raw', 'capture.json', 'raw_sha256', f'{cycle}:{role}'.encode())
            write(packet/'proof.json', f'{cycle}:{role}:proof'.encode())
        write(directory/'private-key.pem', b'must not enter the evidence bundle')
    database(tmp_path/'ledger/ledger.sqlite3')
    database(tmp_path/'bindings/evidence.sqlite')
    pair(tmp_path/'bindings', 'bindings.json', 'binding-receipt.json', 'artifact_sha256', b'bindings')
    database(tmp_path/'originals/archive.sqlite')
    pair(tmp_path/'originals', 'response.json', 'receipt.json', 'raw_sha256', b'original completion body')
    write(tmp_path/'collector.pem', b'independent collector public key')
    write(tmp_path/'ca.pem', b'independent CA roots')
    fixtures = []
    histories = {}
    for match_id in (560642, 560643, 560658):
        directory = tmp_path/str(match_id)
        database(directory/'history/history.sqlite')
        histories[match_id] = (directory/'history/history.sqlite').read_bytes()
        database(directory/'policy/policy.sqlite')
        pair(directory, 'accepted-schedules.json', 'export-receipt.json', 'export_sha256',
             f'accepted schedule {match_id}'.encode())
        row = dict(provider_match_id=match_id, information_cutoff_utc='2026-11-19T08:25:40.585929+00:00',
                   history_directory=f'{match_id}/history', accepted_schedules=f'{match_id}/accepted-schedules.json',
                   freshness_policy=f'{match_id}/policy')
        if match_id == 560658:
            row['capture_directory'] = 'new-cycle'
        fixtures.append(row)
    manifest = dict(schema_version='strict-forecast-release-v1', capture_directory='original-cycle',
                    transport=dict(public_key='collector.pem', ca_bundle='ca.pem'),
                    completion_archive=dict(ledger='ledger/ledger.sqlite3', binding_directory='bindings',
                                            capture_directory='originals'), schedule_fixture_id=560658, fixtures=fixtures)
    configuration = tmp_path/'strict.json'
    configuration.write_text(json.dumps(manifest))
    files, rows, trust = archived_files(configuration, '/etc/secrets/collector.pem', '/etc/secrets/ca.pem')
    packed = json.loads(files['strict-forecast.json'])
    assert packed['capture_directory'] == 'archive/authenticated'
    assert packed['schedule_fixture_id'] == 560658
    assert 'capture_directory' not in rows[0] and 'capture_directory' not in rows[1]
    assert rows[2]['capture_directory'] == 'archive/authenticated-560658'
    assert packed['fixtures'] == rows
    assert sum(name.endswith('/captures.sqlite') for name in files) == 2
    for role in CAPTURE_ROLES:
        assert files[f'archive/authenticated/captures/{role}/response.raw'] == f'original-cycle:{role}'.encode()
        assert files[f'archive/authenticated-560658/captures/{role}/response.raw'] == f'new-cycle:{role}'.encode()
    for match_id, raw in histories.items():
        assert files[f'fixtures/{match_id}/history/history.sqlite'] == raw
    assert not any('private-key' in name or name.endswith('.pem') for name in files)
    assert trust['public_key']['path'] == '/etc/secrets/collector.pem'
