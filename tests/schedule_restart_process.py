"""One real process serving the hosted factory through HTTPS ASGI test requests.

Upstream transports return test captures. The strict variant supplies a fixture
binding that must remain unused by schedule routes. Authentication, capture
validation, snapshot persistence and hosted composition use repository code.
"""
from copy import deepcopy
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'cloud_src'), str(ROOT / 'development/apps/replay-api/src'),
               str(ROOT / 'fyp/src'), str(ROOT / 'tests')]

from fastapi.testclient import TestClient

import cloud_app
from cloud_schedule import PostgresScheduleSnapshots
from conftest import LocalDatabase
from archive_flow_support import ARCHIVE_REPLAY_UTC, RetainedProvider, csv_from_payload, response_capture, set_replay_clock
from fyp_replay_api import source_archive, upcoming
from fyp_replay_api.admin_auth import COOKIE_NAME, hash_password
from fyp_replay_api.development_history_db import HistoryError, PreviewStore
from fyp_replay_api.provider_input import digest
from fyp_replay_api.strict_history import StrictFixtureSelection, StrictFixtureSource

REFRESHED_KICKOFF = '2026-11-20T12:30:00Z'
ORIGIN = 'https://schedule-restart-local.test'
HEADERS = {'Origin': ORIGIN, 'X-FYP-Admin': '1'}


class Clock:
    def __init__(self, database, instant):
        self.database = database
        self.instant = instant
        self.tick = 0.0
        set_replay_clock(database, instant)

    def now(self):
        return self.instant

    def monotonic(self):
        return self.tick

    def advance(self, duration):
        assert duration >= timedelta(0)
        self.tick += duration.total_seconds()
        self.instant += duration
        set_replay_clock(self.database, self.instant)


class UnavailableDatabase:
    def connect(self):
        raise HistoryError('HISTORY_DATABASE_UNAVAILABLE')


class OfflineProvider(RetainedProvider):
    def __init__(self, payload, *, allowed, clock):
        super().__init__(payload, clock=clock)
        self.allowed = allowed
        self.csv_calls = 0

    def fetch_season_capture(self, year=None):
        if not self.allowed:
            self.request_count += 1
            raise AssertionError('Restart GET must not acquire an upstream snapshot')
        return super().fetch_season_capture(year)


def build_app(database, state_directory, mode, match_id, strict):
    # The restored process opens the same database after the failed refresh,
    # while the accepted fixture is still in the upcoming window.
    start = ARCHIVE_REPLAY_UTC if mode == 'refresh' else ARCHIVE_REPLAY_UTC + timedelta(minutes=2)
    clock = Clock(database, start)
    packaged = json.loads((ROOT / 'development/.runtime/fr3-current-season/season-2502.json').read_bytes())
    payload = deepcopy(packaged['payload'])
    selected = next(match for match in payload['matches'] if match['id'] == match_id)
    selected['utcDate'] = REFRESHED_KICKOFF
    provider = OfflineProvider(payload, allowed=mode == 'refresh', clock=clock.now)
    aliases = upcoming.load_aliases()
    archived_client = source_archive.ArchivedSeasonClient

    def fetch_csv(year):
        provider.csv_calls += 1
        assert provider.allowed, 'Restart GET must not acquire an upstream CSV'
        return response_capture('football-data.co.uk', csv_from_payload(provider.payload, aliases), year, clock=clock.now)

    class OfflineArchivedClient(archived_client):
        def __init__(self, client, archive, clock, **options):
            super().__init__(client, archive, clock, csv_capture=fetch_csv, **options)

    source_archive.ArchivedSeasonClient = OfflineArchivedClient
    upcoming.FootballDataClient = lambda *args, **kwargs: provider
    upcoming.utc_now = clock.now
    hosted_database = UnavailableDatabase() if mode == 'outage' else database
    cloud_app.configured_store = lambda: PreviewStore(hosted_database)
    if strict:
        from fyp_replay_api import strict_release_config

        def forecast_evidence(_fixture):
            raise AssertionError('Schedule reads and refreshes must not use forecast evidence')

        if mode == 'outage':
            from fyp_replay_api.collected_history import CollectedHistorySource
            from fyp_replay_api.strict_season_archive import StrictSeasonArchives

            class OfflineCollectedSource(CollectedHistorySource):
                def __init__(self):
                    pass

                __call__ = staticmethod(forecast_evidence)

            # Simulate an installed bundle without depending on external release files.
            # Keep the real archive reader and let the database boundary fail.
            def archive_with_installed_bundle(self, strict, database, cache):
                self.database = database

            StrictSeasonArchives.__init__ = archive_with_installed_bundle
            forecast_evidence = OfflineCollectedSource()

        binding = StrictFixtureSelection(forecast_evidence, clock.now())
        strict_release_config.configured_strict_source = lambda: StrictFixtureSource({match_id: binding})
    password = secrets.token_urlsafe(24)
    os.environ.update(FYP_ADMIN_USERNAME='schedule-restart-admin',
        FYP_ADMIN_PASSWORD_HASH=hash_password(password), FYP_ADMIN_ORIGIN=ORIGIN,
        FYP_ADMIN_LOOPBACK_HTTP='0', FYP_CLOUD_STATE_DIR=str(state_directory))
    web_directory = state_directory.parent / 'static'
    web_directory.mkdir(exist_ok=True)
    (web_directory / 'index.html').write_text('<!doctype html><title>Schedule restart test</title>', encoding='utf-8')
    os.environ['FYP_CLOUD_WEB_DIST'] = str(web_directory)
    app = cloud_app.create_app()
    app.state.development_preview.monotonic = clock.monotonic
    return app, provider, clock, password, packaged


