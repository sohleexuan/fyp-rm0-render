"""WDL v2 history evidence, matching season-reset original summarize() semantics."""
from datetime import date
from .controlled_models import digest

POLICY='wdl-per-side-season-history-v2'
SUBSET='wdl-training-subset-v2'
LINEAGE='wdl-subset-lineage-v2'


def validate_history(row,names):
    history=row['history']
    if not isinstance(history,dict) or set(history)!={'home','away'}:raise ValueError('Unknown history')
    day=date.fromisoformat(row['match_date']);year=int(row['season'][:4]);dates=[]
    values=dict(zip(names,row['values'],strict=True))
    for side in ('home','away'):
        h=history[side]
        if not isinstance(h,dict) or set(h)!={'season_history_count','last_history_date'}:raise ValueError('Unknown history')
        count=h['season_history_count'];last=h['last_history_date']
        if type(count)is not int or not 0<=count<=380:raise ValueError('Invalid history count')
        if count==0:
            if last is not None or any(v is not None for k,v in values.items() if k.startswith(side+'_')):raise ValueError('Empty history disagrees')
        else:
            if not isinstance(last,str):raise ValueError('Unknown positive history date')
            parsed=date.fromisoformat(last)
            if parsed.isoformat()!=last or not date(year,7,1)<=parsed<day:raise ValueError('Nonprior history')
            if values[side+'_rest_days_epl']!=(day-parsed).days:raise ValueError('Rest/history mismatch')
            # These aggregates always exist for nonempty, valid stored results.
            if any(values[side+'_'+k] is None for k in ('form_ppg_5','goals_for_avg_5','goals_against_avg_5','season_ppg')):raise ValueError('Positive history disagrees')
            dates.append(last)
    if row['max_history_date']!=(max(dates) if dates else None):raise ValueError('Aggregate history disagrees')
    for name,base in [('form_ppg_diff','form_ppg_5'),('season_ppg_diff','season_ppg'),('rest_days_epl_diff','rest_days_epl')]:
        h,a=values['home_'+base],values['away_'+base]
        expected=None if h is None or a is None else h-a
        if expected is None:
            if values[name] is not None:raise ValueError('Missing difference disagrees')
        elif values[name] is None or abs(values[name]-expected)>1e-12:raise ValueError('Difference disagrees')


def history_digest(rows):
    return digest([[r['match_id'],r['history'],r['max_history_date']] for r in rows])
