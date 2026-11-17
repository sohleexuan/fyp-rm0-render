import {useEffect,useRef,useState} from 'react';
import {getPublicExplanation,getPublicPrediction,getPublicPredictions,PUBLIC_SCALES,PUBLIC_TASK_NAMES,PUBLIC_TASKS,publicPredictionReason} from '../api/public-predictions';
import type {PublicExplanation,PublicPrediction,PublicPredictionList,PublicTaskName} from '../api/public-predictions';
import {poissonGlobalFactors,poissonLocalFactors,POISSON_FEATURE_LANGUAGE} from '../components/poisson-feature-language';
import {PublicCalibrationContext,PublicLimitationNotice,PublicTeamComparison} from '../components/PublicPredictionContext';
import {PublicGoalDistribution} from '../components/PublicGoalDistribution';
import {utcLabel} from '../api/upcoming';
import '../components/wdl-explanation.css';
import './public-predictions.css';

const signed=(n:number)=>`${n>0?'+':''}${n.toPrecision(9)}`;
const featureName=(name:string)=>POISSON_FEATURE_LANGUAGE[name]?.label??name;

export function PublicExplanationPanel({record,task}:{record:PublicPrediction;task:PublicTaskName}){
  const [data,setData]=useState<PublicExplanation|null>(null),[loading,setLoading]=useState(false),[error,setError]=useState('');
  const [axis,setAxis]=useState(0),[view,setView]=useState<'local'|'global'>('local');
  const pending=useRef<AbortController|null>(null),sequence=useRef(0);
  useEffect(()=>{setData(null);setError('');setLoading(false);setAxis(0);setView('local');return()=>pending.current?.abort();},[record.record_id,record.content_sha256,task]);
  async function load(){
    pending.current?.abort();const controller=new AbortController();pending.current=controller;const token=++sequence.current;
    setData(null);setError('');setLoading(true);
    try{const value=await getPublicExplanation(record,task,controller.signal);if(!controller.signal.aborted&&token===sequence.current)setData(value);}
    catch(failure){if(!controller.signal.aborted&&token===sequence.current)setError(failure instanceof Error?failure.message:'The saved explanation could not be read.');}
    finally{if(!controller.signal.aborted&&token===sequence.current)setLoading(false);}
  }
  const name=PUBLIC_TASK_NAMES[task],e=data?.explanation;
  const factors=e?poissonLocalFactors(e.local.features,axis):null;
  return <section className="wdl-explanation" aria-label={`Public ${name} explanation`}>
    <h3>{name} explanation</h3>
    <p>Read an existing explanation for this saved prediction. Reading does not compute an explanation or generate a new prediction.</p>
    <button type="button" disabled={loading} onClick={()=>void load()}>{loading?'Reading explanation…':`Read saved ${name} explanation`}</button>
    {loading&&<p role="status">Reading the retained explanation…</p>}{error&&<p role="alert">{error}</p>}
    {data?.state==='unavailable'&&<p role="status">{publicPredictionReason(data.reason_code!)}</p>}
    <p className="small">Scale: {PUBLIC_SCALES[task]}. Contributions are not probability percentage points or causal effects.{task==='ou'?' Under negates the complete Over explanation. The complete score reconstructs the saved sigmoid-processed probability.':task==='goals'?' Home and away explain separate fitted goal rates; derived scoreline, WDL and O/U probabilities are not explained by these contributions.':' Complete class scores reconstruct the saved WDL probabilities.'}</p>
    {e&&<>
      <p className="public-identities">Saved model version: <code>{e.model.version_id}</code><br/>Model: <code>{e.model.model_id}</code> · Processing: {e.model.processing}<br/>Model version: <code>{e.model.model_version_id}</code><br/>Background SHA-256: <code>{e.background_sha256}</code></p>
      <p>Original prediction: {utcLabel(e.local.generated_at_utc)}<br/>Original save: {utcLabel(e.local.saved_at_utc)}<br/>Post-hoc explanation: {utcLabel(e.computed_at_utc)}</p>
      <div className="wdl-explanation-controls"><label>{name} explained target<select value={axis} onChange={event=>setAxis(Number(event.target.value))}>{e.labels.map((label,i)=><option key={label} value={i}>{label}</option>)}</select></label>
        <label>{name} explanation view<select value={view} onChange={event=>setView(event.target.value as 'local'|'global')}><option value="local">Local saved match</option><option value="global">Global model background</option></select></label></div>
      {view==='local'?<div role="region" aria-label={`Public ${name} local contributions`}>
        <p>Reference baseline <strong>{signed(e.local.baselines[axis])}</strong> + signed contributions <strong>{signed(e.local.features.reduce((sum,f)=>sum+f.contributions[axis],0))}</strong> = explained {PUBLIC_SCALES[task]} <strong>{signed(e.local.scores[axis])}</strong></p>
        <h4>Largest signed contributions</h4>
        {factors&&[...factors.positive,...factors.negative].map(f=><p key={f.name}>{featureName(f.name)} contributed {f.contributions[axis]>0?'positively':'negatively'} ({signed(f.contributions[axis])}) to the {e.labels[axis]} {PUBLIC_SCALES[task]} relative to this model’s background.</p>)}
        <p>{factors?.zeroCount} inputs have zero grouped contribution. Missing inputs retain their fitted value and missing-indicator contributions.</p>
        <div className="table-region" role="region" aria-label={`Public ${name} all contributions`} tabIndex={0}><table><caption>{e.labels[axis]} · {e.local.features.length} signed grouped contributions</caption><thead><tr><th>Input</th><th>Saved value</th><th>Missing</th><th>{PUBLIC_SCALES[task]} contribution</th></tr></thead><tbody>{e.local.features.map(f=><tr key={f.name}><th scope="row">{featureName(f.name)}<br/><code>{f.name}</code></th><td>{f.value??'Missing'}</td><td>{f.missing?'Yes':'No'}</td><td>{signed(f.contributions[axis])}</td></tr>)}</tbody></table></div>
      </div>:<div role="region" aria-label={`Public ${name} global summary`}>
        <p><strong>N={e.global.rows} · {e.global.seasons.join(', ')}</strong><br/>{e.global.first_match_date}–{e.global.last_match_date}: recorded background dates.</p>
        <p>This summary belongs to model version {e.model.version_id} and background {e.background_sha256}. It describes that reference cohort, not this match’s direction or model performance.</p>
        <p className="small">{e.global.aggregation}. Value and missing channels are grouped before absolute values and averaging.</p>
        <div className="table-region" role="region" aria-label={`Public ${name} global importance`} tabIndex={0}><table><caption>{e.labels[axis]} · Mean absolute grouped SHAP</caption><thead><tr><th>Input</th><th>Mean absolute {PUBLIC_SCALES[task]} contribution</th></tr></thead><tbody>{poissonGlobalFactors(e.global.features,axis).map(f=><tr key={f.name}><th scope="row">{featureName(f.name)}<br/><code>{f.name}</code></th><td>{f.importance[axis].toPrecision(9)}</td></tr>)}</tbody></table></div>
      </div>}
      <details><summary>Explanation method and limitations</summary><p>{e.method} {e.shap_version} · Absolute tolerance {e.absolute_tolerance}, relative tolerance zero.</p><ul>{e.limitations.map(s=><li key={s}>{s}</li>)}</ul></details>
    </>}
  </section>;
}

