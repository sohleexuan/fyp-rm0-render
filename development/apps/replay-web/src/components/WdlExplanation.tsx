import {useEffect,useRef,useState} from 'react';
import {getWdlExplanation,SHAP_REASONS} from '../api/wdl-explanation';
import type {WdlExplanation as Explanation} from '../api/wdl-explanation';
import type {SavedRecord} from '../api/development-history';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {utcLabel} from '../api/upcoming';
import {factorSentence,globalFactors,localFactors,WDL_FEATURE_LANGUAGE} from './wdl-feature-language';
import type {LocalFeature} from './wdl-feature-language';
import './wdl-explanation.css';

const classes=['Home (H)','Draw (D)','Away (A)'];
const classNames=['Home','Draw','Away'];
const signed=(n:number)=>`${n>0?'+':''}${n.toPrecision(9)}`;
const featureScope='Feature definitions: same-season EPL history strictly before the target match date. Points use 3 for a win, 1 for a draw and 0 for a loss. “Recent” means up to five available matches; venue history is filtered to home or away before taking its last five. All averages reset each season.';

function FeatureLabel({name}:{name:string}){
  const feature=WDL_FEATURE_LANGUAGE[name];
  return <><span>{feature.label}</span><code className="wdl-feature-name">{name}</code><small className="wdl-feature-description">{feature.description} Unit: {feature.unit}.</small></>;
}

