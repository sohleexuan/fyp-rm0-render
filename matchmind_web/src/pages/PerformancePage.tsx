import { tr, locale } from '../i18n';
import data from '../api/forecast-performance.json';
import './performance.css';

const tasks: Record<string,string> = {wdl:'Match outcome', ou:'Over / under 2.5 goals', goals:'Exact score'};
const modelNames: Record<string,string> = {lr_wdl_C_raw:'Multinomial logistic regression',lr_ou_C_sigmoid:'Calibrated logistic regression',poisson_goals_CS_raw:'Poisson goals model'};
const outcomes: Record<string,string> = {H:'Home win', D:'Draw', A:'Away win', Over:'Over 2.5 goals', Under:'Under 2.5 goals', home_goals:'Home goals', away_goals:'Away goals'};
const featureNames: Record<string,string> = {
  form_ppg_diff:'Difference in recent points per match', season_ppg_diff:'Difference in season points per match',
  rest_days_epl_diff:'Difference in rest days', form_ppg_5:'points per match, last five matches',
  season_ppg:'points per match this season', goals_for_avg_5:'goals scored per match, last five',
  goals_against_avg_5:'goals conceded per match, last five', venue_ppg_5:'points per match, last five at this venue type',
  venue_goals_for_avg_5:'goals scored per match, last five at this venue type',
  venue_goals_against_avg_5:'goals conceded per match, last five at this venue type', rest_days_epl:'days since last league match',
  opponent_strength_avg_5:'average opponent strength, last five matches', shots_avg_5:'shots per match, last five',
  shots_on_target_avg_5:'shots on target per match, last five',
};
function featureName(name: string) {
  if (featureNames[name]) return featureNames[name];
  const [side, ...parts] = name.split('_');
  const description = featureNames[parts.join('_')] ?? parts.join(' ');
  return tr(side === 'home' ? 'Home team' : 'Away team') + ' · ' + tr(description.replace('at this venue type',side === 'home' ? 'at home' : 'away'));
}
function dateLabel(day: string, monthOnly = false) {
  return new Date(day + (monthOnly ? '-01' : '') + 'T00:00:00Z').toLocaleDateString(locale(), {
    timeZone:'UTC', day:monthOnly ? undefined : 'numeric', month:monthOnly ? 'long' : 'short', year:'numeric',
  });
}
function url(importance: boolean, task: string, model: string, period: string, target?: string) {
  const q = new URLSearchParams({task, model, period});
  if (target) q.set('target',target);
  return '/performance' + (importance ? '/importance' : '') + '?' + q;
}

