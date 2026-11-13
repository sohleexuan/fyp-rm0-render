import {useEffect,useRef,useState} from 'react';
import {getPoissonExplanation,POISSON_SHAP_REASONS} from '../api/poisson-explanation';
import type {PoissonExplanation as Explanation} from '../api/poisson-explanation';
import type {SavedRecord} from '../api/development-history';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {utcLabel} from '../api/upcoming';
import {poissonLocalFactors,poissonGlobalFactors,poissonFactorSentence,POISSON_FEATURE_LANGUAGE as language} from './poisson-feature-language';
import './wdl-explanation.css';

const targets=['Home','Away'],roles=['home_goals','away_goals'] as const;
const signed=(n:number)=>`${n>0?'+':''}${n}`;
type Feature=NonNullable<Explanation['explanation']>['local']['features'][number];
function FeatureLabel({name}:{name:string}){
  const f=language[name];return <><span>{f.label}</span><code className="wdl-feature-name">{name}</code><small className="wdl-feature-description">{f.description} Unit: {f.unit}.</small></>;
}
function MainFactors({features,axis}:{features:Feature[];axis:number}){
  const ranked=poissonLocalFactors(features,axis);
  function list(items:Feature[],positive:boolean){
    return <section aria-label={positive?'Positive Poisson contributors':'Negative Poisson contributors'} className="wdl-factor-group"><h6>{positive?'Positive contributors':'Negative contributors'}</h6>
      {items.length?<ol>{items.map(f=><li key={f.name}><strong className={positive?'wdl-positive':'wdl-negative'}>{signed(f.contributions[axis])}</strong>
        <p>{poissonFactorSentence(f.name,f.contributions[axis],targets[axis])}</p>
        <p className="small">Retained input: {f.value===null?'Missing — fitted imputation and its unscaled missing indicator are included in this grouped contribution.':`${f.value} ${language[f.name].unit}.`}</p>
      </li>)}</ol>:<p>No {positive?'positive':'negative'} grouped contributions for {targets[axis]} log expected goals.</p>}
    </section>;
  }
  return <section aria-label="Poisson main contributing factors" className="wdl-main-factors"><h5>Main contributing factors</h5>
    <p>Strongest signed grouped contributions to {targets[axis]} log expected goals relative to the retained training reference. Up to three positive and three negative factors; all 25 remain below.</p>
    <p className="small">Ranked using retained precision; exact ties use explicit CS25 order, including the four shot features. {ranked.positiveCount} positive, {ranked.negativeCount} negative, {ranked.zeroCount} exactly zero. Zero contributions remain in the full table, outside directional lists. No small nonzero contribution is treated as zero.</p>
    <div className="wdl-factor-columns">{list(ranked.positive,true)}{list(ranked.negative,false)}</div>
    <p className="small">These are attributions against this reference, not additive goals, probability percentage points, causal effects or predictions of an intervention. Individual contributions are not exponentiated and presented as additive goals.</p>
  </section>;
}
export function PoissonExplanation({record}:{record:SavedRecord}){
  const [data,setData]=useState<Explanation|null>(null),[loading,setLoading]=useState(false),[error,setError]=useState('');
  const [axis,setAxis]=useState(0),[view,setView]=useState<'local'|'global'>('local');const pending=useRef<AbortController|null>(null);
  useEffect(()=>{setData(null);setError('');setLoading(false);setAxis(0);setView('local');return()=>pending.current?.abort();},[record.record_id,record.content_sha256]);
  useProtectedPreviewSession(loading||data!==null,()=>{pending.current?.abort();setData(null);setLoading(false);setError('Administrator session ended. Sign in again to read explanations.');});
  async function load(){
    pending.current?.abort();const controller=new AbortController();pending.current=controller;setData(null);setError('');setLoading(true);
    try{const result=await getPoissonExplanation(record,controller.signal);if(!controller.signal.aborted)setData(result);}
    catch(failure){if(!controller.signal.aborted)setError(failure instanceof Error?failure.message:'The explanation could not be read.');}
    finally{if(!controller.signal.aborted)setLoading(false);}
  }
  const e=data?.explanation;
  return <section className="wdl-explanation poisson-explanation" aria-label="Retained Poisson SHAP explanation">
    <div className="wdl-explanation-heading"><div><p className="section-label">FR24–26 / RETAINED POISSON SHAP</p><h4>Expected-goals feature contributions</h4></div><strong>Development preview / Not publishable</strong></div>
    <p>This on-demand read-only section uses retained post-hoc evidence. It does not load a model, run inference or compute SHAP.</p>
    <button type="button" disabled={loading} onClick={()=>void load()}>{loading?'Loading retained Poisson explanation…':data?'Reload retained Poisson explanation':'Load retained Poisson explanation'}</button>
    {loading&&<p role="status">Reading retained Poisson explanation…</p>}{error&&<p role="alert">{error}</p>}
    {data&&data.state!=='available'&&<p role="status">{POISSON_SHAP_REASONS[data.reason_code!]}</p>}
    <p className="small">This section covers the retained Poisson goal-rate explanations only. WDL and O/U have their own sections. The original strict snapshot has not passed.</p>
    {e&&<>
      <p><strong>{e.model_id}</strong> · Raw Poisson pipelines · SHAP {e.shap_version} LinearExplainer · Independent masker · Identity link.</p>
      <p>Explained target: <strong>log expected goals</strong> for the selected team. Home and away are independent fitted outputs, not complementary classes or sign-negated explanations. Each uses its own fitted preprocessing and retained background.</p>
      <p>The baseline is an expectation on the log-rate scale. Its exponential is not the mean reference predicted rate. These explanations do not explain derived WDL, O/U or scoreline probabilities.</p>
      <div className="wdl-explanation-controls"><label>Explained goal-rate target<select value={axis} onChange={event=>setAxis(Number(event.target.value))}>{targets.map((target,i)=><option key={target} value={i}>{target} expected goals</option>)}</select></label>
        <label>Poisson explanation view<select value={view} onChange={event=>setView(event.target.value as 'local'|'global')}><option value="local">Local saved match</option><option value="global">Global training reference</option></select></label></div>
      <p>Original prediction: {utcLabel(e.local.generated_at_utc)}<br/>Original save: {utcLabel(e.local.saved_at_utc)}<br/>Post-hoc explanation: {utcLabel(e.computed_at_utc)}</p>
      {view==='local'?<div aria-label="Local Poisson log-rate explanation">
        <div className="wdl-score-summary"><p>Reference baseline<strong>{signed(e.local.baselines[axis])}</strong></p><span aria-hidden="true">+</span><p>Signed grouped contributions<strong>{signed(e.local.features.reduce((sum,f)=>sum+f.contributions[axis],0))}</strong></p><span aria-hidden="true">=</span><p>Explained log expected goals<strong>{signed(e.local.scores[axis])}</strong></p></div>
        <p>Unchanged saved {targets[axis]} expected-goal rate: <strong>{e.local.saved_rates[axis]}</strong> goals per game. Exponentiating the complete reconstructed score recovers the rate: <code>exp({e.local.reconstructed_scores[axis]}) = {e.local.reconstructed_rates[axis]}</code>.</p>
        <MainFactors features={e.local.features} axis={axis}/>
        <p className="small">All 25 original CS features are shown in configured order. Each grouped contribution adds value and missing-indicator channels with signs. Fitted preprocessing handles missing inputs; genuine zero stays zero. The four local shot inputs remain missing. CS25 is projected by name from the 27-column snapshot; opponent-adjusted fields are excluded.</p>
        <p className="small">Definitions use same-season EPL history strictly before the target date. Recent windows contain up to five matches, home and away; venue windows filter venue first. Shot averages require every selected observation; missing observations are not skipped or backfilled. Values and averages reset each season. Input units differ from SHAP log-rate units.</p>
        <div className="table-region" role="region" aria-label="All local Poisson SHAP contributions" tabIndex={0}><table><caption>{targets[axis]} · 25 signed grouped log-rate contributions</caption><thead><tr><th scope="col">Input feature and definition</th><th scope="col">Original value</th><th scope="col">Missing</th><th scope="col">Log expected-goals contribution</th></tr></thead><tbody>{e.local.features.map(f=><tr key={f.name}><th scope="row"><FeatureLabel name={f.name}/></th><td>{f.value??'Missing'}</td><td>{f.missing?'Yes':'No'}</td><td className={f.contributions[axis]<0?'wdl-negative':f.contributions[axis]>0?'wdl-positive':undefined}>{signed(f.contributions[axis])}</td></tr>)}</tbody></table></div>
      </div>:<div aria-label="Global Poisson training-reference explanation">
        <p><strong>N=3040 · 2015/16–2022/23</strong><br/>{e.global.first_match_date}–{e.global.last_match_date}: captured training match dates, not publication times.</p>
        <p className="small">All 3,040 captured rows are both background and explained cohort.<br/>{targets[axis]} background SHA-256: {e.background_sha256[roles[axis]]}</p>
        <p><code>mean(abs(phi_value + phi_missing))</code> per feature and independent home/away log-rate target. Signed grouping happens before absolute value and averaging, separately for each target.</p>
        <p>All 25 features are ranked strongest first for {targets[axis]}; exact ties follow explicit CS25 order. Global magnitudes have no signed direction or predictive-performance meaning.</p>
        <div className="table-region" role="region" aria-label="Global Poisson SHAP importance" tabIndex={0}><table><caption>{targets[axis]} · Training-reference mean absolute grouped SHAP</caption><thead><tr><th scope="col">Rank</th><th scope="col">Feature and definition</th><th scope="col">Mean absolute log-rate contribution</th></tr></thead><tbody>{poissonGlobalFactors(e.global.features,axis).map((f,i)=><tr key={f.name}><td>{i+1}</td><th scope="row"><FeatureLabel name={f.name}/></th><td>{f.importance[axis]}</td></tr>)}</tbody></table></div>
      </div>}
      <details><summary>Poisson evidence identities and limitations</summary><p>Model SHA-256: {e.model_sha256}<br/>Home preprocessing SHA-256: {e.preprocessing_sha256.home_goals}<br/>Away preprocessing SHA-256: {e.preprocessing_sha256.away_goals}<br/>Home background SHA-256: {e.background_sha256.home_goals}<br/>Away background SHA-256: {e.background_sha256.away_goals}<br/>CS reference SHA-256: {e.reference_manifest_sha256}<br/>Input SHA-256: {e.local.raw_input_sha256}<br/>Snapshot SHA-256: {e.local.snapshot_sha256}<br/>Saved goals-output SHA-256: {e.local.saved_goals_output_sha256}</p>
        <ul>{e.limitations.map(text=><li key={text}>{text}</li>)}</ul><p>Retained formula, baseline, signed grouping, additive log-rate and whole-score exponential checks passed with absolute tolerance {e.absolute_tolerance}, relative tolerance zero. Original distributions, probabilities, strict snapshot and publishability remain unchanged.</p></details>
    </>}
  </section>;
}
