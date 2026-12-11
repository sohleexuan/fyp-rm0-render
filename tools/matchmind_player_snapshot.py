"""Build the MatchMind player rankings from one verified league cutoff."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import unicodedata


ARCHIVE_NAMES = {
    'Martin Ødegaard': 'Martin Odegaard', 'Benjamin White': 'Ben White',
    'Gabriel Fernando de Jesus': 'Gabriel Jesus', 'Kepa Arrizabalaga Revuelta': 'Kepa',
    'Matty Cash': 'Matthew Cash', 'Jamaldeen Jimoh-Aloba': 'Jamaldeen Jimoh',
    'Alysson Edward Franco da Rocha dos Santos': 'Alysson Edward',
    'Hamed Traorè': 'Hamed Junior Traore', 'Đorđe Petrović': 'Djordje Petrovic',
    'Junior Kroupi': 'Eli Junior Kroupi', 'Álex Jiménez Sánchez': 'Alejandro Jiménez',
    'Ben Gannon-Doak': 'Ben Doak', 'Yehor Yarmoliuk': 'Yehor Yarmolyuk',
    'Mitoma Kaoru': 'Kaoru Mitoma', 'Ferdi Kadıoğlu': 'Ferdi Kadioglu',
    'Lesley Ugochukwu': 'Chimuanya Ugochukwu', 'Florentino Ibrain Morris Luís': 'Florentino Luís',
    'Dário Luís Essugo': 'Dário Essugo', 'Yéremy Pino Santos': 'Yeremi Pino',
    'Idrissa Gana Gueye': 'Idrissa Gueye', 'Jorge Cuenca Barreno': 'Jorge Cuenca',
    'Josh King': 'Joshua King', 'Raúl Jiménez Rodríguez': 'Raúl Jiménez',
    'Tanaka Ao': 'Ao Tanaka', 'Endo Wataru': 'Wataru Endo', 'Joe Gomez': 'Joseph Gomez',
    'Alisson Becker': 'Alisson', 'Trey Nyoni': 'Treymaurice Nyoni',
    'Nico González Iglesias': 'Nico González', 'Rúben dos Santos Gato Alves Dias': 'Rúben Dias',
    'Bernardo Mota Veiga de Carvalho e Silva': 'Bernardo Silva', 'Rayan Cherki': 'Mathis Cherki',
    'Abdukodir Khusanov': 'Abduqodir Khusanov', 'Rodrigo \'Rodri\' Hernandez Cascante': 'Rodri',
    'Sávio Moreira de Oliveira': 'Sávio', 'Bruno Borges Fernandes': 'Bruno Fernandes',
    'Amad Diallo': 'Amad Diallo Traore', 'Tino Livramento': 'Valentino Livramento',
    'Bruno Guimarães Rodriguez Moura': 'Bruno Guimarães', 'João Pedro Ferreira da Silva': 'Jota Silva',
    'Arnaud Kalimuendo': 'Arnaud Kalimuendo Muinga', 'Jair Paula da Cunha Filho': 'Jair',
    'John Victor Maciel Furtado': 'John Victor', 'Daniel Ballard': 'Dan Ballard',
    'Pape Matar Sarr': 'Pape Sarr', 'João Maria Lobo Alves Palhares Costa Palhinha Gonçalves': 'João Palhinha',
    'Destiny Udogie': 'Iyenoma Destiny Udogie', 'Maximilian Kilman': 'Max Kilman',
    'Lucas Tolentino Coelho de Lima': 'Lucas Paquetá', 'Nayef Aguerd': 'Naif Aguerd',
    'Adama Traoré Diarra': 'Adama Traoré', 'Mateus Gonçalo Espanha Fernandes': 'Mateus Fernandes',
    'Luis Guilherme Lira dos Santos': 'Luis Guilherme', 'Igor Julio dos Santos de Paulo': 'Igor Julio',
    'Ollie Scarles': 'Oliver Scarles', 'João Victor Gomes da Silva': 'João Gomes',
    'Hugo Bueno López': 'Hugo Bueno', 'Fer López González': 'Fernando López',
    'Rodrigo Martins Gomes': 'Rodrigo Gomes', 'Hwang Hee-chan': 'Hee-Chan Hwang',
    'Santiago Ignacio Bueno': 'Santiago Bueno',
}
CLUB_IDS = {
    'Man City': 'manchester_city', 'Man Utd': 'manchester_united', 'Spurs': 'tottenham',
    'Nott\'m Forest': 'nottingham_forest', 'Coventry City': 'coventry', 'Hull City': 'hull',
    'Ipswich Town': 'ipswich',
}
POSITIONS = {'Goalkeeper': 'Keepers', 'Defender': 'Defenders', 'Midfielder': 'Midfielders', 'Forward': 'Forwards'}
PER_GAME = {
    'passes': 'accurate_passes', 'crosses': 'accurate_crosses', 'interceptions': 'interceptions',
    'clearances': 'clearances', 'blocks': 'blocks', 'fouls': 'fouls_committed', 'saves': 'saves',
}
PER_90 = {
    'targeted': 'shots_on_target', 'box90': 'touches_opposition_box', 'recoveries90': 'recoveries',
    'conceded90': 'goals_conceded', 'claims90': 'high_claim', 'sweeps90': 'sweeper_actions',
}
RECONCILED_COUNT_FIELDS = ('total_shots', 'shots_on_target', 'accurate_crosses')


def _norm(name):
    return ''.join(c for c in unicodedata.normalize('NFKD', name).casefold() if c.isalnum())


def _complete_sum(rows, field):
    values = [row[field] for row in rows]
    return sum(map(float, values)) if all(values) else None


def _reconcile_counts(match, rows):
    # A recorded complete team total can prove a blank player's count is zero.
    for field in RECONCILED_COUNT_FIELDS:
        home, away = match[f'home_{field}'], match[f'away_{field}']
        if home and away and sum(float(row[field] or 0) for row in rows) == float(home) + float(away):
            for row in rows:
                if not row[field]:
                    row[field] = '0'


def _player_names(roster, player_leaders):
    historical = {_norm(record['name']): record['name'] for record in player_leaders['2025/26']}
    short_names = Counter(_norm(row['web_name']) for row in roster.values())
    names = {}
    for player_id, row in roster.items():
        first, last, short = row['first_name'], row['second_name'], row['web_name']
        full = f'{first} {last}'
        candidates = [ARCHIVE_NAMES.get(full, full), full, f'{first.split()[0]} {short}']
        if short_names[_norm(short)] == 1:
            candidates.append(short)
        names[player_id] = next(
            (historical[_norm(name)] for name in candidates if _norm(name) in historical), candidates[0],
        )
    return names


def _season_totals(rows, fpl, position):
    games = len(rows)
    minutes = int(sum(float(row['minutes_played']) for row in rows))
    goals = int(fpl['goals_scored'])
    stats = dict(games=games, minutes=minutes, goals=goals, xg=float(fpl['expected_goals']),
                 xa=float(fpl['expected_assists']), yellow_cards=int(fpl['yellow_cards']),
                 red_cards=int(fpl['red_cards']))
    # Match logs avoid including assists credited only under fantasy rules.
    assists = _complete_sum(rows, 'assists')
    if assists is not None or position == 'Keepers':
        assists = sum(int(float(row['assists'] or 0)) for row in rows)
        if position != 'Keepers' or assists >= int(fpl['assists']):
            stats.update(assists=assists, combined=goals + assists)

    for name, field in {'total_shots': 'total_shots', 'key_passes': 'chances_created'}.items():
        total = _complete_sum(rows, field)
        if total is not None:
            stats[name] = int(total)
    for name, field in PER_GAME.items():
        total = _complete_sum(rows, field)
        if total is not None:
            stats[name] = total / games

    if position == 'Keepers':
        stats.update(keeper_clean=int(fpl['clean_sheets']), penalty_saves=int(fpl['penalties_saved']))
        passes = _complete_sum(rows, 'gk_accurate_passes')
        if passes is not None:
            stats['passes'] = passes / games

    distance = _complete_sum(rows, 'distance_covered')
    if distance is not None and all(row['top_speed'] for row in rows):
        stats.update(distance=distance / 1000, speed=round(max(float(row['top_speed']) for row in rows), 2))

    if minutes >= 900:
        if goals:
            stats['frequency'] = minutes / goals
        for name, field in PER_90.items():
            total = _complete_sum(rows, field)
            if total is not None:
                stats[name] = total * 90 / minutes
    return stats


def build_player_snapshot(source, player_leaders):
    clubs = {row['code']: CLUB_IDS.get(row['name'], row['name'].lower().replace(' ', '_'))
             for row in source.csv(None, 'teams')}
    if len(clubs) != 20 or len(set(clubs.values())) != 20:
        raise ValueError('Unexpected Premier League club list')
    roster = {row['player_id']: row for row in source.csv(None, 'players')}
    fpl = {row['id']: row for row in source.csv(source.round, 'playerstats', tournament=False)}

    dates = []
    played_matches = set()
    by_player = defaultdict(list)
    with ThreadPoolExecutor(max_workers=8) as pool:
        appearances = pool.map(lambda week: source.csv(week, 'playermatchstats'), range(1, source.round + 1))
        for week, rows in enumerate(appearances, 1):
            fixtures = source.fixtures_by_round[week]
            if played_matches & fixtures.keys():
                raise ValueError(f'Repeated Premier League fixtures in round {week}')
            played_matches.update(fixtures)
            dates.extend(match['kickoff_time'][:10] for match in fixtures.values())

            by_match = defaultdict(list)
            seen = set()
            for row in rows:
                match_id, player_id = row['match_id'], row['player_id']
                if match_id not in fixtures or float(row['minutes_played'] or 0) <= 0:
                    continue
                if (match_id, player_id) in seen or player_id not in roster or player_id not in fpl:
                    raise ValueError(f'Unexpected appearance for {match_id} and player {player_id}')
                seen.add((match_id, player_id))
                by_match[match_id].append(row.copy())
            if by_match.keys() != fixtures.keys():
                raise ValueError(f'Missing player stats for round {week}')
            for match_id, players in by_match.items():
                _reconcile_counts(fixtures[match_id], players)
                for row in players:
                    by_player[row['player_id']].append(row)

    names = _player_names(roster, player_leaders)
    players = []
    for player_id, rows in by_player.items():
        player = roster[player_id]
        position = POSITIONS[player['position']]
        players.append(dict(name=names[player_id], club=clubs[player['team_code']], position=position,
                            stats=_season_totals(rows, fpl[player_id], position)))
    players.sort(key=lambda player: (player['name'], player['club']))
    return dict(matchweek=source.round, through=max(dates), players=players)
