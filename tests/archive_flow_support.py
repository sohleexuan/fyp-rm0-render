"""Retained source replay and synthetic numerical output for integration tests."""
import base64
from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path

import psycopg
from psycopg import sql

from fyp_replay_api.current_season import CurrentSeasonResults
from fyp_replay_api.development_history import HistoryService
from fyp_replay_api.development_history_db import PreviewStore
from fyp_replay_api.development_preview import ObservedSchedule, PreviewService
from fyp_replay_api.local_history import LocalHistoryReader, LocalHistorySettings
from fyp_replay_api.source_archive import ArchivedSeasonClient, PostgresSourceArchive
from fyp_replay_api.upcoming import UpcomingFixture, check_match_conditions, load_aliases, project, team

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_REPLAY_UTC = datetime(2026, 11, 19, 12, tzinfo=timezone.utc)


def now():
    return datetime.now(timezone.utc)


def set_replay_clock(database, instant):
    """Use one simulated UTC instant for both DB receipts and its pre-kickoff commit check."""
    assert instant.tzinfo == timezone.utc
    assert database.cluster_name.startswith('fyp-source-archive-test-')
    with psycopg.connect(host='127.0.0.1', port=database.port, dbname=database.name,
                         user='postgres', connect_timeout=5) as owner:
        assert owner.execute("SELECT current_database(), current_setting('cluster_name')").fetchone() == (
            database.name, database.cluster_name)
        owner.execute('CREATE SCHEMA IF NOT EXISTS replay_test_clock')
        owner.execute(sql.SQL('''CREATE OR REPLACE FUNCTION replay_test_clock.clock_timestamp()
            RETURNS timestamptz LANGUAGE SQL RETURN {}''').format(sql.Literal(instant)))
        owner.execute('GRANT USAGE ON SCHEMA replay_test_clock TO fyp_fr3_preview_app')
        for table, column in (('source_captures', 'ingested_at'), ('records', 'saved_at'),
                              ('accepted_schedule_snapshots', 'accepted_at')):
            owner.execute(sql.SQL('''ALTER TABLE fr3_preview.{} ALTER COLUMN {}
                SET DEFAULT replay_test_clock.clock_timestamp()''').format(sql.Identifier(table), sql.Identifier(column)))
        # Run the original deferred trigger, resolving only its clock to simulated UTC.
        owner.execute('''ALTER FUNCTION fr3_preview.pre_kickoff_commit()
            SET search_path TO replay_test_clock, pg_catalog''')


def response_capture(source, raw, year=2026, *, clock=now):
    observed = clock().isoformat()
    canonical_sha = None
    if source == 'football-data.org':
        canonical_sha = hashlib.sha256(json.dumps(json.loads(raw), sort_keys=True,
            separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    endpoint = ('https://api.football-data.org/v4/competitions/PL/matches?season=2026'
        if source == 'football-data.org' else 'https://football-data.co.uk/mmz4281/2627/E0.csv')
    return dict(schema_version='source-capture-v1', source=source, endpoint=endpoint,
        requested_season_year=year, request_started_at_utc=observed,
        response_received_at_utc=observed, http_status=200,
        response_headers={'content-type':'application/json' if canonical_sha else 'text/csv'},
        raw_base64=base64.b64encode(raw).decode(), raw_sha256=hashlib.sha256(raw).hexdigest(),
        response_sha256=canonical_sha, evidence_kind='retained_source_replay_for_test')


class RetainedProvider:
    halted = False

    def __init__(self, payload, *, clock=now):
        self.payload = payload
        self.clock = clock
        self.request_count = 0

    def fetch_season_capture(self, year=None):
        self.request_count += 1
        raw = json.dumps(self.payload, ensure_ascii=False, indent=3).encode() + b'\n'
        return response_capture('football-data.org', raw, clock=self.clock)


def csv_from_payload(payload, aliases):
    with (ROOT / 'development/apps/replay-api/config/team_aliases.csv').open(encoding='utf-8-sig') as stream:
        names = {row['team_id']: row['canonical_name'] for row in csv.DictReader(stream)}
    names['coventry_city'] = 'Coventry'
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(('Div', 'Date', 'Time', 'HomeTeam', 'AwayTeam', 'FTHG', 'FTAG'))
    for match in payload['matches']:
        if match['status'] != 'FINISHED':
            continue
        kickoff = datetime.fromisoformat(match['utcDate'].replace('Z', '+00:00'))
        home, away = (team(match[side], aliases).canonical_team_id for side in ('homeTeam', 'awayTeam'))
        writer.writerow(('E0', kickoff.strftime('%d/%m/%Y'), kickoff.strftime('%H:%M'),
            names[home], names[away], match['score']['fullTime']['home'], match['score']['fullTime']['away']))
    return stream.getvalue().encode()


def make_preview(database, directory, clock):
    payload = json.loads((ROOT / 'development/.runtime/fr3-current-season/season-2502.json').read_bytes())['payload']
    payload = deepcopy(payload)
    aliases = load_aliases()
    fixture_data = next(item for item in project(payload, aliases)[0] if item.provider_match_id == 560643)
    fixture = UpcomingFixture(**fixture_data.model_dump(), condition_checks=check_match_conditions(fixture_data, clock()))
    archive = PostgresSourceArchive(database, clock)
    provider = RetainedProvider(payload, clock=clock)
    client = ArchivedSeasonClient(provider, archive, clock, csv_capture=lambda year: response_capture(
        'football-data.co.uk', csv_from_payload(provider.payload, aliases), year, clock=clock))
    results = CurrentSeasonResults(client, directory / 'cache', clock, aliases=aliases, refresh_on_read=False)
    view = results.refresh(fixture)
    assert view.summary.state == 'available', view.summary
    reader = LocalHistoryReader(clock, LocalHistorySettings(
        ROOT / 'development/apps/replay-api/config/provider-history-base.csv',
        ROOT / 'fyp/data/processed/increment1-v1/configuration.json'),
        current_results=results, source_archive=archive)
    schedule = ObservedSchedule(results, fixture, clock)

    def synthetic_runner(evidence):
        tasks = {}
        for task, model in (('wdl', 'lr_wdl_C_raw'), ('ou', 'lr_ou_C_sigmoid'),
                            ('goals', 'poisson_goals_CS_raw')):
            tasks[task] = dict(status='computed', model_id=model,
                processing='sigmoid' if task == 'ou' else 'raw', output={'synthetic': True}, reason=None)
        return dict(evidence_kind='synthetic_test', completed_at_utc=clock().isoformat(), tasks=tasks)

    preview = PreviewService(schedule, reader, enabled=True, runner=synthetic_runner)
    preview.history_service = HistoryService(True, PreviewStore(database), preview, read_enabled=True)
    return preview, archive, client, fixture
