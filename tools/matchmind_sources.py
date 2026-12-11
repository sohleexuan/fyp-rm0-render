"""Select individually ready Premier League matches from agreeing public sources."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import dataclass, field
from datetime import datetime, timezone
import io
import json
import re
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from sync_league_stats import CLUBS


FPL = 'https://fantasy.premierleague.com/api'
REVISION_URL = 'https://api.github.com/repos/olbauday/FPL-Core-Insights/commits/main'
CSV_ROOT = 'https://raw.githubusercontent.com/olbauday/FPL-Core-Insights'
UTC = timezone.utc


def _read(url):
    request = Request(url, headers={'User-Agent': 'MatchMind public snapshot updater'})
    with urlopen(request, timeout=30) as response:
        content = response.read(10_000_001)
    if len(content) > 10_000_000:
        raise ValueError(f'Public source exceeded the download size limit: {url}')
    return content.decode('utf-8-sig')


def number(value):
    amount = float(value)
    if not amount.is_integer() or amount < 0:
        raise ValueError(f'Expected a nonnegative integer, received {value!r}')
    return int(amount)


def instant(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


@dataclass
class LeagueSource:
    season: str
    revision: str
    round: int
    fixtures_by_round: dict[int, dict[str, dict[str, str]]] = field(default_factory=dict)
    official_fixtures: dict[str, dict] = field(default_factory=dict)
    pending_count: int = 0
    _tables: dict = field(default_factory=dict, repr=False)
    _events: dict = field(default_factory=dict, repr=False)

    def csv(self, round_number, name, *, tournament=True):
        key = round_number, name, tournament
        if key not in self._tables:
            year = int(self.season[:4])
            path = f'data/{year}-{year + 1}/'
            if round_number is not None:
                directory = 'By Tournament/Premier League' if tournament else 'By Gameweek'
                path += f'{directory}/GW{round_number}/'
            path += f'{name}.csv'
            raw = _read(f'{CSV_ROOT}/{self.revision}/{quote(path)}')
            self._tables[key] = list(csv.DictReader(io.StringIO(raw)))
        return self._tables[key]

    def fpl_event(self, round_number):
        if round_number not in self._events:
            self._events[round_number] = json.loads(_read(f'{FPL}/event/{round_number}/live/'))
        return self._events[round_number]


def _official_completed(fixtures, clubs):
    completed = {}
    for row in fixtures:
        week = row['event']
        if row['finished'] is not True or type(week) is not int or not 1 <= week <= 38:
            continue
        pair = clubs[row['team_h']], clubs[row['team_a']]
        if pair in completed:
            raise ValueError(f'Duplicate completed fixture in official feed: {pair}')
        completed[pair] = row
    return completed


def _csv_round(source, week):
    try:
        matches = source.csv(week, 'matches')
        player_rows = source.csv(week, 'playermatchstats')
    except HTTPError as error:
        if error.code != 404:
            raise
        return {}, {}

    prefix = f'{source.season[2:4]}-{source.season[-2:]}-prem-'
    matches = [row for row in matches if row['finished'] == 'True'
               and row['match_id'].startswith(prefix) and number(row['gameweek']) == week]
    pair_rows = defaultdict(list)
    id_counts = Counter(row['match_id'] for row in matches)
    for row in matches:
        pair_rows[number(row['home_team']), number(row['away_team'])].append(row)
    by_pair = {pair: rows[0] for pair, rows in pair_rows.items()
               if len(rows) == 1 and id_counts[rows[0]['match_id']] == 1}

    appearances = defaultdict(list)
    for row in player_rows:
        if number(row['minutes_played'] or 0):
            appearances[row['match_id']].append(row['player_id'])
    return by_pair, appearances


def _event_appearances(event):
    by_fixture = defaultdict(set)
    for player in event['elements']:
        for explanation in player['explain']:
            if any(stat['identifier'] == 'minutes' and number(stat['value']) > 0 for stat in explanation['stats']):
                by_fixture[explanation['fixture']].add(str(player['id']))
    return by_fixture


def _score(row, *, official):
    if official:
        return instant(row['kickoff_time']), number(row['team_h_score']), number(row['team_a_score'])
    return instant(row['kickoff_time']), number(row['home_score']), number(row['away_score'])


def _admit_round(source, week, completed, published):
    csv_matches, appearances = _csv_round(source, week)
    selected = {}
    missing = 0
    official_appearances = None
    for pair, fixture in completed.items():
        row = csv_matches.get(pair)
        players = appearances.get(row['match_id'], ()) if row else ()
        consistent = row is not None and _score(row, official=False) == _score(fixture, official=True)
        if pair in published:
            if not consistent or len(players) < 22 or len(players) != len(set(players)):
                raise ValueError(f'Previously published fixture {fixture["id"]} no longer has consistent source data')
        else:
            if not consistent or row['stats_processed'] != 'True' or row['player_stats_processed'] != 'True':
                missing += 1
                continue
            if official_appearances is None:
                try:
                    official_appearances = _event_appearances(source.fpl_event(week))
                except HTTPError as error:
                    if error.code != 404:
                        raise
                    official_appearances = {}
            expected = official_appearances.get(fixture['id'], set())
            if len(expected) < 22 or len(players) != len(expected) or set(players) != expected:
                missing += 1
                continue
        selected[row['match_id']] = row, fixture
    return selected, missing


def discover(previous, *, revision=None):
    """Advance any ready fixture while keeping every previously published result."""
    season, current_round = previous['season'], previous['matchweek']
    if type(current_round) is not int or not 0 <= current_round <= 38:
        raise ValueError('Invalid published Premier League round')
    with ThreadPoolExecutor(max_workers=2) as pool:
        fixtures, bootstrap = pool.map(lambda url: json.loads(_read(url)), (
            FPL + '/fixtures/', FPL + '/bootstrap-static/',
        ))
    year = int(season[:4])
    first = min(instant(row['kickoff_time']) for row in fixtures if row['kickoff_time'])
    if first.year != year or first.month < 7:
        raise ValueError(f'Official fixtures do not belong to {season}')
    clubs = {team['id']: team['code'] for team in bootstrap['teams']}
    codes = {previous['provider_clubs'][str(CLUBS[code][0])]: code for code in clubs.values()}
    official = _official_completed(fixtures, clubs)
    published = {}
    for row in previous['fixtures']:
        pair = codes[row['home_team_id']], codes[row['away_team_id']]
        fixture = official.get(pair)
        expected = instant(row['kickoff']), row['home_goals'], row['away_goals']
        if pair in published or fixture is None or fixture['event'] != row['week'] or _score(fixture, official=True) != expected:
            raise ValueError(f'The official feed disagrees with published fixture {row["provider_match_id"]}')
        published[pair] = row
    if official.keys() == published.keys():
        return None

    if revision is None:
        revision = json.loads(_read(REVISION_URL))['sha']
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('Invalid FPL-Core-Insights revision')
    source = LeagueSource(season, revision, current_round)
    by_week = defaultdict(dict)
    for pair, fixture in official.items():
        by_week[fixture['event']][pair] = fixture
    weeks = sorted(by_week)
    with ThreadPoolExecutor(max_workers=8) as pool:
        confirmed = pool.map(lambda week: _admit_round(source, week, by_week[week], published), weeks)
        for week, (matches, missing) in zip(weeks, confirmed):
            source.pending_count += missing
            if matches:
                source.fixtures_by_round[week] = {key: row for key, (row, _) in matches.items()}
                source.official_fixtures.update({key: fixture for key, (_, fixture) in matches.items()})
    if len(source.official_fixtures) <= len(published):
        return None
    source.round = max(source.fixtures_by_round)
    return source
