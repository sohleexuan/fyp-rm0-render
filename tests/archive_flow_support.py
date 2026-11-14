"""Retained source replay and synthetic numerical output for integration tests."""
import base64
from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path

from fyp_replay_api.current_season import CurrentSeasonResults
from fyp_replay_api.development_history import HistoryService
from fyp_replay_api.development_history_db import PreviewStore
from fyp_replay_api.development_preview import ObservedSchedule, PreviewService
from fyp_replay_api.local_history import LocalHistoryReader, LocalHistorySettings
from fyp_replay_api.source_archive import ArchivedSeasonClient, PostgresSourceArchive
from fyp_replay_api.upcoming import UpcomingFixture, check_match_conditions, load_aliases, project, team

ROOT = Path(__file__).resolve().parents[1]


def now():
    return datetime.now(timezone.utc)


def response_capture(source, raw, year=2026):
    observed = now().isoformat()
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

    def __init__(self, payload):
        self.payload = payload
        self.request_count = 0

    def fetch_season_capture(self, year=None):
        self.request_count += 1
        raw = json.dumps(self.payload, ensure_ascii=False, indent=3).encode() + b'\n'
        return response_capture('football-data.org', raw)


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


def make_preview(database, directory):
    payload = json.loads((ROOT / 'development/.runtime/fr3-current-season/season-2502.json').read_bytes())['payload']
    payload = deepcopy(payload)
    aliases = load_aliases()
    fixture_data = next(item for item in project(payload, aliases)[0] if item.provider_match_id == 560643)
    fixture = UpcomingFixture(**fixture_data.model_dump(), condition_checks=check_match_conditions(fixture_data, now()))
    archive = PostgresSourceArchive(database)
    provider = RetainedProvider(payload)
    client = ArchivedSeasonClient(provider, archive,
        csv_capture=lambda year: response_capture('football-data.co.uk', csv_from_payload(provider.payload, aliases), year))
    results = CurrentSeasonResults(client, directory / 'cache', now, aliases=aliases, refresh_on_read=False)
    view = results.refresh(fixture)
    assert view.summary.state == 'available', view.summary
    reader = LocalHistoryReader(now, LocalHistorySettings(
        ROOT / 'development/apps/replay-api/config/provider-history-base.csv',
        ROOT / 'fyp/data/processed/increment1-v1/configuration.json'),
        current_results=results, source_archive=archive)
    schedule = ObservedSchedule(results, fixture, now)

    def synthetic_runner(evidence):
        tasks = {}
        for task, model in (('wdl', 'lr_wdl_C_raw'), ('ou', 'lr_ou_C_sigmoid'),
                            ('goals', 'poisson_goals_CS_raw')):
            tasks[task] = dict(status='computed', model_id=model,
                processing='sigmoid' if task == 'ou' else 'raw', output={'synthetic': True}, reason=None)
        return dict(evidence_kind='synthetic_test', completed_at_utc=now().isoformat(), tasks=tasks)

    preview = PreviewService(schedule, reader, enabled=True, runner=synthetic_runner)
    preview.history_service = HistoryService(True, PreviewStore(database), preview, read_enabled=True)
    return preview, archive, client, fixture
