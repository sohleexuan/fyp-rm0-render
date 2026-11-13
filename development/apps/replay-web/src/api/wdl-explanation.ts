import {notifySessionCleared} from './admin';
import {FEATURE_NAMES} from './contracts';
import type {SavedRecord} from './development-history';

export const SHAP_REASONS:Record<string,string>={
  DEVELOPMENT_MODE_DISABLED:'Development explanations are disabled.',EXPLANATION_NOT_RETAINED:'No WDL SHAP explanation was retained for this record.',
  EVIDENCE_MISSING:'Retained explanation evidence is missing.',EVIDENCE_CHANGED:'Retained explanation evidence changed and cannot be displayed.',
  EVIDENCE_TOO_LARGE:'Retained explanation evidence exceeds the permitted size.',EVIDENCE_UNREADABLE:'Retained explanation evidence cannot be read.',
  EVIDENCE_INCONSISTENT:'Retained explanation identities or numerical checks do not agree.',SAVED_RECORD_UNAVAILABLE:'The saved record could not be verified.'};
type Triple=[number,number,number];
export type WdlExplanation={schema_version:'retained-wdl-shap-display-v1';record_id:string;state:'available'|'unavailable'|'disabled';reason_code:string|null;
  mode:'development_preview';publishable:false;predictions_available:false;strict_snapshot_passed:false;ou_explanation:'unavailable';poisson_explanation:'unavailable';
  explanation:null|{model_id:'lr_wdl_C_raw';model_sha256:string;preprocessing_sha256:string;background_sha256:string;method:'shap.LinearExplainer';shap_version:'0.48.0';
    masker:'Independent';link:'identity';class_order:['H','D','A'];output_scale:'dimensionless_multinomial_class_score';computed_at_utc:string;absolute_tolerance:number;
    local:{execution_id:string;document_sha256:string;input_revision:string;raw_input_sha256:string;generated_at_utc:string;saved_at_utc:string;baselines:Triple;scores:Triple;
      features:{name:string;value:number|null;missing:boolean;contributions:Triple}[]};
    global:{rows:3040;seasons:string[];first_match_date:string;last_match_date:string;aggregation:string;features:{name:string;importance:Triple}[]};limitations:string[]}};
function ensure(v:unknown):asserts v {if(!v)throw new Error('Retained WDL explanation response could not be verified.');}
function obj(v:unknown){ensure(v&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
function number(v:unknown):asserts v is number {ensure(typeof v==='number'&&Number.isFinite(v));}
function triple(v:unknown):asserts v is Triple {ensure(Array.isArray(v)&&v.length===3);v.forEach(number);}
function time(v:unknown):asserts v is string {ensure(typeof v==='string'&&Number.isFinite(Date.parse(v)));}
function hash(v:unknown){ensure(typeof v==='string'&&/^[a-f0-9]{64}$/.test(v));}
export function parseWdlExplanation(value:unknown,record:SavedRecord):WdlExplanation{
  const d=obj(value);ensure(d.schema_version==='retained-wdl-shap-display-v1'&&d.record_id===record.record_id
    &&d.mode==='development_preview'&&d.publishable===false&&d.predictions_available===false&&d.strict_snapshot_passed===false
    &&d.ou_explanation==='unavailable'&&d.poisson_explanation==='unavailable');
  if(d.state!=='available'){
    ensure(['unavailable','disabled'].includes(d.state as string)&&typeof d.reason_code==='string'&&Object.hasOwn(SHAP_REASONS,d.reason_code)&&d.explanation===null);
    ensure((d.state==='disabled')===(d.reason_code==='DEVELOPMENT_MODE_DISABLED'));return d as WdlExplanation;
  }
  ensure(d.reason_code===null);const e=obj(d.explanation),l=obj(e.local),g=obj(e.global);
  ensure(e.model_id==='lr_wdl_C_raw'&&e.model_sha256===record.document.models.wdl.artifact_sha256&&e.model_id===record.document.models.wdl.model_id
    &&record.document.evidence_kind==='selected_model_execution'&&record.document.models.wdl.processing==='raw'
    &&e.method==='shap.LinearExplainer'&&e.shap_version==='0.48.0'&&e.masker==='Independent'&&e.link==='identity'
    &&e.output_scale==='dimensionless_multinomial_class_score'&&JSON.stringify(e.class_order)==='["H","D","A"]'&&e.absolute_tolerance===1e-10);
  [e.model_sha256,e.preprocessing_sha256,e.background_sha256,l.raw_input_sha256].forEach(hash);
  ensure(l.execution_id===record.execution_id&&l.document_sha256===record.content_sha256&&l.input_revision===record.document.input.revision);
  [e.computed_at_utc,l.generated_at_utc,l.saved_at_utc].forEach(time);
  ensure(l.generated_at_utc===record.document.preview.completed_at_utc&&Date.parse(l.saved_at_utc as string)===Date.parse(record.saved_at_utc)
    &&Date.parse(e.computed_at_utc as string)>Date.parse(l.generated_at_utc as string));
  triple(l.baselines);triple(l.scores);ensure(Array.isArray(l.features)&&l.features.length===21);
  const totals=[0,0,0];
  l.features.forEach((value,i)=>{const f=obj(value);ensure(f.name===FEATURE_NAMES[i]&&f.name===record.document.input.feature_names[i]
    &&f.value===record.document.input.feature_values[i]&&f.missing===(f.value===null));if(f.value!==null)number(f.value);
    triple(f.contributions);f.contributions.forEach((n,j)=>totals[j]+=n);
  });
  l.baselines.forEach((b,j)=>ensure(Math.abs(b+totals[j]-(l.scores as Triple)[j])<=1e-10));
  ensure(g.rows===3040&&JSON.stringify(g.seasons)===JSON.stringify(Array.from({length:8},(_,i)=>`${2015+i}/${String(2016+i).slice(2)}`))
    &&g.first_match_date==='2015-08-08'&&g.last_match_date==='2023-05-28'&&g.aggregation==='mean(abs(phi_value + phi_missing)) per feature and H/D/A class'
    &&Array.isArray(g.features)&&g.features.length===21);
  g.features.forEach((v,i)=>{const f=obj(v);ensure(f.name===FEATURE_NAMES[i]);triple(f.importance);ensure(f.importance.every(n=>n>=0));});
  ensure(Array.isArray(e.limitations)&&e.limitations.length>0&&e.limitations.every(v=>typeof v==='string'));
  return d as WdlExplanation;
}
export async function getWdlExplanation(record:SavedRecord,signal:AbortSignal){
  const response=await fetch(`/api/v1/development-previews/${encodeURIComponent(record.record_id)}/wdl-explanation`,{credentials:'same-origin',cache:'no-store',signal});
  if(response.status===401||response.status===403){notifySessionCleared();throw new Error('Administrator access is required for retained explanations.');}
  if(!response.ok)throw new Error('The retained WDL explanation could not be read.');
  return parseWdlExplanation(await response.json(),record);
}
