"""Read production evidence for one accepted Windows collection without triggering a model."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlencode
from urllib.request import urlopen

from record_scheduled_sync import save
from refresh_model_archive import ORIGIN, ROOT

RUNTIME = Path(os.environ['LOCALAPPDATA']) / 'epl-fyp-live'
SERVICE = 'srv-dbrd1l49v7es73c873j0'
RENDER = Path.home() / ('Documents/ChatGPT/fyp-fr4-favourites-dev-20261016-01/'
                        '.runtime/rm0-render-cloud-20261113/tools/render/render.exe')


def utc():
    return datetime.now(timezone.utc)


def dt(value):
    return datetime.fromisoformat(value)


def logs(start, now):
    env = {**os.environ, 'RENDER_CLI_CONFIG_PATH': str(RUNTIME / 'render-cli.yaml')}
    times = [v.isoformat().replace('+00:00', 'Z') for v in (start, now)]
    proc = subprocess.run([str(RENDER), 'logs', '--resources', SERVICE, '--start', times[0],
                           '--end', times[1], '--text', 'EPL', '--limit', '500', '-o', 'json'],
                          env=env, capture_output=True, encoding='utf-8', timeout=60, check=True)
    records = []
    raw = proc.stdout.strip()
    while raw:
        obj, end = json.JSONDecoder().raw_decode(raw)
        records.extend(obj if isinstance(obj, list) else [obj])
        raw = raw[end:].lstrip()
    return sorted((r for r in records if 'message' in r), key=lambda r: dt(r['timestamp']))


def read_json(path):
    return json.loads(path.read_bytes())


def matching(rows, needle):
    return [dict(timestamp=r['timestamp'], message=r['message']) for r in rows if needle in r['message']]


def inspect(slot):
    receipt = read_json(slot / 'receipt.json')
    if receipt.get('new_archive') is not True:
        raise ValueError('A new archive receipt is required')
    archive = receipt['import']['receipt']
    baseline = {row['match_id']: row for row in read_json(slot/'before-upload.json')
                if row.get('http') == 200 and row.get('empty') is True
                and dt(row['checked_at_utc']) <= dt(archive['accepted_at_utc'])}
    sys.path.insert(0, str(RUNTIME))
    import run  # Load the existing local connection profile.
    from cloud_db import configured_store
    from fyp_replay_api.forecast_jobs import job_id
    from fyp_replay_api.upcoming import UpcomingFixture

    with urlopen(ORIGIN + '/api/v1/upcoming-fixtures', timeout=60) as response:
        listing = json.load(response)
    now = utc()
    rows = logs(dt(archive['accepted_at_utc']) - timedelta(seconds=2), now)
    store = configured_store()
    observed = dict(checked_at_utc=now.isoformat(), archive=archive, fixtures=[])
    # Resume any match already seen in a pre-kickoff browser even if the fixture later disappears.
    verified = {}
    for file in slot.glob('browser-*.json'):
        b = read_json(file)
        if b.get('response') and b.get('execution_fixture'):
            verified[int(b['id'])] = b['execution_fixture']
    fixtures = {f['provider_match_id']: f for f in listing['items'] if f['status'] == 'TIMED'
                and now < dt(f['kickoff_at_utc']) <= now + timedelta(hours=72)}
    for mid, f in verified.items():
        fixtures.setdefault(mid, f)
    ordered = sorted(fixtures.values(), key=lambda f: (f['provider_match_id'] != 560663, f['kickoff_at_utc']))
    if verified:
        ordered = [f for f in ordered if f['provider_match_id'] in verified]
    elif (560663 in baseline and 560663 in fixtures
          and dt(baseline[560663]['kickoff_at_utc']) == dt(fixtures[560663]['kickoff_at_utc'])
          == dt('2026-12-02T19:30:00+00:00')):
        # A different execution could have reached the guest between baseline and acceptance.
        query = urlencode({'kickoff': fixtures[560663]['kickoff_at_utc']})
        with urlopen(ORIGIN + '/api/v1/saved-predictions/by-fixture/560663?' + query, timeout=60) as response:
            current = json.load(response)
        if current and dt(current['saved_at_utc']) < dt(archive['accepted_at_utc']):
            observed['preferred_match_already_saved'] = current['record_id']
            ordered = [f for f in ordered if f['provider_match_id'] != 560663]
        else:
            ordered = [fixtures[560663]]
    for raw in ordered:
        mid = raw['provider_match_id']
        kickoff = dt(raw['kickoff_at_utc'])
        if mid not in baseline or kickoff != dt(baseline[mid]['kickoff_at_utc']):
            continue
        if mid == 560663 and kickoff != dt('2026-12-02T19:30:00+00:00'):
            continue
        eid = job_id(UpcomingFixture.model_validate_json(json.dumps(raw)))
        selected = matching(rows, f"EPL input selection match={mid} archive={archive['archive_sha256']} source=postgres ")
        item = dict(match_id=mid, kickoff=kickoff.isoformat(), execution_id=eid,
                    selection=selected, prior_public=baseline[mid], phase='awaiting_worker')
        observed['fixtures'].append(item)
        rec = store.execution(eid)
        if not rec:
            item['worker'] = matching(rows, f'Scheduled EPL match {mid} ')[-1:]
            continue
        rid = str(rec['record_id'])
        admission = matching(rows, f'Scheduled EPL admission match={mid} execution={eid} record={rid} ')
        completed = dt(rec['document']['preview']['completed_at_utc'])
        saved = dt(rec['saved_at_utc'])
        item.update(record_id=rid, completed=completed.isoformat(), saved=saved.isoformat(), admission=admission)
        if not (selected and admission and any(dt(r['timestamp']) <= completed for r in selected)
                and dt(archive['accepted_at_utc']) <= completed <= saved < kickoff):
            item['phase'] = 'awaiting_correlated_worker_evidence'
            continue
        browser = slot / f'browser-{mid}.json'
        if not browser.exists():
            if utc() >= kickoff:
                item['phase'] = 'missed_pre_kickoff_browser'
                continue
            result = subprocess.run(['node', str(ROOT/'tools/verify_upcoming_prediction.cjs'),
                                     str(mid), kickoff.isoformat(), rid, str(browser)], timeout=150)
            if result.returncode:
                item['phase'] = 'browser_check_failed'
                continue
        ui = read_json(browser)
        if not (ui['response']['record_id'] == rid and ui['http'] == 200 and ui['cookie_sent'] is False
                and dt(ui['response']['generated_at_utc']) == completed
                and dt(ui['response']['saved_at_utc']) == saved and saved <= dt(ui['checked_at_utc']) < kickoff):
            raise ValueError('Browser and database evidence disagree')
        if 'execution_fixture' not in ui:
            ui['execution_fixture'] = raw
            save(browser, ui)
        item['browser'] = browser.name
        item['phase'] = 'public_before_kickoff'
        scans = matching(rows, 'Scheduled EPL scan checked=')
        for scan in scans:
            m = re.search(r'Scheduled EPL scan checked=(\S+) previously_available=([\d,]+)', scan['message'])
            if m and dt(m[1]) > dt(ui['checked_at_utc']) and str(mid) in m[2].split(','):
                with store.database.connect() as conn:
                    ids = conn.execute('SELECT record_id FROM fr3_preview.records WHERE execution_id=%s '
                                       'AND provider_match_id=%s AND kickoff_at=%s', (eid, mid, kickoff)).fetchall()
                item.update(later_scan=scan, after_scan_ids=[str(r[0]) for r in ids],
                            database_read_at_utc=utc().isoformat())
                if item['after_scan_ids'] == [rid]:
                    item['phase'] = 'confirmed_unique_after_scan'
                else:
                    item['phase'] = 'uniqueness_failed'
                break
        break
    save(slot/'publication-latest.json', observed)
    for item in observed['fixtures']:
        if item['phase'] in ('public_before_kickoff', 'confirmed_unique_after_scan'):
            first = slot/'public-proof.json'
            if not first.exists():
                save(first, item)
            if item['phase'] == 'confirmed_unique_after_scan':
                save(slot/'after-scan.json', item)
    print([(i['match_id'], i['phase']) for i in observed['fixtures']])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('slot', type=Path)
    inspect(parser.parse_args().slot.resolve())
