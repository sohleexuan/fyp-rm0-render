"""Verify import of signed season observations on a separately restored real PostgreSQL backup."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from accept_selected_fixture import AUDIT, ROOT, clean_environment, read, save, server
import replay_strict_forecast_history as pg
from fyp_replay_api.development_history_db import HistoryDatabase, protect
from fyp_replay_api.provider_input import digest

ROLES = ('season_fixtures','season_results_csv','historical_completions','coverage_gap')


def opts_for_workspace(workspace, report, match, dist):
    local = workspace.parent/'fyp-fr4-favourites-dev-20261016-01'
    early = workspace/'reports/strict-render-archive-20261120-01'
    previous = workspace/'reports/strict-local-prediction-browser-560643-20261119-02'
    return SimpleNamespace(report=report, match=match, dist=dist,
        bundle=early/'strict-forecast.tar.xz.b64',
        trust=workspace/'reports/strict-local-release-560642-20261119-01/strict-forecast.json',
        established=previous, capture=workspace/'reports/strict-third-fixture-20261125-01/cycle',
        worker=local/'.runtime/wdl-shap-20261023/runtime/Scripts/python.exe',
        playwright=local/'apps/replay-web/node_modules/playwright',
        dependency=[workspace/'.runtime/local-auth-proof-deps',local/'.nfr4/venv/Lib/site-packages',
                    local/'.runtime/wdl-shap-20261023/runtime/Lib/site-packages'],
        offline_schedule=False)


def initialize(opts):
    opts.report.mkdir(exist_ok=True)
    if (opts.report/'restore-config.json').exists():
        return
    source = read(opts.established/'local-postgres.json')
    original = Path(source['data_directory'])
    assert not (original/'postmaster.pid').exists()
    control = subprocess.check_output([str(Path(source['bin_directory'])/'pg_controldata.exe'),str(original)],
                                      text=True,encoding='utf-8',**pg.launch_options())
    assert 'Database cluster state:               shut down' in control
    assert not any((original/'pg_tblspc').iterdir()), 'Do not follow external tablespaces'
    runtime = ROOT/'development/.runtime'/('update-pg-'+uuid4().hex[:12])
    runtime.mkdir(parents=True)
    dest = runtime/'data'
    shutil.copytree(original,dest)
    assert not (original/'postmaster.pid').exists()
    assert control == subprocess.check_output([str(Path(source['bin_directory'])/'pg_controldata.exe'),str(original)],
                                      text=True,encoding='utf-8',**pg.launch_options())
    private = runtime/'private'
    private.mkdir()
    creds = private/'creds.dpapi'
    shutil.copyfile(source['secret_file'],creds)
    cfg = {key:source[key] for key in ('user','database','host','bin_directory')}
    cfg.update(data_directory=str(dest),secret_file=str(creds),cluster_name='fyp-fr3-preview-update-'+uuid4().hex[:12],port=pg.port())
    save(runtime/'history-config.json',cfg)
    save(opts.report/'restore-config.json',dict(path=str(runtime/'history-config.json'),
         source_config=source['configuration_path'],source_data_directory=str(original),source_was_cleanly_stopped=True,
         source_control_sha256=hashlib.sha256((original/'global/pg_control').read_bytes()).hexdigest(),
         original_history_response_sha256=hashlib.sha256((opts.established/'history-browser.json').read_bytes()).hexdigest()))
    (opts.report/'audit').mkdir()
    (opts.report/'audit/sitecustomize.py').write_text(AUDIT,encoding='utf-8')
    with ZipFile(opts.report/'signed-collection.zip','x',ZIP_DEFLATED) as out:
        for role in ROLES:
            for name in ('capture.json','proof.json','response.raw'):
                file = opts.capture/'captures'/role/name
                out.write(file,file.relative_to(opts.capture).as_posix())


def schema(cfg):
    import psycopg
    secrets = json.loads(protect(Path(cfg['secret_file']).read_bytes(),decrypt=True))
    with psycopg.connect(dbname=cfg['database'],user='postgres',password=secrets['owner'],host='127.0.0.1',
                         port=cfg['port'],sslmode='disable',autocommit=True,connect_timeout=3) as owner:
        assert owner.execute("SELECT current_setting('cluster_name')").fetchone()[0] == cfg['cluster_name']
        for name in ('init.sql','source_archive.sql','accepted_schedule.sql'):
            owner.execute((ROOT/'cloud_src'/name).read_text(encoding='utf-8'))


def inspect_original(opts):
    cfg = read(Path(read(opts.report/'restore-config.json')['path']))
    db = HistoryDatabase.load(Path(read(opts.report/'restore-config.json')['path']))
    with pg.postgres_running(cfg):
        rows = pg.records(db)
    archived = read(opts.established/'history-browser.json')['body']
    row, = [r for r in rows if r['record_id']==archived['record_id']]
    assert all(row[k]==archived[k] for k in ('record_id','provider_match_id','execution_id','content_sha256','document'))
    assert digest(row['document']) == row['content_sha256']
    original = read(opts.established/'generate-browser.json')['output']
    assert all(original['save_receipt'][k]==row[k] for k in ('record_id','provider_match_id','execution_id','content_sha256'))
    assert original['tasks']==row['document']['preview']['tasks']
    save(opts.report/'historical-database-proof.json',dict(snapshot=row['document']['local_strict_prediction']['feature_snapshot_sha256'],
         input_cutoff_utc=original['input_cutoff_utc'], records_in_backup=len(rows),
         current_database_readback=row, original_response_sha256=hashlib.sha256((opts.established/'generate-browser.json').read_bytes()).hexdigest()))


def browser(opts,origin,phase,password,old):
    from accept_selected_fixture import browser as drive
    use_old = phase in ('guest','grant')
    browser_opts = SimpleNamespace(**vars(opts))
    browser_opts.match = old['provider_match_id'] if use_old else opts.match
    browser_opts.original_report = opts.report if phase=='guest' else None
    return drive(browser_opts,origin,phase,password,old['record_id'])


def evidence_history(opts, manifest, prepared, original):
    from collections import Counter
    from epl_prediction.features import build_feature_snapshot
    from epl_prediction.serialization import content_sha256
    from fyp_replay_api.fixture_archive_preparation import restore_archive_fixture
    from fyp_replay_api.strict_release_config import load_strict_source
    from fyp_replay_api.upcoming import UpcomingFixture, load_aliases, project
    transport=read(opts.trust)['transport']
    strict=load_strict_source(manifest, public_key=transport['public_key'],ca_bundle=transport['ca_bundle'],require_external_transport=True)
    earlier=strict.selections[original['provider_match_id']]
    old_fixture,= [f for f in project(earlier.source.season_payload(),load_aliases())[0] if f.provider_match_id==original['provider_match_id']]
    earlier_evidence=earlier.source(old_fixture)
    old_snap=build_feature_snapshot(earlier_evidence.fixture,earlier_evidence.history,as_of_utc=earlier.cutoff_utc)
    old_ref=original['document']['local_strict_prediction']
    assert content_sha256(old_snap)==old_ref['feature_snapshot_sha256']
    assert earlier.cutoff_utc==datetime.fromisoformat(old_ref['input_cutoff_utc'])
    fixture=UpcomingFixture.model_validate_json(json.dumps(prepared['fixture']))
    receipt_file,=[f for f in opts.prepared_dir.rglob('inputs/receipt.json') if read(f)['fixture']['provider_match_id']==opts.match]
    selection=restore_archive_fixture(strict,fixture,receipt_file.parent)
    evidence=selection.source(fixture)
    snapshot=build_feature_snapshot(evidence.fixture,evidence.history,as_of_utc=selection.cutoff_utc)
    assert content_sha256(snapshot)==prepared['strict_snapshot']['feature_snapshot_sha256']
    def ids(refs,scores):
        mapping={r.match_id:r.provider_match_id for r in scores.matches}
        return Counter(mapping[r.entity_id] for r in refs if r.group=='result')
    old_ids=ids(old_snap.selected_revisions,earlier.source.scores(old_fixture))
    new_ids=ids(snapshot.selected_revisions,selection.source.scores(fixture))
    assert len(old_ids)==100 and len(new_ids)==110
    assert all(n==1 for n in list(old_ids.values())+list(new_ids.values()))
    assert set(old_ids)<=set(new_ids)
    added=sorted(set(new_ids)-set(old_ids))
    receipt=read(receipt_file)
    assert sorted(new_ids)==receipt['selected_provider_match_ids']
    records={m.match_id:m for m in evidence.history.matches}
    identity={s.provider_match_id:s.match_id for s in selection.source.scores(fixture).matches}
    rows=[]
    for number in added:
        result_ref,=[r for r in snapshot.selected_revisions if r.group=='result' and r.entity_id==identity[number]]
        row=records[result_ref.entity_id]
        revisions=[r for r in row.results if r.revision==result_ref.revision]
        result,=revisions
        rows.append(dict(provider_match_id=number, entity_id=result_ref.entity_id,selected_count=new_ids[number],
                         revision=result_ref.revision, recorded_completion_utc=result.completed_at_utc.isoformat(),
                         observed_utc=result.observation.first_observed_at.isoformat(),
                         ingested_utc=result.observation.ingested_at.isoformat()))
        assert result.completed_at_utc<=result.observation.first_observed_at<=result.observation.ingested_at<=selection.cutoff_utc<fixture.kickoff_at_utc
    return dict(original_count=len(old_ids),original_snapshot_sha256=content_sha256(old_snap),old_record_id=original['record_id'],
                old_cutoff_utc=earlier.cutoff_utc.isoformat(),updated_count=len(new_ids),added=rows,selected=sorted(new_ids),
                cutoff_utc=selection.cutoff_utc.isoformat(),kickoff_utc=fixture.kickoff_at_utc.isoformat(),
                feature_snapshot_sha256=content_sha256(snapshot),collection_receipt=receipt)


def run(opts):
    import base64
    cfg_file=Path(read(opts.report/'restore-config.json')['path'])
    cfg=read(cfg_file)
    db=HistoryDatabase.load(cfg_file)
    old=read(opts.report/'historical-database-proof.json')['current_database_readback']
    password=json.loads(protect(db.secret_file.read_bytes(),decrypt=True))['admin']
    sha=hashlib.sha256(base64.b64decode(opts.bundle.read_bytes().strip(),validate=True)).hexdigest()
    assert sha==read(opts.bundle.parent/'bundle-report.json')['sha256']
    if not (opts.report/'generation-response.json').exists():
        save(opts.report/'generation-response.json',read(opts.established/'generate-browser.json')['output'])
    with pg.postgres_running(cfg):
        schema(cfg)
        rows=pg.records(db)
        assert old in rows
        with db.connect() as con:
            assert con.execute('SELECT count(*) FROM fr3_preview.strict_season_archives').fetchone()[0]==0
        opts.prepared_dir=Path(tempfile.mkdtemp(prefix='cfb-'))
        opts.collection_dir=Path(tempfile.mkdtemp(prefix='csb-'))
        assert not any(opts.prepared_dir.iterdir())
        with server(opts,cfg_file,password,sha,'before-update') as (origin,manifest,first):
            baseline=browser(opts,origin,'archive-initial',password,old)
            updated=browser(opts,origin,'archive-import',password,old)
            grant=browser(opts,origin,'grant',password,old)
            assert grant['content_sha256']==old['content_sha256']
            first['prepared_cache']=str(opts.prepared_dir)
            first['collection_cache']=str(opts.collection_dir)
        assert rows==pg.records(db)
    with pg.postgres_running(cfg):
        opts.prepared_dir=Path(tempfile.mkdtemp(prefix='cfa-'))
        opts.collection_dir=Path(tempfile.mkdtemp(prefix='csa-'))
        assert not any(opts.prepared_dir.iterdir())
        with server(opts,cfg_file,password,sha,'empty-restart') as (origin,manifest,restarted):
            restored=browser(opts,origin,'archive-restored',password,old)
            assert restored['status']['archive_sha256']==updated['accepted']['archive_sha256']
            assert restored['prepared']['strict_snapshot']==updated['prepared']['strict_snapshot']
            begin=browser(opts,origin,'stats-before-guest',password,old)
            guest=browser(opts,origin,'guest',password,old)
            end=browser(opts,origin,'stats-after-guest',password,old)
            assert guest['record_id']==old['record_id'] and guest['content_sha256']==old['content_sha256']
            assert end['provider_requests']==begin['provider_requests']
            restarted['prepared_cache']=str(opts.prepared_dir)
            restarted['collection_cache']=str(opts.collection_dir)
        assert rows==pg.records(db)
        with db.connect() as con:
            counts={table:con.execute('SELECT count(*) FROM fr3_preview.'+table).fetchone()[0]
                    for table in ('strict_season_archives','strict_prepared_fixtures')}
        assert counts=={'strict_season_archives':1,'strict_prepared_fixtures':1}
    assert first['pid']!=restarted['pid'] and first['bundle_sha256']==restarted['bundle_sha256']==sha
    assert first['state_directory']!=restarted['state_directory'] and first['prepared_cache']!=restarted['prepared_cache']
    assert all(not f.read_text() for f in opts.report.glob('*-network.jsonl'))
    proof=evidence_history(opts,manifest,restored['prepared'],old)
    save(opts.report/'cutoff-history.json',proof)
    save(opts.report/'acceptance.json',dict(bundle_sha256=sha,before=baseline['status'],imported=updated['accepted'],
        restored=restored['status'],new_fixture_id=opts.match, new_preparation=restored['prepared']['strict_snapshot'],
        old_record_id=old['record_id'], old_content_sha256=old['content_sha256'],old_snapshot_sha256=proof['original_snapshot_sha256'],
        exactly_preserved_all_prior_records=len(rows),extra_ids=[s['provider_match_id'] for s in proof['added']],
        admin_prepare_provider_requests=updated['after']['provider_requests']-updated['before']['provider_requests'],
        guest_provider_requests=end['provider_requests']-begin['provider_requests'],verified_guest_scalars=7,
        postgres_counts=counts, cold_restart=True, same_bundle=True, model_workers=0, new_predictions=0,
        cold_processes=[first,restarted]))


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode',choices=['initialize','run'])
    cli.add_argument('--workspace',type=Path,required=True)
    cli.add_argument('--report',type=Path,required=True)
    cli.add_argument('--match',type=int,required=True)
    cli.add_argument('--dist',type=Path)
    args=cli.parse_args()
    opts=opts_for_workspace(args.workspace.resolve(), args.report.resolve(), args.match, args.dist)
    initialize(opts)
    if args.mode=='initialize' and not (opts.report/'historical-database-proof.json').exists():
        inspect_original(opts)
    if args.mode=='run':
        run(opts)
