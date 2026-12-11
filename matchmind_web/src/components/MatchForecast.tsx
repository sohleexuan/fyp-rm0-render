import { language, tr, dateFormatter } from '../i18n';
import { useEffect, useState } from 'react';

interface Model {
  model_id: string; artifact_sha256: string | null; version_id: string | null; processing: string;
}
interface Classifier extends Model { probabilities: Record<string, number> }
interface ScoreModel extends Model { scoreline: { home: number; away: number; probability: number } }
export interface SavedForecast {
  record_id: string; saved_at: string; generated_at: string; kickoff: string;
  models: { wdl: Classifier; ou: Classifier; goals: ScoreModel };
}
const clock = dateFormatter({
  day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
  timeZone: 'Asia/Kuala_Lumpur',
});
const percent = new Intl.NumberFormat('en-GB', {style: 'percent', maximumFractionDigits: 1});
const taskNames = {wdl: 'Match outcome', ou: 'Will there be 3 or more goals?', goals: 'Most likely exact score'};

function Market({ title, probabilities, labels, note, explainChance = false }: {
  title: string; probabilities: Record<string, number>; labels: [string, string][]; note?: string; explainChance?: boolean;
}) {
  const highest = Math.max(...labels.map(([key]) => probabilities[key]));
  const leaders = labels.filter(([key]) => probabilities[key] === highest);
  const chance = Math.round(highest * 100);
  return <section className="forecast-market"><h3>{tr(title)}</h3>
    <ul className="market-bars">{labels.map(([key, label]) => <li key={key} className={probabilities[key] === highest ? 'leading-outcome' : undefined}>
      <span>{tr(label)}{probabilities[key] === highest && <small>{leaders.length > 1 ? tr('Joint highest') : tr('Most likely')}</small>}</span>
      <div className="probability-track" aria-hidden="true"><span style={{width: probabilities[key] * 100 + '%'}}/></div>
      <strong>{percent.format(probabilities[key])}</strong>
    </li>)}</ul>
    {explainChance && <p className="market-note">{language === 'en' ? <>The model gives {leaders.length === 1 ? (leaders[0][0] === 'D' ? 'a draw' : 'a ' + leaders[0][1]) : 'each joint favourite'} about <strong>{chance} chances in 100</strong>.</> : <>{leaders.map(([,label]) => tr(label)).join(' / ')} · <strong>{chance} / 100</strong></>}</p>}
    {note && <p className="market-note">{tr(note)}</p>}
  </section>;
}

const outcomeKeys = ['H', 'D', 'A'] as const;
const classifierLabels = {wdl: outcomeKeys, ou: ['Under', 'Over']} as const;
const classifierScales = {wdl: 'dimensionless_multinomial_class_score', ou: 'calibrated_over_versus_under_log_odds'};
type ClassifierTask = keyof typeof classifierLabels;
type Contribution = {name: string; contributions: number[]};

function numberVector(value: unknown, length: number): value is number[] {
  return Array.isArray(value) && value.length === length && value.every(Number.isFinite);
}

function readContributions(value: unknown, record: SavedForecast, task: ClassifierTask): Contribution[] {
  const response = value as {
    schema_version?: string; state?: string; record_id?: string; task?: string;
    explanation?: {
      output_scale?: string; labels?: unknown; model?: Model;
      local?: {generated_at_utc?: string; saved_at_utc?: string; scores?: unknown; features?: unknown};
    };
  } | null;
  const explanation = response?.explanation;
  const local = explanation?.local;
  const model = record.models[task];
  const labels = classifierLabels[task];
  const responseLabels = explanation?.labels;
  if (response?.schema_version !== 'public-explanation-v1' || response.state !== 'available' ||
      response.record_id !== record.record_id || response.task !== task || explanation?.output_scale !== classifierScales[task] ||
      !Array.isArray(responseLabels) || responseLabels.length !== labels.length ||
      !labels.every((label, i) => responseLabels[i] === label) ||
      explanation.model?.model_id !== model.model_id || explanation.model.version_id !== model.version_id ||
      explanation.model.processing !== model.processing || local?.generated_at_utc !== record.generated_at ||
      local.saved_at_utc !== record.saved_at || !numberVector(local.scores, labels.length) ||
      !Array.isArray(local.features)) return [];
  const scores = local.scores;
  const maxScore = Math.max(...scores);
  const weights = scores.map(score => Math.exp(score - maxScore));
  const weightSum = weights.reduce((sum, weight) => sum + weight, 0);
  const probabilities = task === 'wdl' ? weights.map(weight => weight / weightSum) :
    scores.map(score => 1 / (1 + Math.exp(-score)));
  if (!labels.every((label, i) => Math.abs(probabilities[i] - model.probabilities[label]) <= 1e-6)) return [];
  return local.features.every((feature): feature is Contribution =>
    typeof feature?.name === 'string' && /^[a-z][a-z0-9_]{0,79}$/.test(feature.name) &&
    numberVector(feature.contributions, labels.length)) ? local.features : [];
}