def capture_state(app, client, provider, match_id):
    response = client.get('/api/v1/upcoming-fixtures')
    assert response.status_code == 200, response.text
    service = app.state.upcoming_service
    entry = service.results._load(service.anchor)
    upcoming = response.json()
    selected = next(item for item in upcoming['items'] if item['provider_match_id'] == match_id)
    return dict(upcoming=upcoming, kickoff=selected['kickoff_at_utc'], entry=deepcopy(entry), provider_calls=provider.request_count,
        csv_calls=provider.csv_calls,
        local_cache_exists=(service.results.directory / 'season-2502.json').is_file())


def capture_outage(app, client, provider, match_id):
    listing = client.get('/api/v1/upcoming-fixtures')
    assert listing.status_code == 200, listing.text
    preparation = client.get(f'/api/v1/upcoming-fixtures/{match_id}/preparation')
    assert preparation.status_code == 200, preparation.text
    schedule = app.state.upcoming_service
    entry = schedule.results._load(schedule.anchor)
    fixture = next(item for item in entry['payload']['matches'] if item['id'] == match_id)
    public = client.get(f'/api/v1/saved-predictions/by-fixture/{match_id}', params={'kickoff': fixture['utcDate']})
    return dict(health=client.get('/healthz').json(), upcoming=listing.json(), preparation=preparation.json(),
                entry=entry, public_status=public.status_code, public_body=public.json(),
                provider_calls=provider.request_count, csv_calls=provider.csv_calls)


