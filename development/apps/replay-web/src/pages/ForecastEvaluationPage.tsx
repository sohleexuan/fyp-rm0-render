import {useEffect,useRef,useState} from 'react';
import {getEvaluation} from '../api/forecast-evaluation';
import type {Evaluation,EvaluationQuery,Pipeline,Task} from '../api/forecast-evaluation';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {utcLabel} from '../api/upcoming';
import './forecast-evaluation.css';

const TASK_NAMES={wdl:'W/D/L classifier',ou:'O/U 2.5 classifier',goals:'Poisson goals'};
const METRIC_NAMES:Record<string,string>={accuracy:'Accuracy',macro_f1:'Macro-F1',f1_H:'Home-win F1',f1_D:'Draw F1',f1_A:'Away-win F1',log_loss:'Log Loss',brier:'Brier Score',home_mae:'Home goals MAE',away_mae:'Away goals MAE',overall_mae:'Overall goals MAE',home_rmse:'Home goals RMSE',away_rmse:'Away goals RMSE',home_poisson_deviance:'Home Poisson deviance',away_poisson_deviance:'Away Poisson deviance',mean_poisson_deviance:'Mean Poisson deviance',joint_nll:'Joint Poisson negative log likelihood (untruncated)'};
function initial():EvaluationQuery{const p=new URLSearchParams(location.search),task=p.get('task');return {task:task==='wdl'||task==='ou'||task==='goals'?task:null,pipeline_id:p.get('pipeline_id'),from:p.get('date_from'),to:p.get('date_to')};}
function queryUrl(q:EvaluationQuery){const p=new URLSearchParams({view:'forecast-evaluation'});if(q.task)p.set('task',q.task);if(q.pipeline_id)p.set('pipeline_id',q.pipeline_id);if(q.from)p.set('date_from',q.from);if(q.to)p.set('date_to',q.to);return `?${p}`;}
function pipelineLabel(p:Pipeline){return `${TASK_NAMES[p.task]} · ${p.model_id??'Unknown model'} · ${p.processing??'Unknown processing'} · ${p.artifact_sha256?.slice(0,12)??'No artifact evidence'} · ${p.feature_configuration_version??'Unknown configuration'}`;}

