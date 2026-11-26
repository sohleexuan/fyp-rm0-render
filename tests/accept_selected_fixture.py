"""Exercise selected-fixture preparation and a cold anonymous read through the deployable app."""
import argparse
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
from secrets import randbelow
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4

import replay_strict_forecast_history as pg
from fyp_replay_api.admin_auth import hash_password
from fyp_replay_api.development_history_db import HistoryDatabase, protect
from fyp_replay_api.provider_input import digest

ROOT = Path(__file__).resolve().parents[1]
HTTP = build_opener(ProxyHandler({}))
AUDIT = '''
import ipaddress
import json
import os
import sys
from urllib.parse import urlsplit

def audit(event, args):
    if event == 'subprocess.Popen':
        if 'fyp_replay_api.preview_worker' in str(args[1]):
            with open(os.environ['FYP_ACCEPTANCE_AUDIT_PATH'], 'a', encoding='utf-8') as out:
                out.write(json.dumps({'kind':'model_worker'}) + '\\n')
        return
    if event == 'urllib.Request':
        host = urlsplit(args[0]).hostname or ''
    elif event == 'http.client.connect':
        host = args[1]
    elif event == 'socket.getaddrinfo':
        host = args[0]
    elif event == 'socket.connect' and isinstance(args[1], tuple):
        host = args[1][0]
    else:
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except (TypeError, ValueError):
        pass
    with open(os.environ['FYP_ACCEPTANCE_AUDIT_PATH'], 'a', encoding='utf-8') as out:
        out.write(json.dumps({'kind':'external_network_attempt','host':str(host),'event':event}) + '\\n')
    raise RuntimeError('External network requested during archive-only fixture acceptance')

sys.addaudithook(audit)
'''

def read(path):
    return json.loads(path.read_bytes())


def save(path, obj):
    with path.open('x', encoding='utf-8') as out:
        json.dump(obj, out, indent=2, ensure_ascii=False)
        out.write('\n')


def clean_environment():
    return {k:v for k,v in os.environ.items() if not k.startswith(('FYP_', 'RENDER', 'PG'))
            and k not in ('DATABASE_URL','FOOTBALL_DATA_API_KEY','ODDSPAPI_API_KEY')}


def latest_health(origin):
    with HTTP.open(origin + '/healthz', timeout=2) as res:
        return res.status == 200 and json.loads(res.read()) == {'status':'ok'}


