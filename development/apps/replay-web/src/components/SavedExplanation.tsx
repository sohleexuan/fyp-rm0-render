import {useEffect,useRef,useState} from 'react';
import type {SavedRecord} from '../api/development-history';
import {requestSavedExplanation,savedExplanationReason,SAVED_EXPLANATION_NAMES} from '../api/saved-explanation';
import type {SavedExplanation as Explanation,SavedExplanationTask} from '../api/saved-explanation';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {utcLabel} from '../api/upcoming';
import './wdl-explanation.css';
import {POISSON_FEATURE_LANGUAGE,poissonLocalFactors,poissonGlobalFactors} from './poisson-feature-language';

const SCALES={wdl:'dimensionless multinomial class score',ou:'calibrated event log odds',goals:'log expected goals'};
const signed=(n:number)=>`${n>0?'+':''}${n.toPrecision(9)}`;
export function SavedExplanation({record,task}:{record:SavedRecord;task:SavedExplanationTask}){
  const [data,setData]=useState<Explanation|null>(null),[loading,setLoading]=useState(false),[error,setError]=useState('');
  const [axis,setAxis]=useState(0),[view,setView]=useState<'local'|'global'>('local');const pending=useRef<AbortController|null>(null);
  useEffect(()=>{setData(null);setLoading(false);setError('');setAxis(0);setView('local');return()=>pending.current?.abort();},[record.record_id,record.content_sha256,task]);
  useProtectedPreviewSession(loading||data!==null,()=>{pending.current?.abort();setData(null);setLoading(false);setError('Administrator session ended. Sign in again to read explanations.');});
  async function load(compute=false){
    pending.current?.abort();const controller=new AbortController();pending.current=controller;setData(null);setError('');setLoading(true);
    try{const result=await requestSavedExplanation(record,task,controller.signal,compute);if(!controller.signal.aborted)setData(result);}
    catch(failure){if(!controller.signal.aborted)setError(failure instanceof Error?failure.message:'The saved explanation request failed.');}
    finally{if(!controller.signal.aborted)setLoading(false);}
  }
  const name=SAVED_EXPLANATION_NAMES[task],e=data?.explanation;
  const factors=e?poissonLocalFactors(e.local.features,axis):null;
  return <section className="wdl-explanation" aria-label={`Saved ${name} version-bound explanation`}>
    <div className="wdl-explanation-heading"><div><p className="section-label">FR24–26 / SAVED {name} SHAP</p><h4>{name} explanation for this saved prediction</h4></div><strong>{record.document.local_strict_prediction ? 'Local strict forecast' : 'Development preview'} / Not publishable</strong></div>
    <p>Read or explicitly compute an explanation for this prediction’s saved model version and input snapshot. Computation uses its matching retained background; the original prediction stays unchanged.</p>
    <button type="button" disabled={loading} onClick={()=>void load()}>{loading?`Checking saved ${name} explanation…`:`Check saved ${name} explanation`}</button>
    {data?.compute_enabled&&data.state!=='available'&&<button type="button" disabled={loading} onClick={()=>void load(true)}>Compute saved {name} explanation</button>}
    {loading&&<p role="status">Checking the saved {name} explanation…</p>}{error&&<p role="alert">{error}</p>}
    {data&&data.state!=='available'&&<p role="status">{savedExplanationReason(data.reason_code!)}</p>}
    <p className="small">Scale: {SCALES[task]}. Contributions are not probability percentage points or causal effects.{task==='goals'?' Home and away use separate fitted log-rate outputs; these contributions do not explain derived scoreline, WDL or O/U probabilities.':task==='ou'?' The retained sigmoid is checked against its base classifier; the complete score reconstructs the saved probability. Under negates the complete Over explanation.':' Complete class scores are checked against the saved WDL probabilities.'}</p>
    {e&&<>
      <p><strong>Saved version: {e.binding.version_id}</strong><br/>Model version: {e.binding.model_version_id}<br/>Background SHA-256: {e.binding.background_sha256}</p>
      <p>Original prediction: {utcLabel(e.local.generated_at_utc)}<br/>Original save: {utcLabel(e.local.saved_at_utc)}<br/>Post-hoc explanation: {utcLabel(e.computed_at_utc)}</p>
      <div className="wdl-explanation-controls"><label>{name} explained target<select value={axis} onChange={event=>setAxis(Number(event.target.value))}>{e.labels.map((label,i)=><option key={label} value={i}>{label}</option>)}</select></label>
        <label>{name} saved explanation view<select value={view} onChange={event=>setView(event.target.value as 'local'|'global')}><option value="local">Local saved match</option><option value="global">Global model background</option></select></label></div>
      {view==='local'?<div role="region" aria-label={`Saved ${name} local contributions`}>
        <div className="wdl-score-summary"><p>Reference baseline<strong>{signed(e.local.baselines[axis])}</strong></p><span aria-hidden="true">+</span><p>Signed grouped contributions<strong>{signed(e.local.features.reduce((sum,f)=>sum+f.contributions[axis],0))}</strong></p><span aria-hidden="true">=</span><p>Explained {SCALES[task]}<strong>{signed(e.local.scores[axis])}</strong></p></div>
        {factors&&<div aria-label={`Saved ${name} influential features`}><h5>Largest signed contributions</h5>
          {[...factors.positive,...factors.negative].map(f=><p key={f.name}>{POISSON_FEATURE_LANGUAGE[f.name].label} contributed {f.contributions[axis]>0?'positively':'negatively'} ({signed(f.contributions[axis])}) to the {e.labels[axis]} {SCALES[task]} relative to this model’s background.</p>)}
          <p>{factors.zeroCount} features have zero grouped contribution. Missing inputs retain their fitted value and missing-indicator contributions.</p></div>}
        <div className="table-region" role="region" aria-label={`All saved ${name} SHAP contributions`} tabIndex={0}><table><caption>{e.labels[axis]} · {e.local.features.length} signed grouped contributions for this saved match</caption><thead><tr><th scope="col">Input feature</th><th scope="col">Saved value</th><th scope="col">Missing</th><th scope="col">{SCALES[task]} contribution</th></tr></thead><tbody>{e.local.features.map(f=><tr key={f.name}><th scope="row">{POISSON_FEATURE_LANGUAGE[f.name].label}<br/><code>{f.name}</code><p className="small">{POISSON_FEATURE_LANGUAGE[f.name].description} Unit: {POISSON_FEATURE_LANGUAGE[f.name].unit}.</p></th><td>{f.value??'Missing'}</td><td>{f.missing?'Yes':'No'}</td><td>{signed(f.contributions[axis])}</td></tr>)}</tbody></table></div>
      </div>:<div role="region" aria-label={`Saved ${name} global summary`}>
        <p><strong>N={e.global.rows} · {e.global.seasons.join(', ')}</strong><br/>{e.global.first_match_date}–{e.global.last_match_date}: recorded background dates.</p>
        <p>This summary belongs to saved model version {e.binding.version_id} and background {e.binding.background_sha256}. It describes that reference cohort, not this match’s direction or model performance.</p>
        <p className="small">{e.global.aggregation}. Signed value and missing channels are grouped before absolute values and averaging.</p>
        <div className="table-region" role="region" aria-label={`Saved ${name} global importance`} tabIndex={0}><table><caption>{e.labels[axis]} · Mean absolute grouped SHAP</caption><thead><tr><th scope="col">Feature</th><th scope="col">Mean absolute {SCALES[task]} contribution</th></tr></thead><tbody>{poissonGlobalFactors(e.global.features,axis).map(f=><tr key={f.name}><th scope="row">{POISSON_FEATURE_LANGUAGE[f.name].label}<br/><code>{f.name}</code></th><td>{f.importance[axis].toPrecision(9)}</td></tr>)}</tbody></table></div>
      </div>}
      <details><summary>{name} saved explanation evidence and limitations</summary><p>Saved document SHA-256: {e.binding.saved_document_sha256}<br/>Model artifact SHA-256: {e.binding.artifact_sha256}<br/>Configuration SHA-256: {e.binding.configuration_sha256}<br/>Input SHA-256: {e.binding.input_sha256}<br/>Version pin SHA-256: {e.binding.version_pin_sha256}</p><p>{e.method} {e.shap_version} · Absolute tolerance {e.absolute_tolerance}, relative tolerance zero.</p><ul>{e.limitations.map(text=><li key={text}>{text}</li>)}</ul></details>
    </>}
  </section>;
}