export function ForecastEvaluationPage(){
  const [query,setQuery]=useState<EvaluationQuery>(initial),[data,setData]=useState<Evaluation|null>(null),[options,setOptions]=useState<Pipeline[]>([]);
  const [loading,setLoading]=useState(false),[error,setError]=useState('');const pending=useRef<AbortController|null>(null);
  useProtectedPreviewSession(data!==null,()=>{pending.current?.abort();setData(null);setOptions([]);setLoading(false);setError('Administrator session ended or could not be confirmed. Please sign in again.');});
  useEffect(()=>{
    const controller=new AbortController();pending.current=controller;setData(null);setLoading(true);setError('');
    void getEvaluation(query,controller.signal).then(value=>{if(!controller.signal.aborted){setData(value);setOptions(value.pipeline_options);}})
      .catch(failure=>{if(!controller.signal.aborted)setError(failure instanceof Error?failure.message:'Forecast evaluation could not be read.');})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    return()=>controller.abort();
  },[query]);
  function change(next:EvaluationQuery){pending.current?.abort();setData(null);setError('');setQuery(next);window.history.replaceState(null,'',queryUrl(next));}
  useEffect(()=>{function restore(){pending.current?.abort();setData(null);setQuery(initial());}window.addEventListener('popstate',restore);return()=>window.removeEventListener('popstate',restore);},[]);
  return <section className="panel forecast-evaluation" aria-label="Saved forecast evaluation">
    <h2>Saved forecast evaluation</h2>
    <p><strong>Development preview / Not publishable</strong></p>
    <p>Performance from stored prospective forecasts and verified final results. Offline retrospective model evaluation is separate and is not included. General-user access is not implemented.</p>
    <div className="evaluation-filters">
      <label>Evaluation task <select value={query.task??''} onChange={e=>change({...query,task:(e.target.value||null) as Task|null,pipeline_id:null})}><option value="">All tasks</option>{Object.entries(TASK_NAMES).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></label>
      <label>Pipeline configuration <select value={query.pipeline_id??''} onChange={e=>change({...query,pipeline_id:e.target.value||null})}><option value="">All configurations</option>{options.filter(p=>!query.task||p.task===query.task).map(p=><option key={p.pipeline_id} value={p.pipeline_id}>{pipelineLabel(p)}</option>)}</select></label>
      <label>Generated from (UTC) <input type="date" value={query.from??''} onChange={e=>change({...query,from:e.target.value||null})}/></label>
      <label>Generated through (UTC) <input type="date" value={query.to??''} onChange={e=>change({...query,to:e.target.value||null})}/></label>
      <button type="button" onClick={()=>change({task:null,pipeline_id:null,from:null,to:null})}>Clear evaluation filters</button>
    </div>
    <p className="small">Period uses prediction generation completion in UTC, including the selected end date. It is not actual match completion or source publication time.</p>
    {loading&&<p role="status">Calculating saved forecast evaluation…</p>}
    {error&&<p role="alert">{error}</p>}
    {data&&<>
      {data.cohort==='synthetic_test_only'&&<p role="alert"><strong>SYNTHETIC TEST DTO — calculation example only. No real model execution or formal forecast performance.</strong></p>}
      <p>Calculated {utcLabel(data.computed_at_utc)} · Rules {data.rules.version}</p>
      <p>{data.selection_rule}</p><p className="small">{data.exclusion_count_basis}</p>
      {data.groups.length===0&&<p><strong>No eligible completed matches</strong></p>}
      {data.groups.map(group=><article className="panel" key={group.pipeline.pipeline_id} aria-label={`${TASK_NAMES[group.task]} performance`} style={{overflowWrap:'anywhere'}}>
        <h3>{TASK_NAMES[group.task]}</h3><p>{pipelineLabel(group.pipeline)}</p>
        <p className="small">Model artifact SHA-256: {group.pipeline.artifact_sha256??'Unknown'} · Pipeline {group.pipeline.pipeline_id}</p>
        <p>Eligible matches: {group.eligible_matches} · Excluded records: {group.excluded_records} ({group.excluded_matches} distinct matches) · Candidate records: {group.candidate_records}</p>
        <p>Generation period: {group.period.from??'All dates'} to {group.period.to??'All dates'} (UTC). Eligible observations: {group.period.observed_generation_from_utc?utcLabel(group.period.observed_generation_from_utc):'None'} to {group.period.observed_generation_to_utc?utcLabel(group.period.observed_generation_to_utc):'None'}.</p>
        {group.eligible_matches===0?<p><strong>No eligible completed matches</strong> — metrics are unavailable.</p>:<dl>{Object.entries(group.metrics).map(([name,value])=><div key={name}><dt>{METRIC_NAMES[name]}</dt><dd>{value===null?'Unavailable':name==='accuracy'?`${(value*100).toFixed(2)}%`:value.toFixed(6)}</dd></div>)}</dl>}
        {Object.keys(group.exclusion_reasons).length>0&&<details><summary>Exclusion reasons</summary><ul>{Object.entries(group.exclusion_reasons).map(([reason,count])=><li key={reason}>{data.exclusion_definitions[reason]} ({count} records)</li>)}</ul></details>}
        {group.samples.length>0&&<details><summary>Evaluated match trace</summary><ul>{group.samples.map(s=><li key={s.record_id}><a href={`?view=development-history&record=${s.record_id}`}>Match {s.provider_match_id} · Record {s.record_id}</a> · Generated {utcLabel(s.generated_at_utc)} · Input snapshot {s.input_snapshot_sha256} · Prediction {s.prediction_content_sha256} · Result {s.result_id}</li>)}</ul></details>}
      </article>)}
      <details><summary>Metric definitions and decision rules</summary><dl>{Object.entries(data.rules).filter(([key])=>!['version','reference'].includes(key)).map(([key,rule])=><div key={key}><dt>{key.replaceAll('_',' ')}</dt><dd>{rule}</dd></div>)}</dl></details>
    </>}
  </section>;
}
