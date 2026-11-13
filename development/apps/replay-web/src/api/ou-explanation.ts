import {notifySessionCleared} from './admin';
import {FEATURE_NAMES} from './contracts';
import type {SavedRecord} from './development-history';
import {SHAP_REASONS} from './wdl-explanation';

export const OU_SHAP_REASONS={...SHAP_REASONS,EXPLANATION_NOT_RETAINED:'No O/U SHAP explanation was retained for this record.'};
type Pair=[number,number];
export type OuExplanation={schema_version:'retained-ou-shap-display-v1';record_id:string;state:'available'|'unavailable'|'disabled';reason_code:string|null;
  mode:'development_preview';publishable:false;predictions_available:false;strict_snapshot_passed:false;poisson_explanation:'unavailable';
  explanation:null|{model_id:'lr_ou_C_sigmoid';model_sha256:string;preprocessing_sha256:string;background_sha256:string;method:'shap.LinearExplainer';shap_version:'0.48.0';
    masker:'Independent';link:'identity';event_order:['Under','Over'];output_scale:'calibrated_event_log_odds';source_target:'Over versus Under';under_derivation:string;
    computed_at_utc:string;absolute_tolerance:1e-10;
    local:{execution_id:string;document_sha256:string;input_revision:string;raw_input_sha256:string;snapshot_sha256:string;generated_at_utc:string;saved_at_utc:string;
      baselines:Pair;scores:Pair;saved_probabilities:Pair;features:{name:string;value:number|null;missing:boolean;contributions:Pair}[]};
    global:{rows:3040;seasons:string[];first_match_date:string;last_match_date:string;aggregation:string;features:{name:string;importance:Pair}[]};limitations:string[]}};
function ensure(v:unknown):asserts v {if(!v)throw new Error('Retained O/U explanation response could not be verified.');}
function obj(v:unknown){ensure(v&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
function number(v:unknown):asserts v is number {ensure(typeof v==='number'&&Number.isFinite(v));}
function pair(v:unknown):asserts v is Pair {ensure(Array.isArray(v)&&v.length===2);v.forEach(number);}
function negated(v:unknown):asserts v is Pair {pair(v);ensure(v[0]===-v[1]);}
function hash(v:unknown){ensure(typeof v==='string'&&/^[a-f0-9]{64}$/.test(v));}
function time(v:unknown):asserts v is string {ensure(typeof v==='string'&&Number.isFinite(Date.parse(v)));}
function sigmoid(v:number){if(v>=0)return 1/(1+Math.exp(-v));const e=Math.exp(v);return e/(1+e);}
export function parseOuExplanation(value:unknown,record:SavedRecord):OuExplanation{
  const d=obj(value);ensure(d.schema_version==='retained-ou-shap-display-v1'&&d.record_id===record.record_id&&d.mode==='development_preview'
    &&d.publishable===false&&d.predictions_available===false&&d.strict_snapshot_passed===false&&d.poisson_explanation==='unavailable');
  if(d.state!=='available'){
    ensure(['unavailable','disabled'].includes(d.state as string)&&typeof d.reason_code==='string'&&Object.hasOwn(OU_SHAP_REASONS,d.reason_code)&&d.explanation===null);
    ensure((d.state==='disabled')===(d.reason_code==='DEVELOPMENT_MODE_DISABLED'));return d as OuExplanation;
  }
  ensure(d.reason_code===null);const e=obj(d.explanation),l=obj(e.local),g=obj(e.global),model=record.document.models.ou;
  ensure(e.model_id==='lr_ou_C_sigmoid'&&e.model_id===model.model_id&&e.model_sha256===model.artifact_sha256&&model.processing==='sigmoid'
    &&record.document.evidence_kind==='selected_model_execution'&&e.method==='shap.LinearExplainer'&&e.shap_version==='0.48.0'&&e.masker==='Independent'&&e.link==='identity'
    &&JSON.stringify(e.event_order)==='["Under","Over"]'&&e.output_scale==='calibrated_event_log_odds'&&e.source_target==='Over versus Under'
    &&e.under_derivation==='Complete Over explanation negated; not a second independent SHAP computation.'&&e.absolute_tolerance===1e-10);
  [e.model_sha256,e.preprocessing_sha256,e.background_sha256,l.raw_input_sha256,l.snapshot_sha256].forEach(hash);
  ensure(l.execution_id===record.execution_id&&l.document_sha256===record.content_sha256&&l.input_revision===record.document.input.revision
    &&l.snapshot_sha256===record.document.input.feature_snapshot_sha256);
  [e.computed_at_utc,l.generated_at_utc,l.saved_at_utc].forEach(time);
  ensure(l.generated_at_utc===record.document.preview.completed_at_utc&&Date.parse(l.saved_at_utc as string)===Date.parse(record.saved_at_utc)
    &&Date.parse(e.computed_at_utc as string)>Date.parse(l.saved_at_utc as string));
  negated(l.baselines);negated(l.scores);pair(l.saved_probabilities);
  ensure(record.document.preview.tasks!==null);
  const task=record.document.preview.tasks.ou;ensure(task.status==='computed'&&task.output!==null&&'probabilities' in task.output);
  const saved=task.output.probabilities;pair(saved);
  ensure(l.saved_probabilities.every((p,i)=>p>=0&&p<=1&&p===saved[i]&&Math.abs(sigmoid((l.scores as Pair)[i])-p)<=1e-6)
    &&Math.abs(l.saved_probabilities.reduce((a,b)=>a+b,0)-1)<=1e-6);
  ensure(Array.isArray(l.features)&&l.features.length===21);const totals=[0,0];
  l.features.forEach((value,i)=>{const f=obj(value);ensure(f.name===FEATURE_NAMES[i]&&f.name===record.document.input.feature_names[i]
    &&f.value===record.document.input.feature_values[i]&&f.missing===(f.value===null));if(f.value!==null)number(f.value);
    negated(f.contributions);f.contributions.forEach((n,j)=>totals[j]+=n);
  });
  l.baselines.forEach((b,j)=>ensure(Math.abs(b+totals[j]-(l.scores as Pair)[j])<=1e-10));
  ensure(g.rows===3040&&JSON.stringify(g.seasons)===JSON.stringify(Array.from({length:8},(_,i)=>`${2015+i}/${String(2016+i).slice(2)}`))
    &&g.first_match_date==='2015-08-08'&&g.last_match_date==='2023-05-28'
    &&g.aggregation==='mean(abs(phi_value + phi_missing)) per feature and Under/Over log-odds target'&&Array.isArray(g.features)&&g.features.length===21);
  g.features.forEach((v,i)=>{const f=obj(v);ensure(f.name===FEATURE_NAMES[i]);pair(f.importance);ensure(f.importance[0]>=0&&f.importance[0]===f.importance[1]);});
  ensure(Array.isArray(e.limitations)&&e.limitations.length>0&&e.limitations.every(v=>typeof v==='string'));
  return d as OuExplanation;
}
export async function getOuExplanation(record:SavedRecord,signal:AbortSignal){
  const response=await fetch(`/api/v1/development-previews/${encodeURIComponent(record.record_id)}/ou-explanation`,{credentials:'same-origin',cache:'no-store',signal});
  if(response.status===401||response.status===403){notifySessionCleared();throw new Error('Administrator access is required for retained explanations.');}
  if(!response.ok)throw new Error('The retained O/U explanation could not be read.');
  return parseOuExplanation(await response.json(),record);
}