function PredictionDetail({record}:{record:PublicPrediction}){
  const [task,setTask]=useState<PublicTaskName>('wdl');
  return <article aria-label="Saved prediction details">
    <h3>{record.fixture.home_team.name} v {record.fixture.away_team.name}</h3>
    <p>Season {record.fixture.season_label} · Kickoff recorded at generation: {utcLabel(record.fixture.kickoff_at_utc)}<br/>Original prediction: {utcLabel(record.generated_at_utc)}<br/>Original save: {utcLabel(record.saved_at_utc)}</p>
    <PublicLimitationNotice record={record}/>
    <div className="public-prediction-outputs">{PUBLIC_TASKS.map(t=>{const item=record.tasks[t],o=item.output;return <section key={t} aria-label={`Saved ${PUBLIC_TASK_NAMES[t]} output`}><h4>{PUBLIC_TASK_NAMES[t]} saved output</h4><p className="public-identities">Model: <code>{item.model.model_id}</code><br/>Version: <code>{item.model.version_id}</code><br/>Processing: {item.model.processing}</p>{item.status==='unavailable'?<p>Prediction output unavailable for this task.</p>:o&&'probabilities'in o?<ul>{o.labels.map((label,i)=><li key={label}>{label}{t==='ou'?' 2.5 goals':''}: {(o.probabilities[i]*100).toFixed(2)}%</li>)}</ul>:o&&'expected_home_goals'in o?<><p>Expected goals: home {o.expected_home_goals.toPrecision(6)} · away {o.expected_away_goals.toPrecision(6)}</p><ol>{o.top_scorelines.map(s=><li key={`${s.home_goals}-${s.away_goals}`}>{s.home_goals}–{s.away_goals}: {(s.probability*100).toFixed(2)}%</li>)}</ol><PublicGoalDistribution value={o.goal_distribution} homeTeam={record.fixture.home_team.name} awayTeam={record.fixture.away_team.name}/></>:null}</section>;})}</div>
    <PublicCalibrationContext key={`calibration-${record.record_id}-${record.content_sha256}`} record={record}/>
    <PublicTeamComparison record={record}/>
    <label>Explanation task<select value={task} onChange={event=>setTask(event.target.value as PublicTaskName)}>{PUBLIC_TASKS.map(t=><option key={t} value={t}>{PUBLIC_TASK_NAMES[t]}</option>)}</select></label>
    <PublicExplanationPanel key={`${record.record_id}-${record.content_sha256}-${task}`} record={record} task={task}/>
    <details><summary>Original saved input values</summary><div className="table-region"><table><thead><tr><th>Input</th><th>Value</th><th>Missing</th></tr></thead><tbody>{record.input.features.map(f=><tr key={f.name}><th scope="row">{featureName(f.name)}<br/><code>{f.name}</code></th><td>{f.value??'Missing'}</td><td>{f.missing?'Yes':'No'}</td></tr>)}</tbody></table></div></details>
  </article>;
}

