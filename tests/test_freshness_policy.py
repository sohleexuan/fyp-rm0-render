"""Exercise publication and cutoff replay with a synthetic two-match inventory."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import sqlite3

import pytest

from epl_prediction.contracts import match_identity
from fyp_replay_api.freshness import ACCEPTED_REVISION_RULE
from fyp_replay_api.freshness_policy import DATABASE, POLICY_VERSION, activate_policy, review_policy
from fyp_replay_api.source_archive import SourceArchiveError


@pytest.fixture
def cycle(tmp_path):
    kickoff = datetime.now(timezone.utc) + timedelta(hours=1)
    fixture = SimpleNamespace(provider='synthetic', competition_id=1, season_id=2, season_label='2026/27',
                              provider_match_id=3, home_team=SimpleNamespace(canonical_team_id='synthetic_home'),
                              away_team=SimpleNamespace(canonical_team_id='synthetic_away'), kickoff_at_utc=kickoff)
    ids = {42: 'synthetic-history-b', 41: 'synthetic-history-a'}
    declaration, receipt = activate_policy(tmp_path, fixture, ids)
    effective = datetime.fromisoformat(receipt['effective_from_utc'])
    snapshot = SimpleNamespace(
        fixture_id=match_identity('2026/27', 'synthetic_home', 'synthetic_away'),
        fixture=SimpleNamespace(kickoff_at_utc=kickoff), history_date_exclusive=kickoff.date(),
        selected_revisions=tuple(SimpleNamespace(group='result', entity_id=entity) for entity in ids.values()),
        information_cutoff_utc=effective)
    return tmp_path, fixture, snapshot, ids, declaration, receipt


@pytest.mark.parametrize('instant, reason', [
    ('before', 'not_yet_effective'), ('effective', 'applies'), ('just_before_kickoff', 'applies'),
    ('kickoff', 'expired'), ('after_kickoff', 'expired'),
])
def test_rule_matches_published_half_open_interval(cycle, instant, reason):
    path, fixture, snapshot, ids, _, receipt = cycle
    effective, kickoff = snapshot.information_cutoff_utc, fixture.kickoff_at_utc
    tick = timedelta(microseconds=1)
    snapshot.information_cutoff_utc = {'before': effective - tick, 'effective': effective,
                                      'just_before_kickoff': kickoff - tick,
                                      'kickoff': kickoff, 'after_kickoff': kickoff + tick}[instant]
    result = review_policy(path, fixture, snapshot, ids)
    assert result.reason == reason
    assert result.rule == (ACCEPTED_REVISION_RULE if reason == 'applies' else None)
    assert result.version == POLICY_VERSION and result.policy_sha256 == receipt['policy_sha256']


@pytest.mark.parametrize('field', ['ids', 'snapshot_history', 'target', 'snapshot_fixture', 'reschedule'])
def test_rule_cannot_be_transferred_outside_published_scope(cycle, field):
    path, fixture, snapshot, ids, _, _ = cycle
    if field == 'ids':
        ids[41], ids[42] = ids[42], ids[41]
    elif field == 'snapshot_history':
        snapshot.selected_revisions = snapshot.selected_revisions[:1]
    elif field == 'target':
        fixture.provider_match_id += 1
    elif field == 'snapshot_fixture':
        snapshot.fixture_id = 'another-fixture'
    else:
        fixture.kickoff_at_utc += timedelta(hours=1)
    result = review_policy(path, fixture, snapshot, ids)
    assert result.rule is None and result.reason == 'out_of_scope'


def test_activation_retries_keep_the_first_receipt(cycle):
    path, fixture, _, ids, declaration, receipt = cycle
    assert activate_policy(path, fixture, dict(reversed(list(ids.items())))) == (declaration, receipt)
    with pytest.raises(SourceArchiveError, match='FRESHNESS_POLICY_ALREADY_BOUND'):
        activate_policy(path, fixture, {**ids, 43: 'synthetic-history-c'})


def test_missing_or_corrupt_policy_is_unknown(cycle):
    path, fixture, snapshot, ids, _, _ = cycle
    missing = path / 'synthetic-missing'
    assert review_policy(missing, fixture, snapshot, ids).reason == 'record_unavailable'
    assert not missing.exists()
    with closing(sqlite3.connect(path / DATABASE)) as db, db:
        db.execute("UPDATE activation SET sha256 = 'invalid' WHERE id = 1")
    decision = review_policy(path, fixture, snapshot, ids)
    assert decision.rule is None and decision.reason == 'invalid_record'
