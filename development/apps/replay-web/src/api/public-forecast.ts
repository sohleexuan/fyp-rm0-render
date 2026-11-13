import {parseEvaluation} from './forecast-evaluation';
import type {Evaluation,EvaluationQuery,Task} from './forecast-evaluation';
import {withPublicGoalDistribution} from './public-goal-distribution';
import type {PublicGoalsOutput} from './public-goal-distribution';

export type ForecastResult={record_id:string;content_sha256:string;fixture:{provider_match_id:number;home_team:{name:string};away_team:{name:string};season_label:string;kickoff_at_utc:string};
  generated_at_utc:string;saved_at_utc:string;mode:'development_preview';publishable:false;
  tasks:{task:Task;model_id:string;artifact_sha256:string;processing:string;version_id:null;version_state:'unknown';output_state:'available'|'unavailable';reason_code:string|null;
    output:{labels:string[];probabilities:number[]}|PublicGoalsOutput|null}[];
  result_status:{state:'awaiting_verified_result'|'verified_result_linked'|'result_conflict';eligible_for_completed_evaluation:boolean;
    result:{result_id:string;home_goals:number;away_goals:number;actual_wdl:'H'|'D'|'A';actual_ou_2_5:'Under'|'Over';source_kickoff_at_utc:string|null;linked_at_utc:string;recorded_at_utc:string}|null;
    evaluation_eligibility:{policy_version:string;state:'eligible'|'ineligible'|'unknown';timing_state:'passed'|'failed'|'unknown';reason_codes:string[];
      input_cutoff_at_utc:string|null;generated_at_utc:string|null;saved_at_utc:string|null;source_kickoff_at_utc:string|null}}};
