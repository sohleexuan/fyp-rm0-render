import {useEffect,useState} from 'react';
import {getForecastResults,getPublicForecastEvaluation} from '../api/public-forecast';
import type {ForecastResults} from '../api/public-forecast';
import type {Evaluation,EvaluationQuery,Task} from '../api/forecast-evaluation';
import {utcLabel} from '../api/upcoming';
import {PublicGoalDistribution} from '../components/PublicGoalDistribution';
import './forecast-evaluation.css';

const TASKS={wdl:'W/D/L classifier',ou:'O/U 2.5 classifier',goals:'Poisson goals'};
const METRICS:Record<string,string>={accuracy:'Accuracy',macro_f1:'Macro-F1',f1_H:'Home-win F1',f1_D:'Draw F1',f1_A:'Away-win F1',log_loss:'Log Loss',brier:'Brier Score',home_mae:'Home goals MAE',away_mae:'Away goals MAE',overall_mae:'Overall goals MAE',home_rmse:'Home goals RMSE',away_rmse:'Away goals RMSE',home_poisson_deviance:'Home Poisson deviance',away_poisson_deviance:'Away Poisson deviance',mean_poisson_deviance:'Mean Poisson deviance',joint_nll:'Joint Poisson NLL'};
function initial():EvaluationQuery{const p=new URLSearchParams(location.search),task=p.get('task');return {task:task==='wdl'||task==='ou'||task==='goals'?task:null,pipeline_id:p.get('pipeline_id'),from:p.get('date_from'),to:p.get('date_to')};}
function pipelineLabel(p:Evaluation['pipeline_options'][number]){return `${TASKS[p.task]} · ${p.model_id??'Unknown model'} · ${p.processing??'Unknown processing'} · ${p.artifact_sha256?.slice(0,12)??'Unknown artifact'} · ${p.feature_configuration_version??'Unknown configuration'}`;}

