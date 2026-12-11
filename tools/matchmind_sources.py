"""Select one complete Premier League cutoff from agreeing public sources."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import io
import json
import re
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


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
    _tables: dict = field(default_factory=dict, repr=False)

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


def _official_rounds(fixtures, clubs):
    rounds = defaultdict(list)
    for fixture in fixtures:
        if isinstance(fixture['event'], int):
            rounds[fixture['event']].append(fixture)

    verified = {}
    for round_number in range(1, 39):
        rows = rounds.get(round_number)
        if not rows or any(row['finished'] is not True for row in rows):
            break
        matches = {
            (clubs[row['team_h']], clubs[row['team_a']]): (
                instant(row['kickoff_time']), number(row['team_h_score']), number(row['team_a_score']),
            )
            for row in rows
        }
        if len(matches) != len(rows):
            raise ValueError(f'Duplicate fixture in official gameweek {round_number}')
        verified[round_number] = matches
    return verified


def _verified_round(source, round_number, official):
    try:
        matches = source.csv(round_number, 'matches')
        completed = [row for row in matches if row['finished'] == 'True']
        by_id = {row['match_id']: row for row in completed}
        prefix = f'{source.season[2:4]}-{source.season[-2:]}-prem-'
        if (len(by_id) != len(completed) or len(completed) != len(official)
                or any(not key.startswith(prefix) or number(row['gameweek']) != round_number
                       for key, row in by_id.items())):
            return None
        scores = {(number(row['home_team']), number(row['away_team'])): (
            instant(row['kickoff_time']), number(row['home_score']), number(row['away_score']),
        ) for row in completed}
        if scores != official:
            return None
        appearances = source.csv(round_number, 'playermatchstats')
        if {row['match_id'] for row in appearances if float(row['minutes_played'] or 0) > 0} != by_id.keys():
            return None
    except HTTPError as error:
        if error.code != 404:
            raise
        return None
    return by_id


def _aggregate_ready(source, round_number):
    try:
        table = source.csv(round_number, 'playerstats', tournament=False)
        return {row['gw'] for row in table} == {str(round_number)}
    except HTTPError as error:
        if error.code != 404:
            raise
        return False


def discover(current_round, *, season='2026/27'):
    """Find a newer contiguous cutoff, leaving publication alone if it isn't ready."""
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
    official = _official_rounds(fixtures, clubs)
    if len(official) <= current_round:
        return None

    revision = json.loads(_read(REVISION_URL))['sha']
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('Invalid FPL-Core-Insights revision')
    source = LeagueSource(season, revision, current_round)
    for round_number in range(current_round + 1, len(official) + 1):
        matches = _verified_round(source, round_number, official[round_number])
        if matches is None:
            break
        source.fixtures_by_round[round_number] = matches
        if _aggregate_ready(source, round_number):
            source.round = round_number
    if source.round <= current_round:
        return None

    source.fixtures_by_round = {week: rows for week, rows in source.fixtures_by_round.items()
                                if week <= source.round}
    with ThreadPoolExecutor(max_workers=8) as pool:
        old_rounds = pool.map(lambda week: _verified_round(source, week, official[week]),
                              range(1, current_round + 1))
        for week, matches in enumerate(old_rounds, 1):
            if matches is None:
                raise ValueError(f'Previously published gameweek {week} is no longer covered consistently')
            source.fixtures_by_round[week] = matches
    return source