export function PerformancePage({importance}: {importance:boolean}) {
  const q = new URLSearchParams(location.search);
  const task = data.find(m => m.task === q.get('task'))?.task ?? 'wdl';
  const models = data.filter(m => m.task === task);
  const model = models.find(m => m.digest === q.get('model')) ?? models[0];
  const ref = model.reference;
  const currentMonth = new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Kuala_Lumpur',year:'numeric',month:'2-digit'}).format(new Date());
  const periods = [...new Set([currentMonth,...model.matches.map(m => m.day.slice(0,7))])].sort().reverse();
  const period = periods.find(p => p === q.get('period')) ?? 'all';
  const matches = model.matches.filter(m => period === 'all' || m.day.startsWith(period));
  const correct = matches.filter(m => m.actual === m.predicted).length;
  const groups = task === 'wdl' ? ['H','D','A'] : task === 'ou' ? ['Under','Over'] : [...new Set(matches.map(m => m.predicted))];
  const target = ref?.targets.find(t => t === q.get('target')) ?? ref?.targets[0];
  const column = ref && target ? ref.targets.indexOf(target) : 0;
  const ranked = ref?.features.map(f => ({label:featureName(f.name),value:f.values[column]})).sort((a,b) => b.value - a.value) ?? [];
  const units = task === 'wdl' ? 'class-score units' : task === 'ou' ? 'log-odds units' : 'log expected-goals units';
  return <section className="public-scorebook standings-page performance-page">
    {importance && <a className="back-link" href={url(false,task,model.digest,period)}>{tr("← Back to forecast performance")}</a>}
    <p className="league-label">{tr("Development preview")}</p>
    <h1 className="scorebook-title">{importance ? tr('Most influential inputs') : tr('Forecast Performance')}</h1>
    {!importance && <p>{tr("Saved pre-match forecasts compared with verified final results.")}</p>}
    <div className="performance-filters">
      <label>{tr("Task")}<select value={task} onChange={e => location.assign(url(importance,e.target.value,'',period))}>
        {Object.entries(tasks).map(([key,label]) => <option value={key} key={key}>{tr(label)}</option>)}</select></label>
      <label>{tr("Model")}<select value={model.digest} onChange={e => location.assign(url(importance,task,e.target.value,period))}>
        {models.map(m => <option key={m.digest} value={m.digest}>{tr(modelNames[m.name] ?? m.name)}</option>)}</select></label>
      {importance ? <div><strong>{tr("Reference period")}</strong><span>{ref ? dateLabel(ref.first) + ' – ' + dateLabel(ref.last) : tr('Unavailable')}</span></div> :
        <label>{tr("Period")}<select value={period} onChange={e => location.assign(url(false,task,model.digest,e.target.value))}>
          <option value="all">{tr("All recorded matches")}</option>{periods.map(p => <option key={p} value={p}>{dateLabel(p,true)}</option>)}</select></label>}
    </div>
    {importance ? ref && target ? <>
      <label className="target-select">{tr("Model output")} <select value={target} onChange={e => location.assign(url(true,task,model.digest,period,e.target.value))}>
        {ref.targets.map(t => <option value={t} key={t}>{tr(outcomes[t] ?? t)}</option>)}</select></label>
      <p>{tr("Across")} {ref.rows.toLocaleString(locale())} {tr("training matches, these inputs had the largest average contribution to the model’s")} {tr(outcomes[target]).toLowerCase()} {tr("score.")}</p>
      <ol className="importance-bars">{ranked.slice(0,5).map(r => <li key={r.label}><span>{tr(r.label)}</span>
        <span className="importance-track" aria-hidden="true"><i style={{width:(ranked[0].value ? r.value / ranked[0].value * 100 : 0) + '%'}}/></span>
        <strong>{r.value.toFixed(3)}</strong></li>)}</ol>
      <p className="club-dateline">{tr("Mean absolute SHAP value (")}{tr(units)}{tr("). Each bar shows the average size of the input’s contribution, counting increases and decreases equally.")}</p>
    </> : <p>{tr("No global explanation is recorded for this model.")}</p> : !matches.length ? <section className="panel">
      <h2>{tr("No eligible completed matches")}</h2><p>{tr("Metrics appear once a saved pre-match forecast has a verified final result.")}</p>
      <a href="/performance">{tr("Clear filters")}</a></section> : <>
      <dl className="club-record performance-record">{[['Eligible matches',matches.length],['Correct outcomes',correct],
        ['Accuracy',matches.length ? Number((100 * correct / matches.length).toFixed(1)) + '%' : '—']].map(([label,value]) =>
          <div key={label}><dt>{tr(String(label))}</dt><dd>{value}</dd></div>)}</dl>
      <p>{correct} {tr("of")} {matches.length} {tr("top-ranked predictions matched the final result.")}</p>
      <h2>{tr("Results by predicted outcome")}</h2>
      <div className="table-region"><table><thead><tr><th>{tr("Predicted outcome")}</th><th>{tr("Matches")}</th><th>{tr("Correct")}</th></tr></thead>
        <tbody>{groups.map(group => { const selected = matches.filter(m => m.predicted === group);
          return <tr key={group}><th scope="row">{tr(outcomes[group] ?? group)}</th><td>{selected.length}</td><td>{selected.filter(m => m.actual === group).length}</td></tr>;
        })}</tbody></table></div>
      <p><a className="back-link" href={url(true,task,model.digest,period)}>{tr("Global feature importance →")}</a></p>
    </>}
  </section>;
}
