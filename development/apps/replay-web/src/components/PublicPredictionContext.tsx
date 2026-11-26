import {useEffect,useRef,useState} from 'react';
import {getPublicCalibration,PUBLIC_TASK_NAMES,publicPredictionReason} from '../api/public-predictions';
import type {PublicCalibration,PublicCalibrationTask,PublicPrediction} from '../api/public-predictions';
import {comparisonCells,TeamFeatureComparisonTables} from './TeamFeatureComparisonTables';

function RecordedTime({value}:{value:string|null}){
  return value===null?<span>Unknown — not retained or invalid</span>:<time dateTime={value}>{value}</time>;
}
export function PublicTeamComparison({record}:{record:PublicPrediction}){
  const context=record.comparison,features=record.input.features;
  const values=comparisonCells(context.configuration_version==='increment-1-v1'?{
    feature_names:features.map(f=>f.name),feature_values:features.map(f=>f.value),missing_features:features.filter(f=>f.missing).map(f=>f.name),
  }:undefined);
  const missing=[...values.values()].filter(c=>c.kind==='missing').length;
  return <section className="panel retained-team-comparison" aria-label="Saved team feature comparison">
    <h3>Team feature comparison</h3>
    <p>Compare both teams using the recorded cutoff below when it is retained and consistent. Unavailable timing remains unknown. Labels and units share the same feature definitions. Values are the saved inputs before fitted imputation or scaling; no features or differences are recalculated.</p>
    <p role="status">{context.timing_state==='inconsistent'?'Recorded timing is inconsistent.':context.timing_state==='unknown'?'The common pre-match cutoff is not fully verified.':'Recorded common prediction cutoff.'} {missing>0?`${missing} comparison cells retain missing values.`:''}</p>
    {context.configuration_version!=='increment-1-v1'&&<p role="status">The saved configuration is not covered by these feature definitions. Comparison values are unavailable.</p>}
    <dl className="evidence-times">
      <div><dt>Common recorded input cutoff (UTC)</dt><dd><RecordedTime value={context.input_cutoff_at_utc}/></dd></div>
      <div><dt>Original prediction generated (UTC)</dt><dd><RecordedTime value={record.generated_at_utc}/></dd></div>
      <div><dt>Original record saved (UTC)</dt><dd><RecordedTime value={record.saved_at_utc}/></dd></div>
      <div><dt>Kickoff recorded at generation (UTC)</dt><dd><RecordedTime value={record.fixture.kickoff_at_utc}/></dd></div>
      <div><dt>Recorded data fetched (UTC)</dt><dd><RecordedTime value={context.data_fetched_at_utc}/></dd></div>
    </dl>
    <p className="small public-identities">Dataset: {context.dataset_version??'Unknown'} · Configuration: {context.configuration_version??'Unknown'}. Recorded cutoff, generation, saving, kickoff and source publication are distinct. These times do not prove source authenticity or historical availability. Higher feature values are not universally better.</p>
    <TeamFeatureComparisonTables values={values} homeName={record.fixture.home_team.name} awayName={record.fixture.away_team.name} stage="history"/>
  </section>;
}