def main():
    config = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    database = LocalDatabase(**config['database'])
    state_directory = Path(config['state_directory'])
    assert not (state_directory / 'schedule/season-2502.json').exists()
    match_id = config['match_id']
    app, provider, clock, password, packaged = build_app(
        database, state_directory, config['mode'], match_id, config['strict'],
    )
    assert (app.state.development_preview.strict_preflight is not None) == config['strict']
    store = PostgresScheduleSnapshots(database)
    output = dict(pid=os.getpid(), mode=config['mode'], initial_state_directory_empty=True)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get('/').status_code == 200
        if config['mode'] == 'outage':
            output['outage'] = capture_outage(app, client, provider, match_id)
            assert output['outage']['entry'] == packaged
            Path(config['output']).write_text(json.dumps(output), encoding='utf-8')
            return
        initial = capture_state(app, client, provider, match_id)
        output['initial'] = initial
        assert initial['provider_calls'] == initial['csv_calls'] == 0
        if config['mode'] == 'refresh':
            # With no accepted row, startup uses the exact packaged payload and
            # acquisition time. It never labels the old capture as a new fetch.
            assert initial['entry']['payload'] == packaged['payload']
            assert initial['entry']['record']['fetched_at_utc'] == packaged['record']['fetched_at_utc']
            assert initial['kickoff'] != REFRESHED_KICKOFF
            login = client.post('/api/v1/auth/login', headers=HEADERS,
                json={'username': 'schedule-restart-admin', 'password': password})
            assert login.status_code == 200 and COOKIE_NAME in client.cookies
            assert 'Secure' in login.headers['set-cookie']
            url = f'/api/v1/admin/upcoming-fixtures/{match_id}/refresh'
            refreshed = client.post(url, headers=HEADERS, json={})
            assert refreshed.status_code == 200, refreshed.text
            assert refreshed.json()['state'] == 'refreshed', refreshed.text
            output['refresh_response'] = refreshed.json()
            accepted = capture_state(app, client, provider, match_id)
            assert accepted['kickoff'] == REFRESHED_KICKOFF
            assert accepted['provider_calls'] == accepted['csv_calls'] == 1
            assert datetime.fromisoformat(accepted['upcoming']['retrieved_at_utc']) > datetime.fromisoformat(
                initial['upcoming']['retrieved_at_utc'])
            assert len(accepted['entry']['source_captures']) == 2
            assert store.latest(2502, now=clock.now(), aliases=app.state.upcoming_service.aliases) == accepted['entry']
            output['accepted'] = accepted
            clock.advance(timedelta(seconds=61))
            finished = next(match for match in provider.payload['matches'] if match['status'] == 'FINISHED')
            finished['score']['fullTime']['home'] += 1
            home, away = (finished['score']['fullTime'][side] for side in ('home', 'away'))
            finished['score']['winner'] = 'HOME_TEAM' if home > away else 'AWAY_TEAM' if away > home else 'DRAW'
            failed = client.post(url, headers=HEADERS, json={})
            assert failed.status_code == 200, failed.text
            assert failed.json()['state'] == 'failed', failed.text
            assert failed.json()['reason_code'] == 'SOURCE_CONFLICT', failed.text
            output['failed_response'] = failed.json()
            after_failure = capture_state(app, client, provider, match_id)
            assert after_failure['entry'] == accepted['entry']
            assert store.latest(2502, now=clock.now(), aliases=app.state.upcoming_service.aliases) == accepted['entry']
            output['after_failure'] = after_failure
        else:
            assert provider.request_count == 0
            assert initial['kickoff'] == REFRESHED_KICKOFF
            clock.advance(timedelta(minutes=6))
            stale = capture_state(app, client, provider, match_id)
            assert stale['upcoming']['state'] == 'stale'
            assert stale['upcoming']['retrieved_at_utc'] == initial['upcoming']['retrieved_at_utc']
            assert datetime.fromisoformat(stale['upcoming']['checked_at_utc']) == (
                datetime.fromisoformat(initial['upcoming']['checked_at_utc']) + timedelta(minutes=6))
            assert stale['entry'] == initial['entry'] and provider.request_count == 0
            assert provider.csv_calls == 0
            output['expired'] = stale
    with database.connect() as connection:
        connection.execute('SET TRANSACTION READ ONLY')
        output['source_capture_count'] = connection.execute(
            'SELECT count(*) FROM fr3_preview.source_captures').fetchone()[0]
        output['accepted_snapshot_count'] = connection.execute(
            'SELECT count(*) FROM fr3_preview.accepted_schedule_snapshots').fetchone()[0]
        output['source_capture_digests'] = connection.execute(
            "SELECT document->>'response_sha256' FROM fr3_preview.source_captures WHERE source='football-data.org' ORDER BY ingested_at").fetchall()
    Path(config['output']).write_text(json.dumps(output, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(dict(pid=output['pid'], mode=output['mode'], status='passed')))


if __name__ == '__main__':
    main()
