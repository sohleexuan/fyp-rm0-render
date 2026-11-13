import {notifySessionCleared} from './admin';
import {CORE_FEATURES} from './contracts';
import type {SavedRecord} from './development-history';
import {SHAP_REASONS} from './wdl-explanation';

export const CS_FEATURES=[...CORE_FEATURES,'home_shots_avg_5','away_shots_avg_5','home_shots_on_target_avg_5','away_shots_on_target_avg_5'];
export const POISSON_SHAP_REASONS:Record<string,string>={...SHAP_REASONS,EXPLANATION_NOT_RETAINED:'No Poisson SHAP explanation was retained for this record.'};
type Pair=[number,number];
type Identities={home_goals:string;away_goals:string};
export type PoissonExplanation={schema_version:'retained-poisson-shap-display-v1';record_id:string;state:'available'|'unavailable'|'disabled';reason_code:string|null;
  mode:'development_preview';publishable:false;predictions_available:false;strict_snapshot_passed:false;
  explanation:null|{model_id:'poisson_goals_CS_raw';model_sha256:string;preprocessing_sha256:Identities;background_sha256:Identities;
    reference_manifest_sha256:string;cs_operands_sha256:string;training_roster_sha256:string;
    method:'shap.LinearExplainer';shap_version:'0.48.0';masker:'Independent';link:'identity';target_order:['home_goals','away_goals'];
    output_scale:'log_expected_goals';computed_at_utc:string;absolute_tolerance:1e-10;
    local:{execution_id:string;document_sha256:string;input_revision:string;raw_input_sha256:string;snapshot_sha256:string;generated_at_utc:string;saved_at_utc:string;
      saved_goals_output_sha256:string;baselines:Pair;scores:Pair;reconstructed_scores:Pair;saved_rates:Pair;reconstructed_rates:Pair;
      features:{name:string;value:number|null;missing:boolean;contributions:Pair}[]};
    global:{rows:3040;seasons:string[];first_match_date:string;last_match_date:string;aggregation:string;features:{name:string;importance:Pair}[]};limitations:string[]}};
