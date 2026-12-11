"""Collect an EPL model archive for signed relay or direct Windows upload."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'development/apps/replay-api/src'), str(ROOT / 'cloud_src'), str(ROOT / 'fyp/src')]
from fyp_replay_api import collect_authenticated_sources as collector
from fyp_replay_api.admin_strict_import import upload_statement
from fyp_replay_api.source_archive import _csv_rows
from fyp_replay_api.transport_proof import read_capture
from fyp_replay_api.upcoming import NoRedirects, load_aliases, team
from pack_strict_collection import pack_collection

ORIGIN = 'https://fyp-rm0-render.onrender.com'


def reconcile(schedule, csv_bytes, cutoff):
    aliases = load_aliases()
    year = int(schedule['matches'][0]['season']['startDate'][:4])
    rows = _csv_rows(csv_bytes, aliases, year, cutoff.date() + timedelta(days=1))
    finished = set()
    missing, conflicts = [], []
    for fixture in schedule['matches']:
        kickoff = datetime.fromisoformat(fixture['utcDate'])
        if fixture['status'] != 'FINISHED' or kickoff > cutoff:
            continue
        sides = [team(fixture[k], aliases).canonical_team_id for k in ('homeTeam', 'awayTeam')]
        key = (kickoff.date().isoformat(), *sides)
        if None in sides or key in finished:
            raise ValueError('Fixture identity could not be uniquely mapped')
        finished.add(key)
        entry = dict(match_id=fixture['id'], date=key[0], home=sides[0], away=sides[1])
        if key not in rows:
            missing.append(entry)
        elif rows[key]['score'] != tuple(fixture['score']['fullTime'][k] for k in ('home', 'away')):
            conflicts.append(entry)
    return dict(finished=len(finished), csv_rows=len(rows), missing=missing,
                conflicting_scores=conflicts, extra_rows=sorted(rows.keys() - finished))


def upload(package, authority):
    stamp = str(int(time.time()))
    raw = package.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    signature = collector.observer(authority).sign(upload_statement(stamp, digest))
    headers = {'Content-Type': 'application/zip', 'X-FYP-Observed-At': stamp,
               'X-FYP-Package-Sha256': digest, 'X-FYP-Collector-Signature': signature.hex()}
    request = Request(ORIGIN + '/api/v1/admin/strict-collections/collector', data=raw, headers=headers)
    try:
        with build_opener(NoRedirects()).open(request, timeout=100) as response:
            receipt = json.load(response)
            if receipt.get('source') not in ('postgres', 'release') or not receipt.get('archive_sha256'):
                raise ValueError('Unexpected collection receipt')
            return dict(http=response.status, package_sha256=digest, receipt=receipt)
    except HTTPError as error:
        try:
            reason = json.load(error).get('error')
        except (ValueError, AttributeError):
            reason = None
        return dict(http=error.code, package_sha256=digest, error=reason)


def collect_role(cycle, role, authority, **kwargs):
    for attempt in range(3):
        try:
            return collector.collect(cycle, role, authority, **kwargs)
        except collector.RateLimited as error:
            if attempt == 2 or error.delay > 300:
                raise
            print(role, 'HTTP 429; retrying in', error.delay, 'seconds', flush=True)
            time.sleep(error.delay)


def refresh(directory, report, *, collect_only=False, collector_key_file=None):
    collect_options = {}
    if collector_key_file is not None:
        if not collect_only:
            raise ValueError('PORTABLE_COLLECTOR_REQUIRES_COLLECT_ONLY')
        authority = directory / 'authority'
        collect_options['private_key_file'] = collector_key_file
    else:
        authority = collector.authority_dir()
        if not all((authority / n).is_file() for n in ('observer-private.dpapi', 'observer-public.pem')):
            raise ValueError('Existing enrolled collector required')
    cycle = directory / 'cycle'
    for role in ('season_fixtures', 'season_results_csv'):
        collect_role(cycle, role, authority, **collect_options)
    _, raw = read_capture(cycle, 'season_fixtures')
    schedule = json.loads(raw)
    _, csv_bytes = read_capture(cycle, 'season_results_csv')
    now = datetime.now(timezone.utc)
    audit = reconcile(schedule, csv_bytes, now)
    report.update(checked_at_utc=now.isoformat(), audit=audit, csv_sha256=hashlib.sha256(csv_bytes).hexdigest())
    candidates = sorted((datetime.fromisoformat(f['utcDate']), f['id']) for f in schedule['matches']
                        if f['status'] == 'TIMED' and now < datetime.fromisoformat(f['utcDate']))
    if not candidates or candidates[0][0] > now + timedelta(hours=72):
        report['state'] = 'outside_window'
        return
    window = {mid: when for when, mid in candidates if when <= now + timedelta(hours=72)}
    # The latest target's completion/gap queries also cover earlier target cutoffs.
    match_id = max(window, key=window.get)
    kickoff = window[match_id]
    report.update(provider_match_id=match_id, kickoff_at_utc=kickoff.isoformat())
    if audit['conflicting_scores'] or audit['extra_rows']:
        report['state'] = 'incomplete_results'
        return
    if audit['missing']:
        missing = sorted(row['match_id'] for row in audit['missing'])
        coverage = dict(completed_matches=audit['finished'], matched_matches=audit['finished'] - len(missing),
                        missing_csv_match_ids=missing)
        (cycle/'results-coverage.json').write_text(json.dumps(coverage, sort_keys=True), encoding='utf-8')
    for role in ('historical_completions', 'coverage_gap'):
        collect_role(cycle, role, authority, fixture_id=match_id, as_of=now, **collect_options)
    package = directory / 'signed.zip'
    pack_collection(cycle, package)
    if collect_only:
        report.update(state='collected', package_sha256=hashlib.sha256(package.read_bytes()).hexdigest())
        return
    # Establish the anonymous baseline before waking the worker with an upload.
    baseline = []
    for mid, when in window.items():
        query = urlencode({'kickoff': when.isoformat()})
        url = f'{ORIGIN}/api/v1/saved-predictions/by-fixture/{mid}?{query}'
        item = dict(match_id=mid, kickoff_at_utc=when.isoformat())
        try:
            with build_opener(NoRedirects()).open(url, timeout=20) as response:
                existing = json.load(response)
                item.update(http=response.status, empty=existing is None,
                            record_id=existing['record_id'] if existing is not None else None)
        except (OSError, ValueError, KeyError, TypeError) as error:
            item['error'] = type(error).__name__
        item['checked_at_utc'] = datetime.now(timezone.utc).isoformat()
        baseline.append(item)
    (directory / 'before-upload.json').write_text(json.dumps(baseline, indent=2), encoding='utf-8')
    report['import'] = upload(package, authority)
    report['state'] = 'accepted' if report['import']['http'] == 200 else 'import_failed'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--collect-only', action='store_true', help='Create the signed ZIP and skip production upload.')
    parser.add_argument('--collector-key-file', type=Path,
                        help='Ed25519 private PEM supplied by the trusted runner. Requires --collect-only.')
    args = parser.parse_args()
    if args.collector_key_file is not None and not args.collect_only:
        parser.error('--collector-key-file requires --collect-only')
    output = args.output
    if output is None:
        local_app_data = os.environ.get('LOCALAPPDATA')
        if not local_app_data:
            parser.error('--output is required when LOCALAPPDATA is unavailable')
        output = Path(local_app_data) / 'epl-fyp-live' / 'collections'
    started = datetime.now(timezone.utc)
    directory = output / (started.strftime('%Y%m%dT%H%M%SZ-') + uuid4().hex[:8])
    directory.mkdir(parents=True)
    report = dict(started_at_utc=started.isoformat())
    try:
        refresh(directory, report, collect_only=args.collect_only, collector_key_file=args.collector_key_file)
    except Exception as error:
        # Network exceptions can include a query credential. Only retain safe diagnostics.
        code = getattr(error, 'code', None)
        report.update(state='failed', error=code if isinstance(code, (int, str)) else type(error).__name__)
    report['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
    (directory / 'receipt.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    sys.exit(1 if report['state'] in ('failed', 'import_failed') else 0)