export type ForecastResults={schema_version:'public-forecast-results-v1';cohort:'saved_prospective_forecasts';items:ForecastResult[];unavailable_count:number;retrospective_included:false};
const UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i,HASH=/^[a-f0-9]{64}$/;
function ensure(value:unknown):asserts value{if(!value)throw new Error('Saved forecast response could not be verified.');}
function object(value:unknown){ensure(value&&typeof value==='object'&&!Array.isArray(value));return value as Record<string,unknown>;}
function keys(value:Record<string,unknown>,names:string[]){ensure(Object.keys(value).length===names.length&&names.every(name=>name in value));}
function text(value:unknown):asserts value is string{ensure(typeof value==='string'&&value.length>0&&value.length<=200&&[...value].every(c=>c.charCodeAt(0)>=32&&c.charCodeAt(0)!==127&&c!=='\\'&&c!=='/'));}
function instant(value:unknown){ensure(typeof value==='string'&&Number.isFinite(Date.parse(value)));}
function nullableInstant(value:unknown){if(value!==null)instant(value);}
function integer(value:unknown,max=Number.MAX_SAFE_INTEGER):asserts value is number{ensure(Number.isSafeInteger(value)&&(value as number)>=0&&(value as number)<=max);}
export function parseForecastResults(value:unknown):ForecastResults{
  const d=object(value);keys(d,['schema_version','cohort','items','unavailable_count','retrospective_included']);
  ensure(d.schema_version==='public-forecast-results-v1'&&d.cohort==='saved_prospective_forecasts'&&d.retrospective_included===false&&Array.isArray(d.items)&&d.items.length<=100);integer(d.unavailable_count,100);
  const seen=new Set();
  for(const raw of d.items){
    const r=object(raw);keys(r,['record_id','content_sha256','fixture','generated_at_utc','saved_at_utc','mode','publishable','tasks','result_status']);
    ensure(typeof r.record_id==='string'&&UUID.test(r.record_id)&&!seen.has(r.record_id)&&typeof r.content_sha256==='string'&&HASH.test(r.content_sha256)&&r.mode==='development_preview'&&r.publishable===false);seen.add(r.record_id);
    instant(r.generated_at_utc);instant(r.saved_at_utc);ensure(Date.parse(r.generated_at_utc as string)<=Date.parse(r.saved_at_utc as string));
    const f=object(r.fixture);keys(f,['provider_match_id','home_team','away_team','season_label','kickoff_at_utc']);integer(f.provider_match_id);ensure(f.provider_match_id>0);ensure(typeof f.season_label==='string'&&/^\d{4}\/\d\d$/.test(f.season_label));instant(f.kickoff_at_utc);
    for(const side of ['home_team','away_team']){const t=object(f[side]);keys(t,['name']);text(t.name);}
    ensure(Array.isArray(r.tasks)&&r.tasks.length===3);
    r.tasks.forEach((raw,i)=>{const t=object(raw),task=['wdl','ou','goals'][i];keys(t,['task','model_id','artifact_sha256','processing','version_id','version_state','output_state','reason_code','output']);
      ensure(t.task===task&&t.version_id===null&&t.version_state==='unknown'&&typeof t.artifact_sha256==='string'&&HASH.test(t.artifact_sha256));text(t.model_id);ensure(t.processing==='raw'||t.processing==='sigmoid');
      if(t.output_state==='unavailable'){ensure(typeof t.reason_code==='string'&&/^[A-Z_]+$/.test(t.reason_code)&&t.output===null);return;}
      ensure(t.output_state==='available'&&t.reason_code===null);const o=object(t.output);
      if(task==='goals'){keys(o,['expected_home_goals','expected_away_goals','top_scorelines',...(Object.hasOwn(o,'goal_distribution')?['goal_distribution']:[])]);for(const key of ['expected_home_goals','expected_away_goals'])ensure(typeof o[key]==='number'&&Number.isFinite(o[key])&&(o[key] as number)>0);
        ensure(Array.isArray(o.top_scorelines)&&o.top_scorelines.length<=5);for(const raw of o.top_scorelines){const s=object(raw);keys(s,['home_goals','away_goals','probability']);integer(s.home_goals,40);integer(s.away_goals,40);ensure(typeof s.probability==='number'&&Number.isFinite(s.probability)&&s.probability>=0&&s.probability<=1);}}
      else{keys(o,['labels','probabilities']);ensure(JSON.stringify(o.labels)===JSON.stringify(task==='wdl'?['H','D','A']:['Under','Over'])&&Array.isArray(o.probabilities)&&o.probabilities.length===(task==='wdl'?3:2));const p=o.probabilities,sum=p.reduce((a:number,b:number)=>a+b,0);ensure(p.every(v=>typeof v==='number'&&Number.isFinite(v)&&v>=0&&v<=1)&&sum>=1-1e-6&&sum<=1+1e-6);}
    });
    const s=object(r.result_status);keys(s,['state','result','evaluation_eligibility','eligible_for_completed_evaluation']);ensure(['awaiting_verified_result','verified_result_linked','result_conflict'].includes(s.state as string));
    const e=object(s.evaluation_eligibility);keys(e,['policy_version','state','timing_state','reason_codes','input_cutoff_at_utc','generated_at_utc','saved_at_utc','source_kickoff_at_utc']);
    ensure(e.policy_version==='prediction-before-source-kickoff-v1'&&['eligible','ineligible','unknown'].includes(e.state as string)&&['passed','failed','unknown'].includes(e.timing_state as string)&&Array.isArray(e.reason_codes));
    e.reason_codes.forEach(code=>ensure(typeof code==='string'&&/^[A-Z_]+$/.test(code)));for(const key of ['input_cutoff_at_utc','generated_at_utc','saved_at_utc','source_kickoff_at_utc'])nullableInstant(e[key]);
    ensure(s.eligible_for_completed_evaluation===(e.state==='eligible'));
    if(s.result!==null){const result=object(s.result);keys(result,['result_id','home_goals','away_goals','actual_wdl','actual_ou_2_5','source_kickoff_at_utc','linked_at_utc','recorded_at_utc']);ensure(typeof result.result_id==='string'&&UUID.test(result.result_id));integer(result.home_goals,100);integer(result.away_goals,100);ensure(result.actual_wdl===(result.home_goals>result.away_goals?'H':result.away_goals>result.home_goals?'A':'D')&&result.actual_ou_2_5===(result.home_goals+result.away_goals<=2?'Under':'Over'));nullableInstant(result.source_kickoff_at_utc);instant(result.linked_at_utc);instant(result.recorded_at_utc);}
    if(s.state==='verified_result_linked')ensure(s.result!==null);if(s.state==='awaiting_verified_result')ensure(s.result===null);
    if(e.state==='eligible'){ensure(s.state==='verified_result_linked'&&e.timing_state==='passed'&&e.reason_codes.length===0&&e.input_cutoff_at_utc!==null&&e.generated_at_utc!==null&&e.saved_at_utc!==null&&e.source_kickoff_at_utc!==null);
      const times=['input_cutoff_at_utc','generated_at_utc','saved_at_utc','source_kickoff_at_utc'].map(k=>Date.parse(e[k] as string));ensure(times[0]<=times[1]&&times[1]<=times[2]&&times[2]<times[3]);}
  }
  let changed=false;
  const items=(d.items as Record<string,unknown>[]).map(r=>{
    const tasks=(r.tasks as Record<string,unknown>[]).map(t=>{
      if(t.task!=='goals'||t.output_state!=='available')return t;
      const output=object(t.output),projected=withPublicGoalDistribution(output);
      if(projected===output)return t;changed=true;return {...t,output:projected};
    });
    return tasks.every((t,i)=>t===(r.tasks as unknown[])[i])?r:{...r,tasks};
  });
  return (changed?{...d,items}:d) as unknown as ForecastResults;
}
export function parsePublicForecastEvaluation(value:unknown,query:EvaluationQuery):Evaluation{
  const d=object(value);ensure(d.public_scope==='explicitly_admitted_saved_records');integer(d.unavailable_count,100);
  return parseEvaluation(d,query);
}
async function get(url:string,signal:AbortSignal){const response=await fetch(url,{method:'GET',credentials:'omit',cache:'no-store',signal});if(!response.ok)throw new Error(response.status===400?'Choose a valid evaluation period and pipeline.':'Saved forecast information could not be read.');return response.json();}
export async function getForecastResults(signal:AbortSignal){return parseForecastResults(await get('/api/v1/saved-forecast-results',signal));}
export async function getPublicForecastEvaluation(query:EvaluationQuery,signal:AbortSignal){
  const p=new URLSearchParams();if(query.task)p.set('task',query.task);if(query.pipeline_id)p.set('pipeline_id',query.pipeline_id);if(query.from)p.set('date_from',query.from);if(query.to)p.set('date_to',query.to);
  return parsePublicForecastEvaluation(await get(`/api/v1/saved-forecast-evaluation?${p}`,signal),query);
}