function ensure(v:unknown):asserts v {if(!v)throw new Error('Retained Poisson explanation response could not be verified.');}
function obj(v:unknown){ensure(v&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
function number(v:unknown):asserts v is number {ensure(typeof v==='number'&&Number.isFinite(v));}
function pair(v:unknown):asserts v is Pair {ensure(Array.isArray(v)&&v.length===2);v.forEach(number);}
function hash(v:unknown){ensure(typeof v==='string'&&/^[a-f0-9]{64}$/.test(v));}
function time(v:unknown):asserts v is string {ensure(typeof v==='string'&&Number.isFinite(Date.parse(v)));}
export function parsePoissonExplanation(value:unknown,record:SavedRecord):PoissonExplanation{
  const d=obj(value);ensure(d.schema_version==='retained-poisson-shap-display-v1'&&d.record_id===record.record_id&&d.mode==='development_preview'
    &&d.publishable===false&&d.predictions_available===false&&d.strict_snapshot_passed===false);
  if(d.state!=='available'){
    ensure(['unavailable','disabled'].includes(d.state as string)&&typeof d.reason_code==='string'&&Object.hasOwn(POISSON_SHAP_REASONS,d.reason_code)&&d.explanation===null);
    ensure((d.state==='disabled')===(d.reason_code==='DEVELOPMENT_MODE_DISABLED'));return d as PoissonExplanation;
  }
  ensure(d.reason_code===null);const e=obj(d.explanation),l=obj(e.local),g=obj(e.global),model=record.document.models.goals;
  ensure(e.model_id==='poisson_goals_CS_raw'&&e.model_id===model.model_id&&e.model_sha256===model.artifact_sha256&&model.processing==='raw'
    &&record.document.evidence_kind==='selected_model_execution'&&e.method==='shap.LinearExplainer'&&e.shap_version==='0.48.0'&&e.masker==='Independent'&&e.link==='identity'
    &&JSON.stringify(e.target_order)==='["home_goals","away_goals"]'&&e.output_scale==='log_expected_goals'&&e.absolute_tolerance===1e-10);
  for(const role of ['home_goals','away_goals']){hash(obj(e.preprocessing_sha256)[role]);hash(obj(e.background_sha256)[role]);}
  [e.model_sha256,e.reference_manifest_sha256,e.cs_operands_sha256,e.training_roster_sha256,l.raw_input_sha256,l.snapshot_sha256,l.saved_goals_output_sha256].forEach(hash);
  ensure(l.execution_id===record.execution_id&&l.document_sha256===record.content_sha256&&l.input_revision===record.document.input.revision
    &&l.snapshot_sha256===record.document.input.feature_snapshot_sha256);
  [e.computed_at_utc,l.generated_at_utc,l.saved_at_utc].forEach(time);
  ensure(l.generated_at_utc===record.document.preview.completed_at_utc&&Date.parse(l.saved_at_utc as string)===Date.parse(record.saved_at_utc)
    &&Date.parse(e.computed_at_utc as string)>Date.parse(l.saved_at_utc as string));
  pair(l.baselines);pair(l.scores);pair(l.reconstructed_scores);pair(l.saved_rates);pair(l.reconstructed_rates);
  ensure(record.document.preview.tasks!==null);const task=record.document.preview.tasks.goals;
  ensure(task.status==='computed'&&task.output!==null&&'expected_home_goals' in task.output&&'expected_away_goals' in task.output);
  const saved=[task.output.expected_home_goals,task.output.expected_away_goals];saved.forEach(number);
  l.saved_rates.forEach((rate,j)=>{const reconstructed=(l.reconstructed_scores as Pair)[j],reconstructedRate=(l.reconstructed_rates as Pair)[j];
    ensure(rate>0&&rate===saved[j]&&reconstructedRate>0&&Math.abs(reconstructed-(l.scores as Pair)[j])<=1e-10
      &&Number.isFinite(Math.exp(reconstructed))&&Math.exp(reconstructed)>0&&Math.abs(Math.exp(reconstructed)-rate)<=1e-10
      &&Math.abs(Math.exp(reconstructed)-reconstructedRate)<=1e-10);
  });
  ensure(Array.isArray(l.features)&&l.features.length===25);const totals=[0,0];
  l.features.forEach((value,i)=>{const f=obj(value),index=record.document.input.feature_names.indexOf(CS_FEATURES[i]);
    ensure(index>=0&&f.name===CS_FEATURES[i]&&f.value===record.document.input.feature_values[index]&&f.missing===(f.value===null));
    if(f.value!==null)number(f.value);pair(f.contributions);f.contributions.forEach((n,j)=>totals[j]+=n);
  });
  l.baselines.forEach((b,j)=>ensure(Math.abs(b+totals[j]-(l.scores as Pair)[j])<=1e-10));
  ensure(g.rows===3040&&JSON.stringify(g.seasons)===JSON.stringify(Array.from({length:8},(_,i)=>`${2015+i}/${String(2016+i).slice(2)}`))
    &&g.first_match_date==='2015-08-08'&&g.last_match_date==='2023-05-28'
    &&g.aggregation==='mean(abs(phi_value + phi_missing)) per feature and independent home/away log-rate target'&&Array.isArray(g.features)&&g.features.length===25);
  g.features.forEach((v,i)=>{const f=obj(v);ensure(f.name===CS_FEATURES[i]);pair(f.importance);ensure(f.importance.every(n=>n>=0));});
  ensure(Array.isArray(e.limitations)&&e.limitations.length>0&&e.limitations.every(v=>typeof v==='string'));
  return d as PoissonExplanation;
}
export async function getPoissonExplanation(record:SavedRecord,signal:AbortSignal){
  const response=await fetch(`/api/v1/development-previews/${encodeURIComponent(record.record_id)}/poisson-explanation`,{credentials:'same-origin',cache:'no-store',signal});
  if(response.status===401||response.status===403){notifySessionCleared();throw new Error('Administrator access is required for retained explanations.');}
  if(!response.ok)throw new Error('The retained Poisson explanation could not be read.');
  return parsePoissonExplanation(await response.json(),record);
}