@contextmanager
def server(opts, config, password, sha, phase):
    # A different short absolute directory per launch avoids Windows MAX_PATH in extracted evidence.
    state = Path(tempfile.mkdtemp(prefix='f52-'))
    assert not any(state.iterdir())
    manifest = state / 'strict-forecast' / sha / 'strict-forecast.json'
    audit = opts.report / (phase + '-network.jsonl')
    audit.touch(exist_ok=False)
    transport = read(opts.trust)['transport']
    # Random ephemeral ports on Windows can appear in Chromium's forbidden-port list.
    for _ in range(40):
        port = 20000 + randbelow(30000)
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1',port))
            except OSError:
                continue
        break
    else:
        raise RuntimeError('Could not reserve an unprivileged loopback browser port')
    origin = 'http://127.0.0.1:' + str(port)
    extra = [opts.report/'audit', ROOT/'cloud_src', ROOT/'development/apps/replay-api/src', ROOT/'fyp/src', *opts.dependency]
    env = dict(clean_environment(), PYTHONPATH=os.pathsep.join(map(str, extra)), PYTHONDONTWRITEBYTECODE='1',
               PYTHONNOUSERSITE='1', FYP_ADMIN_ORIGIN=origin, FYP_ADMIN_USERNAME=pg.ADMIN,
               FYP_ADMIN_PASSWORD_HASH=hash_password(password), FYP_ADMIN_LOOPBACK_HTTP='1',
               FYP_STRICT_FORECAST_OFFLINE_SCHEDULE='1' if getattr(opts,'offline_schedule',True) else '0',
               FYP_CLOUD_LOCAL_HISTORY_CONFIG=str(config),
               FYP_CLOUD_STATE_DIR=str(state), FYP_CLOUD_WORKER_PYTHON=str(opts.worker),
               FYP_CLOUD_WEB_DIST=str(opts.dist), FYP_STRICT_FORECAST_BUNDLE_FILE=str(opts.bundle),
               FYP_STRICT_FORECAST_CONFIG=str(manifest), FYP_STRICT_FORECAST_BUNDLE_SHA256=sha,
               FYP_STRICT_FORECAST_COLLECTOR_PUBLIC_KEY_FILE=transport['public_key'],
               FYP_STRICT_FORECAST_CA_BUNDLE_FILE=transport['ca_bundle'],
               FYP_STRICT_PREPARED_DIRECTORY=str(opts.prepared_dir), PORT=str(port),
               FYP_ACCEPTANCE_AUDIT_PATH=str(audit))
    if hasattr(opts,'collection_dir'):
        env['FYP_STRICT_COLLECTION_DIRECTORY'] = str(opts.collection_dir)
    with (opts.report/(phase+'-server.log')).open('xb') as log:
        proc = subprocess.Popen([sys.executable, str(ROOT/'cloud_src/start.py')], env=env,
                                cwd=ROOT/'development', stdout=log, stderr=log, **pg.launch_options())
        try:
            deadline = time.monotonic() + 75
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f'{phase} server exited; inspect {log.name}')
                try:
                    if latest_health(origin):
                        break
                except OSError:
                    pass
                time.sleep(.2)
            else:
                raise TimeoutError(f'{phase} service health timeout; inspect {log.name}')
            assert manifest.is_file()
            info = dict(pid=proc.pid, state_directory=str(state), cache_empty_before_launch=True,
                        manifest=str(manifest), bundle_sha256=sha, origin=origin, phase=phase)
            save(opts.report/(phase+'-process.json'), info)
            yield origin, manifest, info
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=15)


def browser(opts, origin, phase, password, record_id=''):
    env = clean_environment()
    if phase != 'guest':
        env['FYP_STRICT_ACCEPTANCE_ADMIN_PASSWORD'] = password
    spec = json.dumps(dict(match=opts.match, report=str(opts.report), originalReport=str(opts.original_report or opts.report),
                           verifyStrictNotice=bool(opts.original_report)))
    command = ['node', str(ROOT/'tests/selected_fixture_browser.cjs'), str(opts.playwright), origin, phase, record_id, spec]
    result = subprocess.run(command, env=env, capture_output=True, encoding='utf-8', timeout=500, **pg.launch_options())
    if result.returncode:
        raise RuntimeError(result.stderr)
    return read(opts.report/(phase+'-browser.json'))


def observed_history(opts, manifest, row):
    from epl_prediction.features import build_feature_snapshot
    from epl_prediction.serialization import content_sha256
    from fyp_replay_api.fixture_archive_preparation import restore_archive_fixture
    from fyp_replay_api.strict_release_config import load_strict_source
    from fyp_replay_api.upcoming import UpcomingFixture
    transport = read(opts.trust)['transport']
    source = load_strict_source(manifest, public_key=transport['public_key'], ca_bundle=transport['ca_bundle'],
                                require_external_transport=True)
    fixture = UpcomingFixture.model_validate_json(json.dumps(read(opts.report/'prepared.json')['response']['fixture']))
    declared = read(opts.report/'prepared.json')['response']['strict_snapshot']
    approvals = [path for path in opts.prepared_dir.rglob('approval.json')
                 if read(path)['feature_snapshot_sha256'] == declared['feature_snapshot_sha256']
                 and read(path)['identity']['match_id'] == opts.match]
    approval, = approvals
    inputs_dir = approval.parent / 'inputs'
    selection = restore_archive_fixture(source, fixture, inputs_dir)
    inputs = selection.source(fixture)
    snapshot = build_feature_snapshot(inputs.fixture, inputs.history, as_of_utc=selection.cutoff_utc)
    selected = sorted(ref.entity_id for ref in snapshot.selected_revisions if ref.group == 'result')
    scores = selection.source.scores(fixture)
    provider_ids = {score.match_id:score.provider_match_id for score in scores.matches}
    selected_providers = sorted(provider_ids[match_id] for match_id in selected)
    receipt = read(inputs_dir / 'receipt.json')
    assert selected_providers == receipt['selected_provider_match_ids']
    assert len(selected) == len(set(selected)) == declared['history_match_count']
    assert content_sha256(snapshot) == row['document']['local_strict_prediction']['feature_snapshot_sha256'] == declared['feature_snapshot_sha256']
    return dict(provider_match_id=opts.match, cutoff_utc=selection.cutoff_utc.isoformat(),
                feature_snapshot_sha256=content_sha256(snapshot), history_matches=len(selected), selected_ids=selected,
                selected_provider_match_ids=selected_providers, future_prior_date_ids=receipt['future_prior_date_ids'])