export function PublicPredictionsPage(){
  const [list,setList]=useState<PublicPredictionList|null>(null),[selected,setSelected]=useState<string|null>(null),[record,setRecord]=useState<PublicPrediction|null>(null),[error,setError]=useState('');
  const [detailError,setDetailError]=useState(''),[revision,setRevision]=useState(0);
  useEffect(()=>{const controller=new AbortController();void getPublicPredictions(controller.signal).then(value=>{if(!controller.signal.aborted)setList(value);}).catch(e=>{if(!controller.signal.aborted)setError(e instanceof Error?e.message:'The saved predictions could not be read.');});return()=>controller.abort();},[revision]);
  useEffect(()=>{if(!selected)return;const controller=new AbortController();void getPublicPrediction(selected,controller.signal).then(value=>{if(!controller.signal.aborted)setRecord(value);}).catch(e=>{if(!controller.signal.aborted)setDetailError(e instanceof Error?e.message:'The saved prediction could not be read.');});return()=>controller.abort();},[selected]);
  function select(id:string){if(id===selected)return;setRecord(null);setDetailError('');setSelected(id);}
  return <section className="public-predictions" aria-label="Saved predictions"><h2>Saved predictions</h2>
    <p>Read saved model outputs and existing explanations. Only records explicitly selected for general viewing appear here. No sign-in is required.</p>
    <p><strong>Development preview / Not publishable.</strong> These historical snapshots are not current forecasts. Reading does not refresh sources, run models or change predictions.</p>
    <button type="button" onClick={()=>{setSelected(null);setRecord(null);setList(null);setError('');setDetailError('');setRevision(n=>n+1);}}>Reload saved predictions</button>
    {error&&<p role="alert">{error}</p>}{!list&&!error&&<p role="status">Reading saved predictions…</p>}
    {list&&<><p>{list.items.length} record(s) available for general viewing.</p>{list.items.length===0&&<p>No saved predictions are currently available for general viewing.</p>}{list.unavailable_count>0&&<p role="status">Some configured records could not be verified for display.</p>}<ul className="public-prediction-list">{list.items.map(item=><li key={item.record_id}><button type="button" aria-pressed={selected===item.record_id} onClick={()=>select(item.record_id)}>{item.fixture.home_team.name} v {item.fixture.away_team.name} · Saved {utcLabel(item.saved_at_utc)}</button></li>)}</ul></>}
    {selected&&(!record||record.record_id!==selected)&&!detailError&&<p role="status">Reading this saved prediction…</p>}{detailError&&<p role="alert">{detailError}</p>}
    {record?.record_id===selected&&<PredictionDetail key={`${record.record_id}-${record.content_sha256}`} record={record}/>}
  </section>;
}
