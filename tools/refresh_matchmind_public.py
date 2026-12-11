"""Advance MatchMind's public fixtures, standings and rankings together."""

from collections import Counter
import json
from pathlib import Path

from matchmind_player_snapshot import build_player_snapshot
from matchmind_result_snapshot import build_result_snapshot
from matchmind_sources import discover


ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / 'matchmind_web/public'
MATCHES = ROOT / 'cloud_src/matchmind_current_results.json'
TABLES = PUBLIC / 'season-tables.json'
PLAYERS = PUBLIC / 'player-stats-2026-27.json'
PROVIDER_SCHEDULE = ROOT / 'development/.runtime/fr3-current-season/season-2502.json'


def read(path):
    return json.loads(path.read_bytes())


def validate(matches, tables, players):
    season = tables[matches['season']]
    field_names = ('matchweek', 'through')
    if any(matches[field] != season[field] or matches[field] != players[field] for field in field_names):
        raise ValueError('The three public pages have different cutoffs')

    appearances = Counter()
    fixture_ids = set()
    for fixture in matches['fixtures']:
        fixture_id = fixture['provider_match_id']
        if fixture_id in fixture_ids:
            raise ValueError(f'Duplicate published fixture ID: {fixture_id}')
        fixture_ids.add(fixture_id)
        appearances[fixture['home_team_id'], 'home'] += 1
        appearances[fixture['away_team_id'], 'away'] += 1
    counts = tuple(snapshot.get('fixture_count') for snapshot in (matches, season, players))
    if counts != (None, None, None) and counts != (len(fixture_ids),) * 3:
        raise ValueError('The three public pages cover different numbers of fixtures')
    if len(matches['clubs']) != 20 or matches['clubs'].keys() != season['clubs'].keys():
        raise ValueError('Matches and standings do not cover the same 20 clubs')
    for club, row in season['clubs'].items():
        if any(row[f'{venue}_played'] != appearances[club, venue] for venue in ('home', 'away')):
            raise ValueError(f'Standings and matches disagree for {club}')
    if not players['players'] or any(
        player['club'] not in matches['clubs'] or not 0 < player['stats']['games'] <= len(matches['fixtures'])
        for player in players['players']
    ):
        raise ValueError('The player snapshot does not match the published season')


def main():
    previous, tables, players = read(MATCHES), read(TABLES), read(PLAYERS)
    validate(previous, tables, players)
    source = discover(previous)
    if source is None:
        print(f"Kept {len(previous['fixtures'])} matches: no additional verified match with player stats.")
        return

    matches, tables = build_result_snapshot(source, previous, tables, read(PROVIDER_SCHEDULE))
    players = build_player_snapshot(source, read(PUBLIC / 'player-leaders.json'))
    validate(matches, tables, players)
    added = len(matches['fixtures']) - len(previous['fixtures'])
    if added <= 0:
        raise ValueError('The refresh must include an additional verified fixture')

    # Encode all three payloads before updating the checkout. The workflow only
    # publishes them together after a successful validation and Git commit.
    outputs = {MATCHES: matches, TABLES: tables, PLAYERS: players}
    encoded = {path: json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n'
               for path, value in outputs.items()}
    for path, document in encoded.items():
        path.write_bytes(document.encode('utf-8'))
    print(f"Prepared {added} new matches. Total: {len(matches['fixtures'])} scores, "
          f"{len(matches['clubs'])} clubs, {len(players['players'])} players, cutoff {matches['through']}.")
    if source.pending_count:
        print(f'{source.pending_count} other finished matches are waiting for verified player stats.')


if __name__ == '__main__':
    main()