function factorName(name: string, home: string, away: string) {
  const labels: Record<string, string> = {
    away_goals_for_avg_5: away + ' · ' + tr('goals scored per match, last five'),
    away_opponent_strength_avg_5: away + ' · ' + tr('average opponent strength, last five matches'),
    away_season_ppg: away + ' · ' + tr('points per match this season'),
    away_venue_goals_against_avg_5: away + ' · ' + tr('goals conceded per match, last five away'),
    away_venue_goals_for_avg_5: away + ' · ' + tr('goals scored per match, last five away'),
    away_venue_ppg_5: away + ' · ' + tr('points per match, last five away'),
    home_venue_ppg_5: home + ' · ' + tr('points per match, last five at home'),
    season_ppg_diff: tr('Difference in season points per match between the teams'),
  };
  return labels[name] ?? name.replaceAll('_', ' ');
}

function focusHistoryOnReturn(section: HTMLElement | null) {
  if (section && window.location.hash === '#prediction-history') section.focus();
}

type ExplanationProps = {record: SavedForecast; home: string; away: string};

function RecordExplanation({record, home, away}: ExplanationProps) {
  const [task, setTask] = useState<keyof SavedForecast['models']>('wdl');
  const [choice, setChoice] = useState('');
  const [loaded, setLoaded] = useState<{task: ClassifierTask; rows: Contribution[]} | null>(null);
  useEffect(() => {
    if (task === 'goals') return;
    const controller = new AbortController();
    async function load(classifier: ClassifierTask) {
      try {
        const url = '/api/v1/saved-predictions/' + encodeURIComponent(record.record_id) + '/explanations/' + classifier;
        const response = await fetch(url, {signal: controller.signal, cache: 'no-store', headers: {Accept: 'application/json'}});
        const rows = response.ok ? readContributions(await response.json(), record, classifier) : [];
        if (!controller.signal.aborted) setLoaded({task: classifier, rows});
      } catch {
        if (!controller.signal.aborted) setLoaded({task: classifier, rows: []});
      }
    }
    void load(task);
    return () => controller.abort();
  }, [record, task]);
  const model = record.models[task];
  const names: Record<string, string> = {H: home + ' win', D: 'Draw', A: away + ' win',
    Under: '0–2 goals in total', Over: '3 or more goals in total'};
  const options = task === 'goals' ? [] : Object.entries(record.models[task].probabilities);
  const selected = options.find(([key]) => key === choice) ?? [...options].sort((a,b) => b[1] - a[1])[0];
  const outcome = task !== 'goals' ? classifierLabels[task].findIndex(label => label === selected?.[0]) : -1;
  const factors = loaded?.task === task && outcome >= 0 ? loaded.rows.map(row => ({
    name: row.name, value: row.contributions[outcome],
  })).sort((a,b) => Math.abs(b.value) - Math.abs(a.value)).slice(0,3) : [];
  const line = record.models.goals.scoreline;
  return <div className="record-explanation">
    <div className="explanation-controls"><label>{tr("Prediction task")} <select value={task} onChange={e => {setTask(e.target.value as typeof task); setChoice('');}}>
      {Object.entries(taskNames).map(([key, name]) => <option key={key} value={key}>{tr(name)}</option>)}
    </select></label>
    {selected && <fieldset><legend>{tr("Explain outcome")}</legend>{options.map(([key]) =>
      <button type="button" aria-pressed={key === selected[0]} key={key} onClick={() => setChoice(key)}>{tr(names[key])}</button>)}</fieldset>}</div>
    <div className="explanation-overview"><div className="explained-probability">
      <h2>{selected ? tr(names[selected[0]]) : home + ' ' + line.home + '–' + line.away + ' ' + away}</h2>
      <strong>{percent.format(selected ? selected[1] : line.probability)}</strong>
      <p>{language === 'zh' ? '每100次中预计出现约 ' : language === 'ms' ? 'Anggaran ' : 'The model estimated about '}{Math.round((selected ? selected[1] : line.probability) * 100)}{language === 'zh' ? ' 次。' : language === 'ms' ? ' kali dalam 100 percubaan.' : selected ? ' chances in 100 for this outcome.' : ' chances in 100 for this exact score.'}</p>
    </div><section className="forecast-factors"><h2>{task === 'goals' ? tr('Why this scoreline?') : tr('What shaped this estimate?')}</h2>
      {task === 'goals' && <p>{tr("The model estimates goals for each team, then compares the possible final scores. This scoreline had the highest individual chance. All other scores together accounted for")} {percent.format(1-line.probability)}.</p>}
      {selected && factors.length ? <>
        <p>{tr("Compared with a typical match in training, these inputs moved the model’s score for")} <strong>{tr(names[selected[0]])}</strong>{tr(". The largest influence comes first.")}</p>
        <ul>{factors.map(({name, value}) => <li key={name}>
          <span>{factorName(name, home, away)}</span>
          <strong>{value > 0 ? tr('↑ Pushed the score up') : value < 0 ? tr('↓ Pulled the score down') : tr('No change')}</strong>
        </li>)}</ul>
      </> : <p>{task === 'goals' ? tr('A factor breakdown for this exact score is unavailable.') : tr('A factor breakdown is unavailable for this saved output.')}</p>}
    </section></div>
    {task === 'ou' && <p>{tr("Over 2.5 means the teams score at least three goals between them. Under 2.5 covers zero, one or two.")}</p>}
    {task === 'wdl' && <p>{tr("Last-five averages are unavailable for this saved forecast.")}</p>}
    <details className="forecast-model-details"><summary>{tr("Model and SHAP details")}</summary>
    <dl>
      {selected && <><dt>{tr("Percentage")}</dt><dd>{selected[1].toFixed(6)} × 100 ≈ {percent.format(selected[1])}</dd></>}
      <dt>{tr("Generated")}</dt><dd>{clock.format(new Date(record.generated_at))}</dd>
      <dt>{tr("Model")}</dt><dd>{model.model_id}</dd>
      <dt>{tr("Version")}</dt><dd>{model.version_id ?? tr('Not recorded in this snapshot')}</dd>
      <dt>{tr("Output")}</dt><dd>{task === 'goals' ? tr('Poisson scoreline probability') : model.processing === 'sigmoid' ? tr('Sigmoid-calibrated probability') : tr('Raw classifier probability')}</dd>
      <dt>{tr("Model artifact (SHA-256)")}</dt><dd className="source-code">{model.artifact_sha256 ?? tr("Not recorded in this snapshot")}</dd>
      <dt>{tr("Forecast record")}</dt><dd className="source-code">{record.record_id}</dd>
    </dl>
    {factors.length ? <table className="forecast-form"><caption>{tr("Signed contributions in")} {task === 'wdl' ? tr('model-score units') : tr('log-odds units')}</caption>
      <thead><tr><th scope="col">{tr("Input")}</th><th scope="col">{tr("Contribution")}</th></tr></thead>
      <tbody>{factors.map(({name, value}) => <tr key={name}><th scope="row">{factorName(name, home, away)}</th>
        <td>{value > 0 ? '+' : ''}{value.toFixed(4)}</td></tr>)}</tbody></table> :
      <p>{tr("No SHAP contributions for this output are available here.")}</p>}
    </details>
  </div>;
}