def run(opts):
    opts.report.mkdir(exist_ok=True)
    assert (opts.dist/'index.html').is_file()
    bundle_info = read(opts.bundle.parent/'bundle-report.json')
    sha = hashlib.sha256(base64.b64decode(opts.bundle.read_bytes().strip(), validate=True)).hexdigest()
    assert sha == bundle_info['sha256'] and set(bundle_info['fixtures']) == {'560642','560643','560658'}
    assert str(opts.match) not in bundle_info['fixtures']
    if not (opts.report/'audit').exists():
        (opts.report/'audit').mkdir()
        (opts.report/'audit/sitecustomize.py').write_text(AUDIT, encoding='utf-8')
    if opts.mode == 'verify-guest':
        if opts.original_report is None or opts.original_report == opts.report:
            raise ValueError('Separate original and supplementary report directories required')
        original = read(opts.original_report/'acceptance.json')
        config = Path(read(opts.original_report/'local-postgres.json')['configuration_path'])
        cfg = read(config)
        db = HistoryDatabase.load(config)
        password = json.loads(protect(db.secret_file.read_bytes(), decrypt=True))['admin']
        record_id = original['record_id']
        with pg.postgres_running(cfg):
            rows = pg.records(db)
            assert len(rows) == 1 and rows[0]['record_id'] == record_id
            assert rows[0]['content_sha256'] == original['content_sha256']
            with server(opts,config,password,sha,'guest-cold') as (origin, manifest, process):
                before = browser(opts, origin, 'stats-before-guest', password)
                public = browser(opts, origin, 'guest', password, record_id)
                after = browser(opts, origin, 'stats-after-guest', password)
                assert before['provider_requests'] == after['provider_requests']
            assert rows == pg.records(db)
        assert (opts.report/'guest-cold-network.jsonl').read_text() == ''
        assert process['state_directory'] not in {p['state_directory'] for p in original['processes']}
        save(opts.report/'receipt.json', dict(record_id=record_id, content_sha256=original['content_sha256'],
             anonymous=public['anonymous'], strict_notice=public['text']['strict_notice'],
             provider_requests=after['provider_requests']-before['provider_requests'], worker_invocations=0,
             prediction_posts=0, compared_prediction_values=7, exact_database_readback=True, process=process))
        return
    runtime = ROOT/'development/.runtime'/('selected-' + uuid4().hex[:12])
    if not (opts.report/'local-postgres.json').exists():
        cfg = pg.create_postgres(runtime, opts.pg_bin, opts.report)
        config = runtime/'history-config.json'
    else:
        config = Path(read(opts.report/'local-postgres.json')['configuration_path'])
        cfg = read(config)
    db = HistoryDatabase.load(config)
    password = json.loads(protect(db.secret_file.read_bytes(), decrypt=True))['admin']
    with pg.postgres_running(cfg):
        if opts.mode == 'baseline':
            with server(opts,config,password,sha,'baseline') as (origin, manifest, info):
                observed = browser(opts, origin, 'baseline', password)
                assert observed['initial']['status'] != 'passed'
            return
        before = pg.records(db)
        if not before:
            assert not (opts.report/'generation-submission.json').exists(), 'Generation was already attempted; inspect receipts'
            with server(opts,config,password,sha,'generate-'+uuid4().hex[:6]) as (origin, manifest, gen):
                generated = browser(opts, origin, 'prepare', password)
                record_id = generated['record_id']
                grant = browser(opts, origin, 'grant', password, record_id)
        else:
            # Never generate a second record if verification or guest grant was interrupted.
            assert len(before) == 1
            record_id = read(opts.report/'generation-response.json')['save_receipt']['record_id']
            assert before[0]['record_id'] == record_id
            gen, = [read(f) for f in opts.report.glob('generate-*-process.json') if
                    any(json.loads(l)['kind']=='model_worker' for l in (opts.report/(read(f)['phase']+'-network.jsonl')).read_text().splitlines())]
            if not (opts.report/'grant-browser.json').exists():
                with server(opts,config,password,sha,'grant-'+uuid4().hex[:6]) as (origin, manifest, info):
                    browser(opts, origin, 'grant', password, record_id)
            grant = read(opts.report/'grant-browser.json')
        rows = pg.records(db)
        assert len(rows) == 1
        row, = rows
        assert row['provider_match_id'] == opts.match
        assert row['record_id'] == record_id and digest(row['document']) == row['content_sha256'] == grant['content_sha256']
        assert row['document']['preview']['tasks'] == read(opts.report/'generation-response.json')['tasks']
    # A second application launch and PostgreSQL restart exercise durable state only.
    with pg.postgres_running(cfg):
        if (opts.report/'stats-after-guest-browser.json').is_file():
            restart_file, = list(opts.report.glob('restart-*-process.json'))
            restart = read(restart_file)
            manifest = Path(restart['manifest'])
            start = read(opts.report/'stats-before-guest-browser.json')
            public = read(opts.report/'guest-browser.json')
            end = read(opts.report/'stats-after-guest-browser.json')
        else:
            with server(opts,config,password,sha,'restart-'+uuid4().hex[:6]) as (origin, manifest, restart):
                start = browser(opts, origin, 'stats-before-guest', password)
                public = browser(opts, origin, 'guest', password, record_id)
                end = browser(opts, origin, 'stats-after-guest', password)
        assert restart['pid'] != gen['pid'] and restart['state_directory'] != gen['state_directory']
        assert public['record_id'] == record_id and public['content_sha256'] == row['content_sha256']
        assert end['provider_requests'] == start['provider_requests']
        selection = observed_history(opts, manifest, row)
        assert pg.records(db) == rows
    network = {p.stem:[json.loads(l) for l in p.read_text().splitlines()] for p in opts.report.glob('*-network.jsonl')}
    assert not any(e['kind']=='external_network_attempt' for events in network.values() for e in events)
    assert sum(e['kind']=='model_worker' for events in network.values() for e in events) == 1
    prepared = read(opts.report/'prepared.json')
    save(opts.report/'selected-history.json', selection)
    save(opts.report/'acceptance.json', dict(match=opts.match, record_id=record_id, content_sha256=row['content_sha256'],
         execution_id=row['execution_id'], cutoff_utc=selection['cutoff_utc'], feature_snapshot_sha256=selection['feature_snapshot_sha256'],
         history_matches=selection['history_matches'], selected_history_file='selected-history.json', bundle_sha256=sha,
         checks=prepared['response']['checks'], record_counts=[0,1,1], exact_record_after_restart=True,
         saved_at_utc=row['saved_at_utc'], kickoff_at_utc=public['body']['fixture']['kickoff_at_utc'],
         admin_preparation_provider_requests=prepared['provider_requests'], guest_provider_requests=end['provider_requests']-start['provider_requests'],
         processes=[gen,restart], process_audit=network, worker_invocations=1))
    print(opts.report/'acceptance.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['baseline','accept','verify-guest'])
    parser.add_argument('--original-report',type=lambda x:Path(x).resolve())
    parser.add_argument('--match', type=int, required=True)
    for name in ('report','prepared-dir','dist','worker','bundle','pg-bin','trust','playwright'):
        parser.add_argument('--'+name,type=lambda x:Path(x).resolve(),required=True)
    parser.add_argument('--dependency', action='append', type=lambda x:Path(x).resolve(), default=[])
    run(parser.parse_args())
