"""Route checks using a fictional league and a server-injected evidence source."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient
import pytest

from epl_prediction.contracts import (
    CoverageRevision,
    FixtureRevision,
    FixtureTimeline,
    HistoricalMatch,
    HistorySnapshot,
    Observation,
    ResultRevision,
    ShotsRevision,
    match_identity,
)
from fyp_replay_api.strict_history import StrictHistoryEvidence
from fyp_replay_api.upcoming import (
    FixtureData,
    Team,
    UpcomingFixture,
    UpcomingResponse,
    check_match_conditions,
)
from fyp_replay_api.upcoming_main import create_app


SEASON = '2026/27'
MATCH_ID = 9001
HOME = 'synthetic_a'
AWAY = 'synthetic_b'
KICKOFF = datetime(2027, 1, 20, 19, tzinfo=timezone.utc)
CHECK_AT = KICKOFF - timedelta(days=1)
FIXTURE_URL = f'/api/v1/upcoming-fixtures/{MATCH_ID}'


def observation(source, receipt, observed_at):
    return Observation(f'synthetic-{source}', f'synthetic-{receipt}',
                       observed_at, observed_at + timedelta(minutes=1))


@pytest.fixture
def strict_evidence():
    teams = {name: f'synthetic_{name}' for name in 'abcdef'}
    # A complete synthetic round robin before the A–B return fixture. Both
    # target teams have five matches and three in their upcoming venue role.
    rounds = (
        ('af', 'eb', 'cd'),
        ('ea', 'fd', 'bc'),
        ('ad', 'ec', 'fb'),
        ('ac', 'db', 'ef'),
        ('ba', 'cf', 'de'),
    )
    matches = []
    for round_number, pairings in enumerate(rounds):
        completed = datetime(2027, 1, 1 + 3 * round_number, 18, tzinfo=timezone.utc)
        for pairing in pairings:
            home, away = (teams[name] for name in pairing)
            result = ResultRevision(1, completed.date(), completed, 2, 1,
                observation('results', f'final-{pairing}', completed + timedelta(minutes=1)))
            shots = ShotsRevision(1, 12, 10, 5, 4,
                observation('shots', f'shots-{pairing}', completed + timedelta(minutes=2)))
            matches.append(HistoricalMatch(match_identity(SEASON, home, away), SEASON,
                                           home, away, (result,), (shots,)))

    coverage = CoverageRevision(1, SEASON, KICKOFF.date(),
        tuple(match.match_id for match in matches), True,
        observation('coverage', 'round-robin-inventory', CHECK_AT - timedelta(hours=1)))
    history = HistorySnapshot('synthetic-history-v1', tuple(teams.values()), tuple(matches), (coverage,))
    fixture = FixtureRevision(match_identity(SEASON, HOME, AWAY), 1, SEASON, HOME, AWAY,
        KICKOFF.date(), KICKOFF, 'scheduled', 'UTC', True, 'synthetic-source-utc',
        observation('schedule', 'scheduled-fixture', CHECK_AT - timedelta(hours=2)))
    timeline = FixtureTimeline(fixture.fixture_id, (fixture,))
    return StrictHistoryEvidence(timeline, history, 'synthetic-configuration-v1', 'synthetic_test')


class CachedSchedule:
    provider = None

    def __init__(self, now):
        self.now = now
        self.listed_at = min(now, KICKOFF - timedelta(seconds=1))
        fixture = FixtureData(provider_match_id=MATCH_ID, season_id=1,
            competition_name='Synthetic Premier League', season_start_date=date(2026, 8, 1),
            season_end_date=date(2027, 5, 31), season_label=SEASON, status='TIMED',
            provider_utc_date=KICKOFF, kickoff_at_utc=KICKOFF, provider_updated_at_utc=None,
            home_team=Team(provider_id=1, name='Synthetic A', short_name=None,
                canonical_team_id=HOME, mapping_status='mapped', provider_updated_at_utc=None),
            away_team=Team(provider_id=2, name='Synthetic B', short_name=None,
                canonical_team_id=AWAY, mapping_status='mapped', provider_updated_at_utc=None),
            matchday=6)
        # A recently listed fixture could reach preparation at kickoff. The gate
        # must check its own server time even when the prior listing passed.
        self.fixture = UpcomingFixture(**fixture.model_dump(),
                                      condition_checks=check_match_conditions(fixture, self.listed_at))

    def clock(self):
        return self.now

    def cached_fixtures(self):
        return UpcomingResponse(state='available', issue=None, retrieved_at_utc=self.listed_at,
            checked_at_utc=self.listed_at, next_refresh_at_utc=self.listed_at + timedelta(minutes=5),
            window_start_date=self.listed_at.date(), window_end_date_exclusive=self.listed_at.date() + timedelta(days=14),
            cached=True, warnings=[], items=[self.fixture])


def client_for(source, *, now=CHECK_AT):
    return TestClient(create_app(CachedSchedule(now), strict_history_source=source))


def preparation(client):
    response = client.get(f'{FIXTURE_URL}/preparation')
    assert response.status_code == 200
    return response.json()


def assert_snapshot_blocked(body, reason):
    assert body['snapshot_checks_passed'] is False
    assert body['predictions_available'] is False
    assert body['status'] == 'blocked'
    assert body['checks']['snapshot'] == {'status': 'blocked', 'reason_code': reason}


def test_server_selected_cutoff_still_uses_wall_clock_for_admission(strict_evidence):
    cutoff = CHECK_AT - timedelta(minutes=10)
    for now, as_of, reason in (
            (CHECK_AT, cutoff, None),
            (CHECK_AT, CHECK_AT + timedelta(minutes=1), 'INPUT_CUTOFF_AFTER_CHECK'),
            (KICKOFF, cutoff, 'FIXTURE_NOT_PREDICTABLE')):
        app = create_app(CachedSchedule(now), strict_history_source=lambda _: strict_evidence,
                         strict_input_cutoff_utc=as_of)
        with TestClient(app) as client:
            body = preparation(client)
        if reason:
            assert_snapshot_blocked(body, reason)
        else:
            assert body['snapshot_checks_passed']
            declaration = app.state.preparation_service.evidence_reader.read(app.state.upcoming_service.fixture).declaration
            assert declaration.snapshot.information_cutoff_utc == cutoff
            assert declaration.retrieved_at_utc == declaration.built_at_utc == now


def test_preparation_validates_a_complete_strict_snapshot_without_dispatch(strict_evidence):
    def source(fixture):
        assert fixture.provider_match_id == MATCH_ID
        return strict_evidence

    with client_for(source) as client:
        body = preparation(client)
        inference = client.post(f'{FIXTURE_URL}/inference')

    assert body['evidence_mode'] == 'synthetic_test'
    assert body['snapshot_checks_passed'] is True
    assert body['predictions_available'] is False
    assert body['inference_boundary'] == 'disabled'
    for name in ('snapshot', 'fixture_link', 'contract', 'fixture_association',
                 'configuration_association', 'input_availability', 'time_order',
                 'retrieval_time', 'core_features'):
        assert body['checks'][name]['status'] == 'passed', name
    assert inference.status_code == 503
    assert inference.json()['predictions_available'] is False
    assert all(task['output'] is None for task in inference.json()['tasks'].values())


def test_preparation_rejects_missing_coverage(strict_evidence):
    evidence = replace(strict_evidence, history=replace(strict_evidence.history, coverage=()))
    with client_for(lambda _: evidence) as client:
        body = preparation(client)
    assert_snapshot_blocked(body, 'CORE_HISTORY_INCOMPLETE')


def test_preparation_rejects_a_missing_result_listed_in_coverage(strict_evidence):
    history = strict_evidence.history
    first, *remaining = history.matches
    matches = (replace(first, results=()), *remaining)
    evidence = replace(strict_evidence, history=replace(history, matches=matches))
    with client_for(lambda _: evidence) as client:
        body = preparation(client)
    assert_snapshot_blocked(body, 'CORE_HISTORY_INCOMPLETE')


def test_preparation_rejects_a_result_receipt_available_only_after_cutoff(strict_evidence):
    history = strict_evidence.history
    first, *remaining = history.matches
    late = observation('results', 'late-final', CHECK_AT + timedelta(seconds=1))
    result = replace(first.results[0], observation=late)
    matches = (replace(first, results=(result,)), *remaining)
    evidence = replace(strict_evidence, history=replace(history, matches=matches))
    with client_for(lambda _: evidence) as client:
        body = preparation(client)
    assert_snapshot_blocked(body, 'CORE_HISTORY_INCOMPLETE')


@pytest.mark.parametrize('missing_field', ('observation', 'completed_at_utc'))
def test_preparation_rejects_a_result_without_required_source_facts(strict_evidence, missing_field):
    def source(_):
        # The strict result constructor refuses missing facts during source
        # normalization. That failure must not pass route validation.
        result = strict_evidence.history.matches[0].results[0]
        return replace(result, **{missing_field: None})

    with client_for(source) as client:
        body = preparation(client)
    assert_snapshot_blocked(body, 'STRICT_HISTORY_EVIDENCE_INVALID')


def test_preparation_reports_missing_strict_source_data():
    with client_for(lambda _: None) as client:
        body = preparation(client)
    assert_snapshot_blocked(body, 'STRICT_HISTORY_EVIDENCE_MISSING')


def test_preparation_rejects_synthetic_evidence_in_prospective_mode(strict_evidence):
    evidence = replace(strict_evidence, evidence_mode='prospective_unverified')
    with client_for(lambda _: evidence) as client:
        body = preparation(client)
    assert_snapshot_blocked(body, 'EVIDENCE_MODE_MISMATCH')


@pytest.mark.parametrize('now', (KICKOFF, KICKOFF + timedelta(seconds=1)), ids=('kickoff', 'after-kickoff'))
def test_preparation_rechecks_kickoff(strict_evidence, now):
    with client_for(lambda _: strict_evidence, now=now) as client:
        body = preparation(client)
    assert_snapshot_blocked(body, 'FIXTURE_NOT_PREDICTABLE')
    assert body['match_conditions']['kickoff']['reason_code'] == 'KICKOFF_NOT_FUTURE'


def test_preparation_blocks_at_kickoff_after_a_valid_snapshot_build(strict_evidence):
    schedule = CachedSchedule(CHECK_AT)
    measured_times = iter((CHECK_AT, CHECK_AT, CHECK_AT, KICKOFF))
    schedule.clock = lambda: next(measured_times)
    with TestClient(create_app(schedule, strict_history_source=lambda _: strict_evidence)) as client:
        body = preparation(client)
    assert body['checks']['contract']['status'] == 'passed'
    assert body['checks']['time_order'] == {'status': 'blocked', 'reason_code': 'KICKOFF_NOT_FUTURE'}
    assert body['snapshot_checks_passed'] is False
    assert body['predictions_available'] is False
    assert body['status'] == 'blocked'


def test_preparation_rechecks_kickoff_after_reading_model_files(strict_evidence):
    from types import SimpleNamespace

    schedule = CachedSchedule(CHECK_AT)
    app = create_app(schedule, strict_history_source=lambda _: strict_evidence)

    def inspect_before_kickoff(declaration):
        assert declaration.snapshot.fixture.kickoff_at_utc == KICKOFF
        schedule.now = KICKOFF
        return SimpleNamespace(status='passed', reason_code='MODEL_COMPATIBLE', model_tasks={})

    app.state.preparation_service.model_check = inspect_before_kickoff
    with TestClient(app) as client:
        body = preparation(client)
    assert body['snapshot_checks_passed'] is False
    assert body['checks']['time_order']['reason_code'] == 'KICKOFF_NOT_FUTURE'
    assert body['checks']['model']['status'] == 'unknown'
    assert body['model_tasks'] == {}


def test_local_development_factory_routes_strict_input(strict_evidence, monkeypatch):
    from fyp_replay_api import development_main
    from fyp_replay_api.admin_auth import AdminSettings, hash_password
    from fyp_replay_api import model_application

    schedule = CachedSchedule(CHECK_AT)
    schedule.anchor = schedule.fixture
    monkeypatch.setattr(development_main, 'ObservedSchedule', lambda *_: schedule)
    monkeypatch.setattr(model_application, 'configured_application', lambda: None)
    settings = AdminSettings('synthetic-admin', hash_password('synthetic-password'),
                             'http://127.0.0.1:5173', loopback_http=True)
    app = development_main.create_app(settings, enabled=False, history_read_enabled=False,
        results=object(), anchor=schedule.anchor, clock=schedule.clock,
        strict_history_source=lambda _: strict_evidence)

    with TestClient(app) as client:
        body = preparation(client)
        inference = client.post(f'{FIXTURE_URL}/inference')

    assert body['snapshot_checks_passed'] is True
    assert body['evidence_mode'] == 'synthetic_test'
    assert body['prepared_input'] is None
    assert inference.status_code == 503
