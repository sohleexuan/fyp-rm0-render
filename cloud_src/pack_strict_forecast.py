"""Package the accepted release manifest and its runtime evidence for Render."""

import argparse
import base64
from contextlib import closing
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
import lzma
from pathlib import Path, PurePosixPath
import sqlite3
import tarfile


CONFIG_NAME = 'strict-forecast.json'
FILE_INDEX = 'bundle-files.sha256.json'
CAPTURE_ROLES = ('season_fixtures', 'season_results_csv', 'historical_completions', 'coverage_gap')
COMPARISON_ROLE = 'completion_review'


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + '\n').encode('utf-8')


def sha256(value):
    return hashlib.sha256(value).hexdigest()


def relative_source(root, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('The accepted manifest has an invalid source path')
    return (root / value).resolve()


def read_database(path):
    # The bundle copies the accepted bytes. A live SQLite sidecar could make
    # the copy disagree with the state read by the application.
    sidecars = (path.with_name(path.name + suffix) for suffix in ('-wal', '-journal'))
    if any(sidecar.is_file() and sidecar.stat().st_size for sidecar in sidecars):
        raise ValueError(f'Close the SQLite writer before packaging {path.name}')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as database:
        if database.execute('PRAGMA journal_mode').fetchone() != ('delete',):
            raise ValueError(f'Package a committed rollback-journal copy of {path.name}')
        database.execute('BEGIN')
        if database.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise ValueError(f'SQLite check failed for {path.name}')
        return path.read_bytes()


def verified_pair(directory, filename, receipt_name, digest_field):
    original = (directory / filename).read_bytes()
    receipt = (directory / receipt_name).read_bytes()
    if sha256(original) != json.loads(receipt)[digest_field]:
        raise ValueError(f'SHA-256 does not match the receipt for {filename}')
    return original, receipt


def add_capture(files, capture, target):
    files[f'{target}/captures.sqlite'] = read_database(capture / 'captures.sqlite')
    for role in (*CAPTURE_ROLES, COMPARISON_ROLE):
        original = capture / 'captures' / role
        if role == COMPARISON_ROLE and not original.exists():
            continue
        prefix = f'{target}/captures/{role}'
        files[f'{prefix}/response.raw'], files[f'{prefix}/capture.json'] = verified_pair(
            original, 'response.raw', 'capture.json', 'raw_sha256')
        if role in CAPTURE_ROLES:
            files[f'{prefix}/proof.json'] = (original / 'proof.json').read_bytes()


def archived_files(configuration, public_key_mount, ca_mount):
    config = json.loads(configuration.read_bytes())
    if config['schema_version'] != 'strict-forecast-release-v1':
        raise ValueError('Unsupported accepted release manifest version')
    root = configuration.parent
    capture = relative_source(root, config['capture_directory'])
    files = {}
    capture_targets = {capture: 'archive/authenticated'}
    add_capture(files, capture, capture_targets[capture])

    completion = config['completion_archive']
    ledger = relative_source(root, completion['ledger'])
    bindings = relative_source(root, completion['binding_directory'])
    originals = relative_source(root, completion['capture_directory'])
    files['archive/completions/ledger.sqlite3'] = read_database(ledger)
    files['archive/completions/bindings/evidence.sqlite'] = read_database(bindings / 'evidence.sqlite')
    files['archive/completions/bindings/bindings.json'], files['archive/completions/bindings/binding-receipt.json'] = (
        verified_pair(bindings, 'bindings.json', 'binding-receipt.json', 'artifact_sha256'))
    files['archive/completions/originals/archive.sqlite'] = read_database(originals / 'archive.sqlite')
    files['archive/completions/originals/response.json'], files['archive/completions/originals/receipt.json'] = (
        verified_pair(originals, 'response.json', 'receipt.json', 'raw_sha256'))

    fixtures = []
    seen_ids = set()
    for row in config['fixtures']:
        match_id = row['provider_match_id']
        if type(match_id) is not int or match_id < 1 or match_id in seen_ids:
            raise ValueError('Invalid fixture ID in the accepted manifest')
        seen_ids.add(match_id)
        fixture_capture = relative_source(root, row.get('capture_directory', config['capture_directory']))
        if fixture_capture not in capture_targets:
            capture_targets[fixture_capture] = f'archive/authenticated-{match_id}'
            add_capture(files, fixture_capture, capture_targets[fixture_capture])
        cutoff = row['information_cutoff_utc']
        if datetime.fromisoformat(cutoff).utcoffset() != timezone.utc.utcoffset(None):
            raise ValueError(f'Information cutoff is not UTC for {match_id}')
        history = relative_source(root, row['history_directory'])
        schedules = relative_source(root, row['accepted_schedules'])
        policy = relative_source(root, row['freshness_policy'])
        target = f'fixtures/{match_id}'
        files[f'{target}/history/history.sqlite'] = read_database(history / 'history.sqlite')
        files[f'{target}/accepted-schedules.json'], files[f'{target}/export-receipt.json'] = verified_pair(
            schedules.parent, schedules.name, 'export-receipt.json', 'export_sha256')
        files[f'{target}/policy/policy.sqlite'] = read_database(policy / 'policy.sqlite')
        fixture = dict(
            provider_match_id=match_id,
            information_cutoff_utc=cutoff,
            history_directory=f'{target}/history',
            accepted_schedules=f'{target}/accepted-schedules.json',
            freshness_policy=f'{target}/policy',
        )
        if fixture_capture != capture:
            fixture['capture_directory'] = capture_targets[fixture_capture]
        fixtures.append(fixture)
    if type(config['schedule_fixture_id']) is not int or config['schedule_fixture_id'] not in seen_ids:
        raise ValueError('Schedule fixture is absent from the accepted manifest')

    transport = {}
    for field, mount in (('public_key', public_key_mount), ('ca_bundle', ca_mount)):
        if not PurePosixPath(mount).is_absolute() or '..' in PurePosixPath(mount).parts or '\\' in mount:
            raise ValueError('Trust files require absolute deployment paths outside the bundle')
        trust = relative_source(root, config['transport'][field]).read_bytes()
        if field == 'ca_bundle' and mount == '/app/cloud_src/ca-bundle.pem':
            if trust != Path(__file__).with_name('ca-bundle.pem').read_bytes():
                raise ValueError('The accepted CA differs from the packaged CA. Set --ca-mount separately.')
        transport[field] = dict(path=mount, sha256=sha256(trust), size_bytes=len(trust))
    files[CONFIG_NAME] = json_bytes(dict(
        schema_version=config['schema_version'],
        capture_directory='archive/authenticated',
        transport={key: entry['path'] for key, entry in transport.items()},
        completion_archive=dict(
            ledger='archive/completions/ledger.sqlite3',
            binding_directory='archive/completions/bindings',
            capture_directory='archive/completions/originals',
        ),
        schedule_fixture_id=config['schedule_fixture_id'],
        fixtures=fixtures,
    ))
    return files, fixtures, transport


def tar_bytes(files):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        # Adjacent exports let the XZ dictionary reuse their common bytes.
        order = sorted(files, key=lambda path: (not path.endswith('/accepted-schedules.json'), path))
        for path in order:
            raw = files[path]
            member = tarfile.TarInfo(path)
            member.size = len(raw)
            member.mode = 0o600
            tar.addfile(member, io.BytesIO(raw))
    return stream.getvalue()


def package(configuration, output, *, public_key_mount, ca_mount, compare_gzip=False):
    files, fixtures, transport = archived_files(configuration.resolve(), public_key_mount, ca_mount)
    index = {name: dict(sha256=sha256(raw), size_bytes=len(raw)) for name, raw in files.items()}
    files[FILE_INDEX] = json_bytes(dict(schema_version='strict-forecast-bundle-files-v1', files=index))
    data = tar_bytes(files)
    compressed = lzma.compress(data, preset=6)
    encoded = base64.b64encode(compressed)
    summary = dict(
        schema_version='strict-forecast-bundle-report-v1',
        compressed_bytes=len(compressed),
        base64_bytes=len(encoded),
        sha256=sha256(compressed),
        files_sha256=sha256(files[FILE_INDEX]),
        unpacked_tar_bytes=len(data),
        file_count=len(files),
        fixtures={str(row['provider_match_id']): row['information_cutoff_utc'] for row in fixtures},
        independent_trust=transport,
    )
    if compare_gzip:
        reference = gzip.compress(data, compresslevel=9, mtime=0)
        summary['gzip_comparison'] = dict(compressed_bytes=len(reference), base64_bytes=4 * ((len(reference) + 2) // 3))

    output.mkdir(parents=True, exist_ok=True)
    (output / 'strict-forecast.tar.xz').write_bytes(compressed)
    (output / 'strict-forecast.tar.xz.b64').write_bytes(encoded)
    (output / FILE_INDEX).write_bytes(files[FILE_INDEX])
    (output / 'bundle-report.json').write_bytes(json_bytes(summary))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('configuration', type=Path, help='Existing accepted strict release manifest')
    parser.add_argument('output', type=Path, help='Local directory for the archive and its hash report')
    parser.add_argument('--public-key-mount', default='/etc/secrets/strict-source-collector-public.pem')
    parser.add_argument('--ca-mount', default='/app/cloud_src/ca-bundle.pem')
    parser.add_argument('--compare-gzip', action='store_true', help='Report gzip size for comparison')
    args = parser.parse_args()
    summary = package(args.configuration, args.output, public_key_mount=args.public_key_mount,
                      ca_mount=args.ca_mount, compare_gzip=args.compare_gzip)
    print(json_bytes(summary).decode('utf-8'), end='')


if __name__ == '__main__':
    main()
