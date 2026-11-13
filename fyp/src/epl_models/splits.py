"""Fixed chronological development contract; no random partitioning."""

from datetime import date

TRAIN_SEASONS = tuple(f'{y}/{str(y+1)[-2:]}' for y in range(2015,2023))
SPLITS = {**dict.fromkeys(TRAIN_SEASONS, 'train'), '2023/24': 'validation',
          '2024/25': 'test', '2025/26': 'test'}
FOLDS = tuple((TRAIN_SEASONS[:n], (TRAIN_SEASONS[n],)) for n in range(4,8))


def require_development(scope):
    if scope != 'train':
        raise ValueError('Only train development scope is permitted in this checkpoint')


def validate_split_row(row):
    season = row.get('season')
    if season not in SPLITS or row.get('split') != SPLITS[season]:
        raise ValueError('Unexpected season/split boundary')
    try:
        day = date.fromisoformat(row['match_date'])
        year = int(season[:4])
        if day.isoformat() != row['match_date'] or not date(year,7,1) <= day <= date(year+1,8,31):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise ValueError('Invalid season/date boundary') from None


def development_folds(metadata):
    if metadata.empty or not metadata.index.is_unique:
        raise ValueError('Invalid development metadata')
    if set(metadata.season) != set(TRAIN_SEASONS):
        raise ValueError('Development requires exactly the eight training seasons')
    for row in metadata.to_dict('records'):
        validate_split_row({**row, 'split': 'train'})
    for fit_seasons, eval_seasons in FOLDS:
        fit = metadata.index[metadata.season.isin(fit_seasons)].tolist()
        evaluate = metadata.index[metadata.season.isin(eval_seasons)].tolist()
        if not fit or not evaluate or set(fit) & set(evaluate):
            raise ValueError('Invalid fold partition')
        if metadata.loc[fit, 'match_date'].max() >= metadata.loc[evaluate, 'match_date'].min():
            raise ValueError('Fit dates must strictly precede evaluation dates')
        yield fit, evaluate
