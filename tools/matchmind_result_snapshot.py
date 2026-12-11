"""Project verified league results into the MatchMind scorebook and standings."""

from datetime import timedelta, timezone
from typing import Any

from matchmind_sources import LeagueSource, instant, number
from sync_league_stats import CLUBS


MALAYSIA = timezone(timedelta(hours=8))
RESULT_COUNTS = {'goals': 'score', 'shots': 'total_shots', 'shots_on_target': 'shots_on_target'}


def _pair(row):
    return row['home_team_id'], row['away_team_id']


def _provider_fixtures(provider_schedule, provider_clubs, season):
    fixtures, ids = {}, set()
    for row in provider_schedule['payload']['matches']:
        start, end = row['season']['startDate'], row['season']['endDate']
        if row['competition']['code'] != 'PL' or f'{start[:4]}/{end[2:4]}' != season:
            raise ValueError('The retained fixture list belongs to another league or season')
        pair = tuple(provider_clubs[str(row[side + 'Team']['id'])] for side in ('home', 'away'))
        provider_id = number(row['id'])
        if pair[0] == pair[1] or pair in fixtures or provider_id in ids:
            raise ValueError(f'Duplicate fixture in the retained fixture list: {pair}')
        fixtures[pair] = row
        ids.add(provider_id)
    if len(fixtures) != len(provider_clubs) * (len(provider_clubs) - 1):
        raise ValueError('The retained fixture list is incomplete')
    return fixtures


def _results(source, previous, provider_schedule):
    provider_clubs = previous['provider_clubs']
    if (previous['season'] != source.season or len(provider_clubs) != 20
            or set(provider_clubs.values()) != previous['clubs'].keys()
            or source.round < previous['matchweek']
            or source.round != max(source.fixtures_by_round, default=0)):
        raise ValueError('The source does not cover the published season and latest gameweek')
    inventory = _provider_fixtures(provider_schedule, provider_clubs, source.season)
    results = {}
    for week, fixtures in source.fixtures_by_round.items():
        if not fixtures:
            raise ValueError(f'No results in gameweek {week}')
        for row in fixtures.values():
            pair = tuple(provider_clubs[str(CLUBS[number(row[side + '_team'])][0])]
                         for side in ('home', 'away'))
            if pair in results or pair not in inventory:
                raise ValueError(f'Unmatched or duplicate result: {pair}')
            scheduled = inventory[pair]
            kickoff = instant(row['kickoff_time'])
            entry = dict(kickoff=kickoff.isoformat().replace('+00:00', 'Z'),
                         home_team_id=pair[0], away_team_id=pair[1], week=week,
                         provider_match_id=number(scheduled['id']))
            for side in ('home', 'away'):
                for field, source_field in RESULT_COUNTS.items():
                    raw = row[side + '_' + source_field]
                    entry[side + '_' + field] = None if field != 'goals' and not raw else number(raw)
            if scheduled['status'] == 'FINISHED':
                full_time = scheduled['score']['fullTime']
                if (kickoff != instant(scheduled['utcDate']) or week != scheduled['matchday']
                        or any(entry[side + '_goals'] != full_time[side] for side in ('home', 'away'))):
                    raise ValueError(f'Conflicting retained result for {pair}')
            results[pair] = entry
    if any(
        (updated := results.get(_pair(row))) is None
        or instant(row['kickoff']) != instant(updated['kickoff'])
        or any(row[field] != updated[field] for field in ('week', 'provider_match_id', 'home_goals', 'away_goals'))
        for row in previous['fixtures']
    ):
        raise ValueError('The new results disagree with a previously published fixture')
    return results


def _table(previous_table, names, results, cutoff, round_number):
    clubs = {
        club: dict.fromkeys((
            'won', 'drawn', 'lost', 'gf', 'ga', 'shots', 'shot_games', 'clean_sheets',
            'home_won', 'away_won', 'home_played', 'away_played', 'home_drawn', 'away_drawn',
            'home_gf', 'away_gf', 'home_ga', 'away_ga',
        ), 0) | {'name': name, 'recent': None}
        for club, name in names.items()
    }
    for row in results:
        home, away = _pair(row)
        kickoff = row['kickoff']
        goals = [row['home_goals'], row['away_goals']]
        recent = dict(day=instant(kickoff).astimezone(MALAYSIA).date().isoformat(),
                      home=home, away=away, goals=goals, kickoff=kickoff, detail=True)
        for index, (club, venue) in enumerate(((home, 'home'), (away, 'away'))):
            gf, ga = goals[index], goals[1 - index]
            record = clubs[club]
            outcome = 'won' if gf > ga else 'lost' if gf < ga else 'drawn'
            record[outcome] += 1
            record['gf'] += gf
            record['ga'] += ga
            record['clean_sheets'] += ga == 0
            record[venue + '_played'] += 1
            record[venue + '_won'] += outcome == 'won'
            record[venue + '_drawn'] += outcome == 'drawn'
            record[venue + '_gf'] += gf
            record[venue + '_ga'] += ga
            shots = row[venue + '_shots']
            if shots is not None:
                record['shots'] += shots
                record['shot_games'] += 1
            record['recent'] = recent

    completed = {_pair(row) for row in results}
    fixtures = [row for row in previous_table['fixtures'] if (row['home'], row['away']) not in completed]
    return {**previous_table, 'through': cutoff, 'matchweek': round_number,
            'clubs': clubs, 'fixtures': fixtures}


def build_result_snapshot(
    source: LeagueSource, previous: dict[str, Any], tables: dict[str, Any],
    provider_schedule: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Rebuild the current season, keeping historical tables and stable match IDs."""
    results = sorted(_results(source, previous, provider_schedule).values(),
                     key=lambda row: (row['kickoff'], row['home_team_id']))
    cutoff = results[-1]['kickoff'][:10]
    if cutoff < previous['through']:
        raise ValueError('The new results precede the published cutoff')
    matches = {**previous, 'through': cutoff, 'matchweek': source.round,
               'source_revision': source.revision, 'fixture_count': len(results), 'fixtures': results}
    current = _table(tables[source.season], matches['clubs'], results, cutoff, source.round)
    current['fixture_count'] = len(results)
    return matches, {**tables, source.season: current}
