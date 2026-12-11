"""Verify the hosted public score, standings and player-statistics release."""

import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
import subprocess
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from refresh_matchmind_public import MATCHES, PLAYERS, ROOT, TABLES, read


ORIGIN = 'https://fyp-rm0-render.onrender.com'
MALAYSIA = timezone(timedelta(hours=8))


def fetch(path):
    request = Request(ORIGIN + path, headers={'User-Agent': 'MatchMind public release check', 'Cache-Control': 'no-cache'})
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def verify(expected, previous_ids):
    for path in (TABLES, PLAYERS):
        if fetch('/' + path.name) != read(path):
            raise ValueError(f'{path.name} has not reached the published snapshot')

    new_fixtures = [row for row in expected['fixtures'] if row['provider_match_id'] not in previous_ids]
    fields = ('provider_match_id', 'home_goals', 'away_goals')
    by_day = defaultdict(set)
    for row in new_fixtures or expected['fixtures'][-1:]:
        kickoff = datetime.fromisoformat(row['kickoff'])
        by_day[kickoff.astimezone(MALAYSIA).date().isoformat()].add(tuple(row[field] for field in fields))
    for day, scores in by_day.items():
        result = fetch('/api/matchdays/?' + urlencode({'day': day}))
        published = {tuple(row.get(field) for field in fields) for row in result['fixtures']
                     if row.get('status') == 'FINISHED' and row.get('season') == expected['season']}
        if result['day'] != day or not scores <= published:
            raise ValueError(f'Matches has not published the verified results for {day}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--attempts', type=int, default=1)
    parser.add_argument('--previous-ref', help='Verify every fixture added since this Git revision')
    args = parser.parse_args()
    if not 1 <= args.attempts <= 30:
        parser.error('--attempts must be between 1 and 30')
    expected = read(MATCHES)
    if args.previous_ref:
        raw = subprocess.check_output(
            ['git', 'show', f'{args.previous_ref}:{MATCHES.relative_to(ROOT).as_posix()}'], cwd=ROOT,
        )
        previous_ids = {row['provider_match_id'] for row in json.loads(raw)['fixtures']}
    else:
        previous_ids = {row['provider_match_id'] for row in expected['fixtures']}
    for attempt in range(args.attempts):
        try:
            verify(expected, previous_ids)
        except (URLError, OSError, ValueError) as error:
            if attempt == args.attempts - 1:
                raise SystemExit(f'Public release verification failed: {error}') from None
            time.sleep(20)
        else:
            print(f"Online Matches, Table and Stats agree on {len(expected['fixtures'])} covered matches.")
            return


if __name__ == '__main__':
    main()