function MainFactors({features,axis}:{features:LocalFeature[];axis:number}){
  const factors=localFactors(features,axis);
  function list(items:LocalFeature[],positive:boolean){
    const label=positive?'Positive contributors':'Negative contributors';
    return <section aria-label={label} className="wdl-factor-group"><h6>{label}</h6>
      {items.length?<ol>{items.map(f=><li key={f.name}>
        <strong className={positive?'wdl-positive':'wdl-negative'}>{signed(f.contributions[axis])}</strong>
        <p>{factorSentence(f.name,f.contributions[axis],classNames[axis])}</p>
        <p className="small">Retained input: {f.value===null?'Missing — the model’s fitted preprocessing and missing indicator are included in this grouped contribution.':`${f.value} ${WDL_FEATURE_LANGUAGE[f.name].unit}.`}</p>
      </li>)}</ol>:<p>No {positive?'positive':'negative'} grouped contributions for the {classNames[axis]} class.</p>}
    </section>;
  }
  return <section aria-label="Main contributing factors" className="wdl-main-factors">
    <h5>Main contributing factors</h5><p>Strongest signed grouped contributions to the {classNames[axis]} class score, relative to the retained training reference. Showing up to three positive and three negative factors; all 21 remain in the table.</p>
    <p className="small">Ranked by absolute contribution using retained precision. Exact ties follow original C feature order. {factors.positiveCount} positive, {factors.negativeCount} negative, {factors.zeroCount} exactly zero. Zero contributions are omitted from directional lists and retained in the full table; no small nonzero value is treated as zero.</p>
    <div className="wdl-factor-columns">{list(factors.positive,true)}{list(factors.negative,false)}</div>
    <p className="small">This describes how the saved input was attributed by the model against this background. It does not show what would happen if an input changed. Individual contributions are not converted to probabilities.</p>
  </section>;
}
export function WdlExplanation({record}:{record:SavedRecord}){
  const [data,setData]=useState<Explanation|null>(null),[loading,setLoading]=useState(false),[error,setError]=useState('');
  const [axis,setAxis]=useState(0),[view,setView]=useState<'local'|'global'>('local');const pending=useRef<AbortController|null>(null);
  useEffect(()=>{setData(null);setError('');setLoading(false);setAxis(0);setView('local');return()=>pending.current?.abort();},[record.record_id,record.content_sha256]);
  useProtectedPreviewSession(loading||data!==null,()=>{pending.current?.abort();setData(null);setLoading(false);setError('Administrator session ended. Sign in again to read explanations.');});
  async function load(){
    pending.current?.abort();const c=new AbortController();pending.current=c;setData(null);setError('');setLoading(true);
    try{const result=await getWdlExplanation(record,c.signal);if(!c.signal.aborted)setData(result);}
    catch(failure){if(!c.signal.aborted)setError(failure instanceof Error?failure.message:'The explanation could not be read.');}
    finally{if(!c.signal.aborted)setLoading(false);}
  }
  const e=data?.explanation;
  return <section className="wdl-explanation" aria-label="Retained WDL SHAP explanation">
    <div className="wdl-explanation-heading"><div><p className="section-label">FR24–26 / RETAINED WDL SHAP</p><h4>WDL feature contributions</h4></div><strong>Development preview / Not publishable</strong></div>
    <p>This read-only view uses retained post-hoc evidence. It does not run a model or compute SHAP.</p>
    <button type="button" disabled={loading} onClick={()=>void load()}>{loading?'Loading retained WDL explanation…':data?'Reload retained WDL explanation':'Load retained WDL explanation'}</button>
    {loading&&<p role="status">Reading retained explanation…</p>}{error&&<p role="alert">{error}</p>}
    {data&&data.state!=='available'&&<p role="status">{SHAP_REASONS[data.reason_code!]}</p>}
    <p className="small">This section contains WDL explanations only. Retained O/U and Poisson explanations have their own sections. The original strict snapshot has not passed.</p>
    {e&&<>
      <p><strong>{e.model_id}</strong> · Raw classifier · SHAP {e.shap_version} LinearExplainer · Independent masker · Identity link.</p>
      <p>Scale: <strong>dimensionless multinomial class score</strong>. Positive and negative contributions change the selected class score relative to this reference. They are not probability percentage points, Home-versus-rest log odds or causal effects.</p>
      <div className="wdl-explanation-controls"><label>Explained class<select value={axis} onChange={event=>setAxis(Number(event.target.value))}>{classes.map((c,i)=><option key={c} value={i}>{c}</option>)}</select></label>
        <label>Explanation view<select value={view} onChange={event=>setView(event.target.value as 'local'|'global')}><option value="local">Local saved match</option><option value="global">Global training reference</option></select></label></div>
      <p>Original prediction: {utcLabel(e.local.generated_at_utc)}<br/>Original save: {utcLabel(e.local.saved_at_utc)}<br/>Post-hoc explanation: {utcLabel(e.computed_at_utc)}</p>
      {view==='local'?<div aria-label="Local class-score explanation">
        <div className="wdl-score-summary"><p>Reference baseline<strong>{signed(e.local.baselines[axis])}</strong></p><span aria-hidden="true">+</span><p>Signed contributions<strong>{signed(e.local.features.reduce((s,f)=>s+f.contributions[axis],0))}</strong></p><span aria-hidden="true">=</span><p>Explained score<strong>{signed(e.local.scores[axis])}</strong></p></div>
        <MainFactors features={e.local.features} axis={axis}/>
        <p className="small">All 21 original C features appear below. Each contribution adds its value channel and missing indicator with their signs. Display rounding does not change retained values. Missing inputs use the model's fitted preprocessing; a real zero remains zero. Missing shot fields in the 27-column snapshot are outside WDL C21.</p>
        <p className="small">{featureScope}</p>
        <div className="table-region" role="region" aria-label="All local SHAP contributions" tabIndex={0}><table><caption>{classes[axis]} · 21 signed grouped SHAP contributions</caption><thead><tr><th scope="col">Input feature and definition</th><th scope="col">Original value</th><th scope="col">Missing</th><th scope="col">Class-score contribution</th></tr></thead><tbody>{e.local.features.map(f=><tr key={f.name}><th scope="row"><FeatureLabel name={f.name}/></th><td>{f.value??'Missing'}</td><td>{f.missing?'Yes':'No'}</td><td className={f.contributions[axis]<0?'wdl-negative':f.contributions[axis]>0?'wdl-positive':undefined}>{signed(f.contributions[axis])}</td></tr>)}</tbody></table></div>
      </div>:<div aria-label="Global training-reference explanation">
        <p><strong>N=3040 · 2015/16–2022/23</strong><br/>{e.global.first_match_date}–{e.global.last_match_date}: captured training match dates.</p>
        <p className="small">All 3,040 captured rows are both the background and the explained cohort.<br/>Background SHA-256: {e.background_sha256}</p>
        <p>Class-specific <code>mean(abs(phi_value + phi_missing))</code>. Signed grouping happens before absolute value and averaging. These magnitudes describe training-only retrospective model behavior, not direction or predictive performance.</p>
        <p className="small">{featureScope}</p>
        <p className="small">All 21 features are ordered strongest magnitude first for {classNames[axis]}. Exact ties follow original C feature order. Rank is descriptive only; global magnitudes have no positive or negative direction. Input units in the definitions differ from the class-score units of SHAP.</p>
        <div className="table-region" role="region" aria-label="Global SHAP importance" tabIndex={0}><table><caption>{classes[axis]} · Training-reference mean absolute grouped SHAP</caption><thead><tr><th scope="col">Rank</th><th scope="col">Feature and definition</th><th scope="col">Mean absolute class-score contribution</th></tr></thead><tbody>{globalFactors(e.global.features,axis).map((f,i)=><tr key={f.name}><td>{i+1}</td><th scope="row"><FeatureLabel name={f.name}/></th><td>{f.importance[axis].toPrecision(9)}</td></tr>)}</tbody></table></div>
      </div>}
      <details><summary>Evidence identities and limitations</summary><p>Model SHA-256: {e.model_sha256}<br/>Preprocessing SHA-256: {e.preprocessing_sha256}<br/>Background SHA-256: {e.background_sha256}<br/>Input SHA-256: {e.local.raw_input_sha256}</p><ul>{e.limitations.map(text=><li key={text}>{text}</li>)}</ul><p>All 3,040 reference rows were retained. Library/formula/additivity checks passed with absolute tolerance {e.absolute_tolerance}, relative tolerance zero. Strict snapshot and publishability remain unchanged.</p></details>
    </>}
  </section>;
}
