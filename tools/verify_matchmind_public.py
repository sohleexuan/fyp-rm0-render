"""Verify the hosted public score, standings and player-statistics release."""

import argparse
from datetime import datetime, timedelta, timezone
import json
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from refresh_matchmind_public import MATCHES, PLAYERS, TABLES, read


ORIGIN = 'https://fyp-rm0-render.onrender.com'
MALAYSIA = timezone(timedelta(hours=8))


def fetch(path):
    request = Request(ORIGIN + path, headers={'User-Agent': 'MatchMind public release check', 'Cache-Control': 'no-cache'})
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def verify(expected):
    for path in (TABLES, PLAYERS):
        if fetch('/' + path.name) != read(path):
            raise ValueError(f'{path.name} has not reached the published snapshot')

    fixture = max(expected['fixtures'], key=lambda row: datetime.fromisoformat(row['kickoff']))
    kickoff = datetime.fromisoformat(fixture['kickoff'])
    match_id = '_'.join(('EPL', expected['season'].replace('/', '_'), fixture['home_team_id'], fixture['away_team_id']))
    query = urlencode({'day': kickoff.astimezone(MALAYSIA).date().isoformat()})
    result = fetch('/api/matchdays/?' + query)
    for row in result['fixtures']:
        if row['match_id'] == match_id and row['status'] == 'FINISHED' and all(
            row[field] == fixture[field] for field in ('provider_match_id', 'home_goals', 'away_goals')
        ):
            return
    raise ValueError(f'Matches has not published the final result for {match_id}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--attempts', type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.attempts <= 30:
        parser.error('--attempts must be between 1 and 30')
    expected = read(MATCHES)
    for attempt in range(args.attempts):
        try:
            verify(expected)
        except (URLError, OSError, ValueError) as error:
            if attempt == args.attempts - 1:
                raise SystemExit(f'Public release verification failed: {error}') from None
            time.sleep(20)
        else:
            print(f"Online Matches, Table and Stats confirmed through gameweek {expected['matchweek']}.")
            return


if __name__ == '__main__':
    main()