export function PublicLimitationNotice({record}:{record:PublicPrediction}){
  const context=record.limitation_context;
  return <section className="panel evidence-notice" aria-label="Saved prediction uncertainty and data completeness">
    <h3>Understanding this saved prediction</h3>
    <ul>
      <li>Probabilities are model estimates. A higher probability does not guarantee the result. Expected goals are scoring rates, not a promised score.</li>
      <li>Sigmoid processing alone does not demonstrate good calibration or accuracy. Retrospective assessment does not guarantee performance for this match.</li>
      <li>Feature contributions describe model behaviour relative to a reference. They are not causal effects or evidence of what would happen if an input were changed.</li>
    </ul>
    <p>{context.missing_shots===null?'Shot-input completeness is unknown.':`${context.missing_shots.length} of the 4 named shot fields are retained as missing.`} Missing means no value was retained; a genuine zero is a recorded numeric value.</p>
    <ul aria-label="Saved model input completeness">{context.tasks.map(t=><li key={t.task}>
      <strong>{PUBLIC_TASK_NAMES[t.task]}:</strong> {t.feature_set===null?'Selected feature configuration is unverified; field counts and shot relevance are unknown.':<>
        {t.feature_set} · {t.counts?`${t.counts.fields} configured fields; ${t.counts.numeric} numeric, including ${t.counts.zero} genuine zeros; ${t.counts.missing} retained missing.`:'Field counts are unavailable.'} {t.feature_set==='C21'?'The four shot fields are not direct inputs to this selected model.':'The four shot fields are included in this selected model.'}
        {t.fitted_missing_handling_recorded?' Its saved execution recorded fitted missing-value handling; the raw missing values remain missing. This does not establish predictive quality.':t.counts?.missing?' Successful fitted missing-value handling is not established by this notice.':''}
      </>}
    </li>)}</ul>
    <p>{context.supplementary.included_in_selected_models===false?'Player availability, referee, weather and news inputs are not included in these selected feature sets.':'Supplementary-feature inclusion is unverified for these configurations.'} Whether this information was available is unknown/unverified; this page does not check sources or confirm that information was absent.</p>
    <p className="small">Retained generation-time cutoff: <RecordedTime value={context.input_cutoff_at_utc}/>. Completeness counts describe named saved fields, not source coverage, freshness, quality, calibration or prediction eligibility. Opponent-adjusted inputs remain in the full saved-input table but are outside the selected C21/CS25 configurations.</p>
    <p><strong>Development preview / Not publishable.</strong> {record.snapshot_checks_passed
      ? 'The strict snapshot checks passed before this prediction was saved.'
      : 'The original strict-snapshot checks have not passed. Valid processing or an available explanation does not establish eligibility or guarantee an outcome.'}</p>
    <details><summary>Retained prediction limitations</summary><ul>{record.limitations.map(s=><li key={s}>{s}</li>)}</ul><p>No confidence score, uncertainty interval or performance estimate is inferred from missing-field counts.</p></details>
  </section>;
}