export function PublicForecastPage(){
  const [results,setResults]=useState<ForecastResults|null>(null),[data,setData]=useState<Evaluation|null>(null),[query,setQuery]=useState(initial),[error,setError]=useState(''),[resultError,setResultError]=useState('');
  useEffect(()=>{const c=new AbortController();void getForecastResults(c.signal).then(v=>{if(!c.signal.aborted)setResults(v);}).catch(e=>{if(!c.signal.aborted)setResultError(e instanceof Error?e.message:'Saved results could not be read.');});return()=>c.abort();},[]);
  useEffect(()=>{const c=new AbortController();void getPublicForecastEvaluation(query,c.signal).then(v=>{if(!c.signal.aborted)setData(v);}).catch(e=>{if(!c.signal.aborted)setError(e instanceof Error?e.message:'Evaluation could not be read.');});return()=>c.abort();},[query]);
  useEffect(()=>{function restore(){setData(null);setError('');setQuery(initial());}window.addEventListener('popstate',restore);return()=>window.removeEventListener('popstate',restore);},[]);
  function change(next:EvaluationQuery){setData(null);setError('');setQuery(next);const p=new URLSearchParams({view:'public-forecast-evaluation'});if(next.task)p.set('task',next.task);if(next.pipeline_id)p.set('pipeline_id',next.pipeline_id);if(next.from)p.set('date_from',next.from);if(next.to)p.set('date_to',next.to);history.replaceState(null,'',`?${p}`);}
  return <section className="panel forecast-evaluation" aria-label="Public saved forecast results and evaluation">
    <h2>Saved forecast results and performance</h2>
    <p><strong>Development preview / Not publishable.</strong> No sign-in is required. This view uses saved forecasts explicitly selected for general viewing and verified final results. Reading changes no prediction, input, model or source.</p>
    <p>Evaluation includes only forecasts saved before the adopted result-source kickoff. Awaiting results and failed or unknown timing remain excluded. Retrospective model-selection and calibration assessments are separate and are not included. Original model-version associations remain unknown where they were not saved.</p>
    <section aria-label="Saved forecast result associations"><h3>Saved forecasts and final results</h3>
      {resultError&&<p role="alert">{resultError}</p>}{!results&&!resultError&&<p role="status">Reading saved results…</p>}
      {results&&<><p>{results.items.length} admitted saved forecast(s). {results.unavailable_count>0?`${results.unavailable_count} configured record(s) could not be verified.`:''}</p>{results.items.length===0&&<p>No saved forecast results are currently available for general viewing.</p>}
        {results.items.map(r=><article className="panel" key={r.record_id} aria-label={`Result for ${r.fixture.home_team.name} v ${r.fixture.away_team.name}`}>
          <h4>{r.fixture.home_team.name} v {r.fixture.away_team.name}</h4>
          <p>Original generation: {utcLabel(r.generated_at_utc)} · Original save: {utcLabel(r.saved_at_utc)}<br/>Kickoff recorded at generation: {utcLabel(r.fixture.kickoff_at_utc)}</p>
          <p><strong>{r.result_status.state==='verified_result_linked'?'Verified final result linked':r.result_status.state==='result_conflict'?'Result conflict — review required':'Awaiting verified final result'}</strong>{r.result_status.result&&<> · Final score {r.result_status.result.home_goals}–{r.result_status.result.away_goals}<br/>Actual WDL: {r.result_status.result.actual_wdl} ({r.result_status.result.actual_wdl==='H'?'Home win':r.result_status.result.actual_wdl==='A'?'Away win':'Draw'}) · Actual O/U 2.5: {r.result_status.result.actual_ou_2_5}<br/>Adopted source kickoff: {r.result_status.result.source_kickoff_at_utc?utcLabel(r.result_status.result.source_kickoff_at_utc):'Unknown'} · Result linked: {utcLabel(r.result_status.result.linked_at_utc)}</>}</p>
          <p>Evaluation eligibility: {r.result_status.evaluation_eligibility.state}. Timing: {r.result_status.evaluation_eligibility.timing_state}.{r.result_status.evaluation_eligibility.reason_codes.length>0&&<> Reasons: {r.result_status.evaluation_eligibility.reason_codes.join(', ')}.</>}</p>
          {r.tasks.map(t=><div key={t.task}><p>{TASKS[t.task]} · {t.model_id} · {t.processing} · Original model version: unknown.{t.output_state==='available'&&t.output&&('probabilities'in t.output?<> Saved probabilities: {t.output.labels.map((label,i)=>`${label} ${(t.output as {probabilities:number[]}).probabilities[i].toPrecision(9)}`).join(' · ')}.</>:<> Saved expected goals: home {t.output.expected_home_goals.toPrecision(9)}, away {t.output.expected_away_goals.toPrecision(9)}.</>)}{t.output_state==='unavailable'&&<> Output unavailable ({t.reason_code}).</>}</p>{t.task==='goals'&&t.output_state==='available'&&t.output&&'expected_home_goals'in t.output&&<PublicGoalDistribution value={t.output.goal_distribution} homeTeam={r.fixture.home_team.name} awayTeam={r.fixture.away_team.name}/>}</div>)}
          <details><summary>Original record and artifact evidence</summary><p>Record {r.record_id}<br/>Prediction SHA-256: {r.content_sha256}</p>{r.tasks.map(t=><p key={t.task}>{TASKS[t.task]} artifact SHA-256: {t.artifact_sha256}</p>)}</details>
        </article>)}</>}
    </section>
    <section aria-label="Public saved forecast evaluation"><h3>Prospective forecast evaluation</h3>
      <div className="evaluation-filters">
        <label>Evaluation task<select value={query.task??''} onChange={e=>change({...query,task:(e.target.value||null) as Task|null,pipeline_id:null})}><option value="">All tasks</option>{Object.entries(TASKS).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        <label>Pipeline configuration<select value={query.pipeline_id??''} onChange={e=>change({...query,pipeline_id:e.target.value||null})}><option value="">All configurations</option>{data?.pipeline_options.filter(p=>!query.task||p.task===query.task).map(p=><option key={p.pipeline_id} value={p.pipeline_id}>{pipelineLabel(p)}</option>)}</select></label>
        <label>Generated from (UTC)<input type="date" value={query.from??''} onChange={e=>change({...query,from:e.target.value||null})}/></label>
        <label>Generated through (UTC)<input type="date" value={query.to??''} onChange={e=>change({...query,to:e.target.value||null})}/></label>
        <button type="button" onClick={()=>change({task:null,pipeline_id:null,from:null,to:null})}>Clear evaluation filters</button>
      </div>
      <p className="small">Period uses prediction generation completion in UTC, including the selected end date. It is separate from source kickoff and result-link times. Counts refer only to records admitted to this view.</p>
      {error&&<p role="alert">{error}</p>}{!data&&!error&&<p role="status">Reading forecast evaluation…</p>}
      {data&&<><p>Calculated {utcLabel(data.computed_at_utc)} · Rules {data.rules.version}</p><p>{data.selection_rule}</p><p className="small">{data.exclusion_count_basis}</p>
        {!data.has_eligible_samples&&<p><strong>No eligible completed matches</strong> — metrics are unavailable.</p>}
        {data.groups.map(g=><article className="panel" key={g.pipeline.pipeline_id} aria-label={`Public ${TASKS[g.task]} performance`}><h4>{TASKS[g.task]}</h4><p>{pipelineLabel(g.pipeline)}</p>
          <p>Eligible matches: {g.eligible_matches} · Excluded records: {g.excluded_records} ({g.excluded_matches} distinct matches) · Candidate records: {g.candidate_records}</p>
          <p>Generation period: {g.period.from??'All dates'} to {g.period.to??'All dates'} (UTC). Eligible observations: {g.period.observed_generation_from_utc?utcLabel(g.period.observed_generation_from_utc):'None'} to {g.period.observed_generation_to_utc?utcLabel(g.period.observed_generation_to_utc):'None'}.</p>
          {g.eligible_matches===0?<p>No eligible completed matches — metrics are unavailable.</p>:<dl>{Object.entries(g.metrics).map(([name,value])=><div key={name}><dt>{METRICS[name]??name}</dt><dd>{value===null?'Unavailable':name==='accuracy'?`${(value*100).toFixed(2)}%`:value.toPrecision(9)}</dd></div>)}</dl>}
          {Object.keys(g.exclusion_reasons).length>0&&<details><summary>Exclusion reasons</summary><ul>{Object.entries(g.exclusion_reasons).map(([code,n])=><li key={code}>{data.exclusion_definitions[code]} ({n} records)</li>)}</ul></details>}
          {g.samples.length>0&&<details><summary>Evaluated match trace</summary>{g.samples.map(s=><p key={s.record_id}>Match {s.provider_match_id} · Record {s.record_id}<br/>Generated {utcLabel(s.generated_at_utc)} · Saved {utcLabel(s.saved_at_utc)}<br/>Input snapshot SHA-256: {s.input_snapshot_sha256}<br/>Prediction SHA-256: {s.prediction_content_sha256}<br/>Result {s.result_id}</p>)}</details>}
        </article>)}
        <details><summary>Metric definitions and decision rules</summary><dl>{Object.entries(data.rules).filter(([k])=>!['version','reference'].includes(k)).map(([k,v])=><div key={k}><dt>{k.replaceAll('_',' ')}</dt><dd>{v}</dd></div>)}</dl></details>
      </>}
    </section>
  </section>;
}
