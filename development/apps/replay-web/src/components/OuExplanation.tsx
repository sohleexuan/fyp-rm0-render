import {useEffect,useRef,useState} from 'react';
import {getOuExplanation,OU_SHAP_REASONS} from '../api/ou-explanation';
import type {OuExplanation as Explanation} from '../api/ou-explanation';
import type {SavedRecord} from '../api/development-history';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {utcLabel} from '../api/upcoming';
import {globalFactors,localFactors,WDL_FEATURE_LANGUAGE as language} from './wdl-feature-language';
import './wdl-explanation.css';

const events=['Under','Over'];
const signed=(n:number)=>`${n>0?'+':''}${n}`;
type Feature=NonNullable<Explanation['explanation']>['local']['features'][number];
export function ouFactorSentence(name:string,n:number,event:string){
  return n===0?`${language[name].label} had zero grouped contribution to ${event} calibrated log odds relative to the retained training reference.`
    :`${language[name].label} contributed ${n>0?'positively':'negatively'} to ${event} calibrated log odds relative to the retained training reference.`;
}
function FeatureLabel({name}:{name:string}){
  const f=language[name];return <><span>{f.label}</span><code className="wdl-feature-name">{name}</code><small className="wdl-feature-description">{f.description} Unit: {f.unit}.</small></>;
}
function MainFactors({features,axis}:{features:Feature[];axis:number}){
  const ranked=localFactors(features,axis);
  function list(items:Feature[],positive:boolean){
    const label=positive?'Positive OU contributors':'Negative OU contributors';
    return <section aria-label={label} className="wdl-factor-group"><h6>{positive?'Positive contributors':'Negative contributors'}</h6>
      {items.length?<ol>{items.map(f=><li key={f.name}><strong className={positive?'wdl-positive':'wdl-negative'}>{signed(f.contributions[axis])}</strong>
        <p>{ouFactorSentence(f.name,f.contributions[axis],events[axis])}</p>
        <p className="small">Retained input: {f.value===null?'Missing — fitted preprocessing and its missing indicator are included in this grouped contribution.':`${f.value} ${language[f.name].unit}.`}</p>
      </li>)}</ol>:<p>No {positive?'positive':'negative'} grouped contributions for {events[axis]} calibrated log odds.</p>}
    </section>;
  }
  return <section aria-label="OU main contributing factors" className="wdl-main-factors"><h5>Main contributing factors</h5>
    <p>Strongest signed grouped contributions to {events[axis]} calibrated log odds, relative to the retained training reference. Up to three positive and three negative factors; all 21 remain below.</p>
    <p className="small">Ranked using retained precision; exact ties follow original C feature order. {ranked.positiveCount} positive, {ranked.negativeCount} negative, {ranked.zeroCount} exactly zero. Zeros stay in the table and are omitted from directional lists. No small nonzero contribution is treated as zero.</p>
    <div className="wdl-factor-columns">{list(ranked.positive,true)}{list(ranked.negative,false)}</div>
    <p className="small">Attribution describes this retained input against this reference. It is not a causal effect or a claim about changing an input. Contributions are not probability percentage points; sigmoid is never applied separately to contributions.</p>
  </section>;
}
export function OuExplanation({record}:{record:SavedRecord}){
  const [data,setData]=useState<Explanation|null>(null),[loading,setLoading]=useState(false),[error,setError]=useState('');
  const [axis,setAxis]=useState(1),[view,setView]=useState<'local'|'global'>('local');const pending=useRef<AbortController|null>(null);
  useEffect(()=>{setData(null);setError('');setLoading(false);setAxis(1);setView('local');return()=>pending.current?.abort();},[record.record_id,record.content_sha256]);
  useProtectedPreviewSession(loading||data!==null,()=>{pending.current?.abort();setData(null);setLoading(false);setError('Administrator session ended. Sign in again to read explanations.');});
  async function load(){
    pending.current?.abort();const controller=new AbortController();pending.current=controller;setData(null);setError('');setLoading(true);
    try{const result=await getOuExplanation(record,controller.signal);if(!controller.signal.aborted)setData(result);}
    catch(failure){if(!controller.signal.aborted)setError(failure instanceof Error?failure.message:'The explanation could not be read.');}
    finally{if(!controller.signal.aborted)setLoading(false);}
  }
  const e=data?.explanation;
  return <section className="wdl-explanation ou-explanation" aria-label="Retained OU SHAP explanation">
    <div className="wdl-explanation-heading"><div><p className="section-label">FR24–26 / RETAINED O/U SHAP</p><h4>O/U 2.5 feature contributions</h4></div><strong>Development preview / Not publishable</strong></div>
    <p>This on-demand read-only section uses retained post-hoc evidence. It does not load a model or compute SHAP. Under means 0–2 total goals; Over means 3 or more total goals.</p>
    <button type="button" disabled={loading} onClick={()=>void load()}>{loading?'Loading retained O/U explanation…':data?'Reload retained O/U explanation':'Load retained O/U explanation'}</button>
    {loading&&<p role="status">Reading retained O/U explanation…</p>}{error&&<p role="alert">{error}</p>}
    {data&&data.state!=='available'&&<p role="status">{OU_SHAP_REASONS[data.reason_code! as keyof typeof OU_SHAP_REASONS]}</p>}
    <p className="small">This section covers O/U only. WDL and Poisson explanations have their own retained sections. The original strict snapshot has not passed.</p>
    {e&&<>
      <p><strong>{e.model_id}</strong> · Sigmoid-calibrated classifier · SHAP {e.shap_version} LinearExplainer · Independent masker · Identity link.</p>
      <p>Explained target: the selected event’s <strong>calibrated log odds</strong>. This is distinct from the raw base-classifier margin and the saved probability. Baseline + signed grouped contributions = explained log odds. Sigmoid of the complete score agrees with the unchanged saved probability.</p>
      <p>Over-versus-Under log odds were explained once. Under uses the complete negation of Over, including baseline and every contribution; it is not a second independent SHAP computation.</p>
      <div className="wdl-explanation-controls"><label>Explained O/U event<select value={axis} onChange={event=>setAxis(Number(event.target.value))}>{events.map((event,i)=><option key={event} value={i}>{event}</option>)}</select></label>
        <label>O/U explanation view<select value={view} onChange={event=>setView(event.target.value as 'local'|'global')}><option value="local">Local saved match</option><option value="global">Global training reference</option></select></label></div>
      <p>Original prediction: {utcLabel(e.local.generated_at_utc)}<br/>Original save: {utcLabel(e.local.saved_at_utc)}<br/>Post-hoc explanation: {utcLabel(e.computed_at_utc)}</p>
      {view==='local'?<div aria-label="Local OU log-odds explanation">
        <div className="wdl-score-summary"><p>Reference baseline<strong>{signed(e.local.baselines[axis])}</strong></p><span aria-hidden="true">+</span><p>Signed contributions<strong>{signed(e.local.features.reduce((sum,f)=>sum+f.contributions[axis],0))}</strong></p><span aria-hidden="true">=</span><p>Explained log odds<strong>{signed(e.local.scores[axis])}</strong></p></div>
        <p>Unchanged saved {events[axis]} probability: {e.local.saved_probabilities[axis]}. Probability is separate from the additive log-odds explanation.</p>
        <MainFactors features={e.local.features} axis={axis}/>
        <p className="small">All 21 original C features: signed value and missing-indicator channels are grouped before display. Missing inputs use fitted preprocessing; genuine zero remains zero. The four missing shot fields in the 27-column snapshot are outside OU C21. Values and contributions retain their precision.</p>
        <p className="small">Feature definitions use same-season EPL matches strictly before the target date. Points are 3/1/0 for win/draw/loss. Recent and venue windows contain up to five available matches, with venue filtered before taking the last five. Averages reset each season. Input units differ from SHAP log-odds units.</p>
        <div className="table-region" role="region" aria-label="All local OU SHAP contributions" tabIndex={0}><table><caption>{events[axis]} · 21 signed grouped log-odds contributions</caption><thead><tr><th scope="col">Input feature and definition</th><th scope="col">Original value</th><th scope="col">Missing</th><th scope="col">Calibrated log-odds contribution</th></tr></thead><tbody>{e.local.features.map(f=><tr key={f.name}><th scope="row"><FeatureLabel name={f.name}/></th><td>{f.value??'Missing'}</td><td>{f.missing?'Yes':'No'}</td><td className={f.contributions[axis]<0?'wdl-negative':f.contributions[axis]>0?'wdl-positive':undefined}>{signed(f.contributions[axis])}</td></tr>)}</tbody></table></div>
      </div>:<div aria-label="Global OU training-reference explanation">
        <p><strong>N=3040 · 2015/16–2022/23</strong><br/>{e.global.first_match_date}–{e.global.last_match_date}: captured training match dates, not publication times.</p>
        <p className="small">All 3,040 captured rows are both background and explained cohort.<br/>Background SHA-256: {e.background_sha256}</p>
        <p><code>mean(abs(phi_value + phi_missing))</code> per feature and event. Signed grouping precedes absolute value and averaging. Equal Under/Over magnitudes follow from complete sign negation, not independently computed explanations.</p>
        <p>All 21 features are ranked strongest first for {events[axis]}; exact ties use original C order. Global magnitudes have no signed direction and do not measure predictive performance.</p>
        <div className="table-region" role="region" aria-label="Global OU SHAP importance" tabIndex={0}><table><caption>{events[axis]} · Training-reference mean absolute grouped SHAP</caption><thead><tr><th scope="col">Rank</th><th scope="col">Feature and definition</th><th scope="col">Mean absolute log-odds contribution</th></tr></thead><tbody>{globalFactors(e.global.features,axis).map((f,i)=><tr key={f.name}><td>{i+1}</td><th scope="row"><FeatureLabel name={f.name}/></th><td>{f.importance[axis]}</td></tr>)}</tbody></table></div>
      </div>}
      <details><summary>O/U evidence identities and limitations</summary><p>Model SHA-256: {e.model_sha256}<br/>Preprocessing SHA-256: {e.preprocessing_sha256}<br/>Background SHA-256: {e.background_sha256}<br/>Input SHA-256: {e.local.raw_input_sha256}<br/>Snapshot SHA-256: {e.local.snapshot_sha256}</p>
        <ul>{e.limitations.map(text=><li key={text}>{text}</li>)}</ul><p>Retained grouping, additivity, affine calibration and whole-score sigmoid checks use absolute tolerance {e.absolute_tolerance}, relative tolerance zero. Comparison with saved probabilities uses the existing 1e-6 probability tolerance. Strict snapshot, publishability and saved outputs are unchanged.</p></details>
    </>}
  </section>;
}