const METRICS:Record<string,string>={log_loss:'Log Loss',accuracy:'Accuracy',macro_f1:'Macro-F1',brier:'Brier Score',f1:'Over F1',roc_auc:'ROC AUC'};
const exact=(value:number|null|undefined)=>value===null||value===undefined?'Unknown':String(value);
function CalibrationTaskInfo({task,data}:{task:PublicCalibrationTask;data:PublicCalibration}){
  const [event,setEvent]=useState(task.events[0]?.event??'');
  if(task.state!=='matched')return <section aria-label={`${PUBLIC_TASK_NAMES[task.task]} calibration evaluation`}><h4>{PUBLIC_TASK_NAMES[task.task]}</h4><p role="status">{publicPredictionReason(task.reason_code!)}</p></section>;
  const chosen=task.events.find(e=>e.event===event)??task.events[0];
  const raw=task.variants[0],sigmoid=task.variants[1];
  return <section aria-label={`${PUBLIC_TASK_NAMES[task.task]} calibration evaluation`}>
    <h4>{PUBLIC_TASK_NAMES[task.task]} corresponding assessment</h4>
    <p className="public-identities">Saved version: <code>{task.model.version_id}</code><br/>Selected model: <code>{task.model.model_id}</code> · Processing: {task.model.processing}</p>
    <p>{task.model.processing==='raw'?'The matched retrospective selection evidence supports retaining this raw configuration.':'The saved classifier probabilities already include the retained sigmoid mapping.'} No probability is recalibrated or transformed by this view. Matching an assessment does not establish good calibration or guarantee outcomes.</p>
    <div className="table-region"><table><caption>{PUBLIC_TASK_NAMES[task.task]} retained comparison · N={data.assessment!.rows}</caption><thead><tr><th scope="col">Metric</th><th scope="col">Raw{raw.selected?' · selected':''}</th><th scope="col">Sigmoid{sigmoid.selected?' · selected':''}</th></tr></thead><tbody>{Object.keys(raw.metrics).filter(k=>k!=='roc_auc_reason').map(k=><tr key={k}><th scope="row">{METRICS[k]}</th><td>{exact(raw.metrics[k as keyof typeof raw.metrics])}</td><td>{exact(sigmoid.metrics[k as keyof typeof sigmoid.metrics])}</td></tr>)}</tbody></table></div>
    <details><summary>{PUBLIC_TASK_NAMES[task.task]} retained reliability bins</summary>
      <label>{PUBLIC_TASK_NAMES[task.task]} calibration event<select value={chosen.event} onChange={e=>setEvent(e.target.value)}>{task.events.map(e=><option key={e.event} value={e.event}>{e.label}</option>)}</select></label>
      <p>{chosen.label}: {chosen.meaning}. {chosen.positive_count} observed events / {data.assessment!.rows} assessed matches.</p>
      <div className="table-region" role="region" aria-label={`${PUBLIC_TASK_NAMES[task.task]} retained reliability bins`} tabIndex={0}><table><caption>Ten equal-width retained bins · empty bins kept</caption><thead><tr><th scope="col">Interval</th><th scope="col">Raw N</th><th scope="col">Raw mean P</th><th scope="col">Raw observed</th><th scope="col">Sigmoid N</th><th scope="col">Sigmoid mean P</th><th scope="col">Sigmoid observed</th></tr></thead><tbody>{raw.bins[chosen.event].map((b,i)=><tr key={b.bin}><th scope="row">[{b.lower.toFixed(1)}, {b.upper.toFixed(1)}{b.upper_inclusive?']':')'}</th>{task.variants.map(v=>{const row=v.bins[chosen.event][i];return <BinCells key={v.variant} count={row.count} mean={row.mean_probability} observed={row.observed_frequency}/>;})}</tr>)}</tbody></table></div>
      <p className="small">Null empty-bin coordinates mean no observations. Bins are retained values; there is no smoothing, rebinning or new assessment.</p>
    </details>
  </section>;
}
function BinCells({count,mean,observed}:{count:number;mean:number|null;observed:number|null}){return <><td>{count}</td><td>{mean===null?'Not observed':String(mean)}</td><td>{observed===null?'Not observed':String(observed)}</td></>;}

export function PublicCalibrationContext({record}:{record:PublicPrediction}){
  const [data,setData]=useState<PublicCalibration|null>(null),[loading,setLoading]=useState(false),[error,setError]=useState('');
  const pending=useRef<AbortController|null>(null),sequence=useRef(0);
  useEffect(()=>{setData(null);setError('');setLoading(false);return()=>pending.current?.abort();},[record.record_id,record.content_sha256]);
  async function load(){
    pending.current?.abort();const controller=new AbortController();pending.current=controller;const token=++sequence.current;setData(null);setError('');setLoading(true);
    try{const value=await getPublicCalibration(record,controller.signal);if(!controller.signal.aborted&&token===sequence.current)setData(value);}
    catch(e){if(!controller.signal.aborted&&token===sequence.current)setError(e instanceof Error?e.message:'The corresponding assessment could not be read.');}
    finally{if(!controller.signal.aborted&&token===sequence.current)setLoading(false);}
  }
  return <section className="panel" aria-label="Saved probability processing and corresponding calibration">
    <h3>Saved probability processing and calibration</h3>
    <p>Raw or sigmoid processing belongs to the saved model version, not the current active model. The saved probabilities above remain unchanged. Under means no more than two total goals; Over means at least three.</p>
    <p>Classifier sigmoid calibration does not apply to Poisson expected-goal rates or goal distributions.</p>
    <button type="button" disabled={loading} onClick={()=>void load()}>{loading?'Reading corresponding calibration…':'Read corresponding calibration evaluation'}</button>
    {loading&&<p role="status">Reading the retained model-selection assessment…</p>}{error&&<p role="alert">{error}</p>}
    {data&&<>
      {data.reason_code&&<p role="status">{publicPredictionReason(data.reason_code)}</p>}
      {data.assessment&&<p>Retrospective dataset: {data.dataset_version}. Training reference: {data.training!.rows} rows ({data.training!.seasons.join(', ')}). Sigmoid fitting: {data.calibration!.rows} rows, {data.calibration!.recorded_first_date}–{data.calibration!.recorded_last_date}; later selection assessment: {data.assessment.rows} rows, {data.assessment.recorded_first_date}–{data.assessment.recorded_last_date}. Cutoff: {data.assessment.cutoff}.</p>}
      {data.tasks.map(task=><CalibrationTaskInfo key={`${record.record_id}-${record.content_sha256}-${task.task}-${task.state}`} task={task} data={data}/>)}
      <p className="small">Retrospective assessment dates describe recorded matches, not fitting, publication or activation timestamps. Those timestamps remain unknown. This is not independent final-test or prospective forecast performance; assessment and saved match input datasets are separate.</p>
      <ul aria-label="Calibration evidence limitations">{data.limitations.map(s=><li key={s}>{s}</li>)}</ul>
    </>}
  </section>;
}
