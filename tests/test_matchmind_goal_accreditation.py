"""The published player rankings respect a final scorer and assist ruling."""

from copy import deepcopy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import matchmind_player_snapshot as player_snapshot


MATCH = '26-27-prem-leeds-united-vs-newcastle-united'
FIXTURE = {'id': 40, 'kickoff_time': '2026-09-14T19:00:00Z'}
PLAYERS = {'346': 'Dominic Calvert-Lewin', '330': 'Jayden Bogle', '332': 'James Justin'}


class Source:
    season = '2026/27'

    def __init__(self, corrected):
        self.corrected = corrected
        self.official_fixtures = {MATCH: FIXTURE}

    def csv(self, week, name):
        assert (week, name) == (4, 'playermatchstats')
        assists = ('0', '0', '1') if self.corrected else ('1', '0', '0')
        return [dict(match_id=MATCH, player_id=player, assists=value) for player, value in zip(PLAYERS, assists)]

    def fpl_event(self, week):
        assert week == 4
        goals = (2, 0, 0) if self.corrected else (1, 1, 0)
        return {'elements': [
            {'id': int(player), 'explain': [{'fixture': 40, 'stats': [{'identifier': 'goals_scored', 'value': goals_scored}]}]}
            for player, goals_scored in zip(PLAYERS, goals)
        ]}


@pytest.mark.parametrize('upstream_fixed', [False, True])
def test_goal_ruling_is_applied_once_and_preserves_derived_stats(upstream_fixed):
    before = ((8, 1), (1, 0), (1, 1)) if upstream_fixed else ((7, 2), (2, 0), (1, 0))
    snapshot = {'matchweek': 15, 'players': [
        dict(name=name, club='leeds', stats=dict(goals=goals, assists=assists, combined=goals+assists,
             minutes=1200, frequency=1200/goals, xg=3))
        for name, (goals, assists) in zip(PLAYERS.values(), before)
    ]}
    apply = player_snapshot.apply_goal_accreditations
    result = apply(deepcopy(snapshot), Source(upstream_fixed))
    expected = [(8, 1, 9), (1, 0, 1), (1, 1, 2)]
    assert [(p['stats']['goals'], p['stats']['assists'], p['stats']['combined']) for p in result['players']] == expected
    assert [p['stats']['frequency'] for p in result['players']] == [150, 1200, 1200]
    assert result['goal_accreditations'] == ['4720022']
    assert apply(deepcopy(result), Source(upstream_fixed)) == result
    assert all(p['stats']['xg'] == 3 for p in result['players'])


def test_unpublished_fixture_does_not_change_player_snapshot():
    source = Source(False)
    source.official_fixtures = {}
    snapshot = {'matchweek': 3, 'players': []}
    apply = player_snapshot.apply_goal_accreditations
    assert apply(deepcopy(snapshot), source) == snapshot


@pytest.mark.parametrize('fixture_assists', [0, 1])
def test_williams_barnett_assist_is_kept_without_double_counting(fixture_assists):
    match = '26-27-prem-tottenham-hotspur-vs-ipswich-town'

    class TottenhamSource:
        season = '2026/27'
        official_fixtures = {match: {'id': 110, 'kickoff_time': '2026-11-21T15:00:00Z'}}

        def csv(self, week, name):
            assert (week, name) == (11, 'playermatchstats')
            return [dict(match_id=match, player_id='601', assists=str(fixture_assists))]

    # Include an assist from a different match to ensure the season total is
    # calculated as a fixture-level correction, even in later snapshots.
    snapshot = {'matchweek': 15, 'goal_accreditations': ['4720022'], 'players': [
        dict(name='Luca Williams-Barnett', club='tottenham', stats=dict(
            goals=1, assists=1 + fixture_assists, combined=2 + fixture_assists, minutes=320, xg=1.16)),
    ]}
    apply = player_snapshot.apply_goal_accreditations
    result = apply(deepcopy(snapshot), TottenhamSource())
    assert result['players'][0]['stats'] == dict(goals=1, assists=2, combined=3, minutes=320, xg=1.16)
    assert result['goal_accreditations'] == ['4720022', '4764153']
    assert apply(deepcopy(result), TottenhamSource()) == result