export function ForecastExplanationPage({record, home, away, backHref}: ExplanationProps & {backHref: string}) {
  return <section className="public-scorebook detail-scorebook">
    <a className="back-link text-button" href={backHref}>{tr("← Back to prediction history")}</a>
    <h1 className="scorebook-title">{tr("Prediction explanation")}</h1>
    <p className="explanation-record"><strong>{home} vs {away}</strong> {tr("· Saved")} <time dateTime={record.saved_at}>{clock.format(new Date(record.saved_at))}</time></p>
    <RecordExplanation key={record.record_id} record={record} home={home} away={away}/>
  </section>;
}

export function MatchForecast({records, available, home, away, homeGoals, awayGoals, detailHref}: {
  detailHref: string;
  records: SavedForecast[]; available: boolean; home: string; away: string; homeGoals: number | null; awayGoals: number | null;
}) {
  const history = [...records].sort((a, b) => Date.parse(b.saved_at) - Date.parse(a.saved_at));
  const record = history[0];
  const final = homeGoals !== null && awayGoals !== null;
  const scoreline = record?.models.goals.scoreline;
  return <section className="match-forecast" aria-labelledby="forecast-title">
    <header><h2 id="forecast-title">{tr("Pre-match forecast")}</h2>{record && <span className="badge badge-subtle">{tr("Saved development preview")}</span>}</header>
    {!available ? <p>{tr("Saved forecasts could not be checked. Reload to try again.")}</p> :
      !record ? <p>{final ? tr('No saved pre-match forecast for this match.') : tr('Forecast not available yet.')}</p> : <>
        <p className="forecast-time">{tr("Saved")} <time dateTime={record.saved_at}>{clock.format(new Date(record.saved_at))}</time></p>
        <div className="forecast-markets">
          <Market explainChance title={taskNames.wdl} probabilities={record.models.wdl.probabilities}
            labels={[[ 'H', home + ' win' ],['D','Draw'],['A',away + ' win']]}/>
          <Market title={tr("Total goals")} probabilities={record.models.ou.probabilities}
            labels={[['Over','Over 2.5 goals'],['Under','Under 2.5 goals']]} note={tr("Over 2.5 means 3 or more goals between the two teams.")}/>
          {scoreline && <section className="scoreline-strip"><h3>{tr("Most likely exact score")}</h3>
            <span>{home} <strong>{scoreline.home}–{scoreline.away}</strong> {away}</span>
            <strong>{percent.format(scoreline.probability)}</strong><p>{tr("Chance of this exact final score.")}</p></section>}
        </div>
        <section id="prediction-history" ref={focusHistoryOnReturn} tabIndex={-1} aria-labelledby="history-title" className="prediction-history"><h2 id="history-title">{tr("Prediction history")}</h2>
          <table><thead><tr>{[['Saved before kick-off', 'Saved'], [home + ' win', 'Home win'], ['Draw', 'Draw'],
            [away + ' win', 'Away win'], ['Explanation', 'Explain']].map(([full, short]) => <th key={full} scope="col">
              <span className="history-full-label">{tr(full)}</span><span className="history-short-label" aria-hidden="true">{tr(short)}</span></th>)}</tr></thead>
          <tbody>{history.map(r => <tr key={r.record_id}><th scope="row"><time dateTime={r.saved_at}>{clock.format(new Date(r.saved_at))}</time></th>
            {outcomeKeys.map(key => <td key={key}>{percent.format(r.models.wdl.probabilities[key])}</td>)}
            <td><a href={detailHref + '&forecast=' + encodeURIComponent(r.record_id)} aria-label={'Explanation for forecast saved ' + clock.format(new Date(r.saved_at))}>›</a></td></tr>)}</tbody>
          </table></section>
      </>}
  </section>;
}
