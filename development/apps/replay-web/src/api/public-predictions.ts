import {CORE_FEATURES,FEATURE_NAMES} from './contracts';
import {CS_FEATURES} from './poisson-explanation';
import {withPublicGoalDistribution} from './public-goal-distribution';
import type {PublicGoalsOutput} from './public-goal-distribution';

export const PUBLIC_TASKS=['wdl','ou','goals'] as const;
export type PublicTaskName=typeof PUBLIC_TASKS[number];
export const PUBLIC_TASK_NAMES={wdl:'WDL',ou:'O/U',goals:'Poisson'};
export const PUBLIC_SCALES={wdl:'dimensionless multinomial class score',ou:'calibrated event log odds',goals:'log expected goals'};
const SCALE_CODES={wdl:'dimensionless_multinomial_class_score',ou:'calibrated_over_versus_under_log_odds',goals:'log_expected_goals'};
const LABELS={wdl:['H','D','A'],ou:['Under','Over'],goals:['home_goals','away_goals']};
const UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
const HASH=/^[a-f0-9]{64}$/;
export type PublicModel={model_id:string;version_id:string;model_version_id:string;processing:'raw'|'sigmoid'};
export type PublicFeature={name:string;value:number|null;missing:boolean};
export type PublicSummary={record_id:string;content_sha256:string;fixture:{provider_match_id:number;home_team:{name:string};away_team:{name:string};season_label:string;kickoff_at_utc:string};generated_at_utc:string;saved_at_utc:string;mode:'development_preview';publishable:false};
export type ClassifierOutput={labels:string[];probabilities:number[]};
export type GoalsOutput=PublicGoalsOutput;
export type PublicTask={task:PublicTaskName;status:'computed'|'unavailable';reason_code:string|null;model:PublicModel;output:ClassifierOutput|GoalsOutput|null};
export type PublicComparison={input_cutoff_at_utc:string|null;data_fetched_at_utc:string|null;dataset_version:string|null;configuration_version:string|null;timing_state:'recorded'|'unknown'|'inconsistent';reason_codes:string[]};
export type PublicLimitationContext={input_cutoff_at_utc:string|null;missing_shots:string[]|null;zero_shots:string[]|null;tasks:{task:PublicTaskName;feature_set:'C21'|'CS25'|null;counts:{fields:number;numeric:number;zero:number;missing:number}|null;fitted_missing_handling_recorded:boolean}[];supplementary:{included_in_selected_models:false|null;availability:'unknown'}};
export type PublicPrediction=PublicSummary&{schema_version:'public-prediction-v1';snapshot_checks_passed?:true;input:{features:PublicFeature[]};tasks:Record<PublicTaskName,PublicTask>;limitations:string[];comparison:PublicComparison;limitation_context:PublicLimitationContext};
export type PublicPredictionList={schema_version:'public-predictions-v1';items:PublicSummary[];unavailable_count:number};
export type PublicCalibrationBin={bin:number;lower:number;upper:number;upper_inclusive:boolean;count:number;mean_probability:number|null;observed_frequency:number|null};
export type PublicCalibrationVariant={model_id:string;variant:'raw'|'sigmoid';selected:boolean;metrics:{log_loss:number;accuracy:number;brier:number;macro_f1?:number;f1?:number;roc_auc?:number|null;roc_auc_reason?:null};bins:Record<string,PublicCalibrationBin[]>};
export type PublicCalibrationTask={task:PublicTaskName;model:PublicModel;state:'matched'|'unverified'|'unavailable'|'not_applicable';reason_code:string|null;events:{event:string;label:string;meaning:string;positive_count:number}[];variants:PublicCalibrationVariant[]};
type PublicCalibrationPeriod={rows:number;season:string;date_operator:'<'|'>=';cutoff:string;recorded_first_date:string;recorded_last_date:string};
export type PublicCalibration={schema_version:'public-calibration-v1';record_id:string;content_sha256:string;scope:'validation_selection';state:'available'|'partial'|'unavailable';reason_code:string|null;dataset_version:string|null;training:{rows:number;seasons:string[]}|null;calibration:PublicCalibrationPeriod|null;assessment:PublicCalibrationPeriod|null;tasks:PublicCalibrationTask[];limitations:string[]};
export type PublicExplanation={schema_version:'public-explanation-v1';record_id:string;content_sha256:string;task:PublicTaskName;state:'available'|'unavailable';reason_code:string|null;explanation:null|{
  model:PublicModel;output_scale:string;labels:string[];method:'shap.LinearExplainer';shap_version:'0.48.0';absolute_tolerance:1e-10;
  computed_at_utc:string;background_sha256:string;
  local:{generated_at_utc:string;saved_at_utc:string;baselines:number[];scores:number[];features:(PublicFeature&{contributions:number[]})[]};
  global:{rows:number;seasons:string[];first_match_date:string;last_match_date:string;aggregation:'mean(abs(phi_value + phi_missing))';features:{name:string;importance:number[]}[]};
  limitations:string[]}};

function ensure(v:unknown):asserts v{if(!v)throw new Error('The saved prediction response could not be verified.');}
function object(v:unknown){ensure(v!==null&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
function keys(v:Record<string,unknown>,names:readonly string[]){ensure(Object.keys(v).length===names.length&&names.every(n=>Object.hasOwn(v,n)));}
function text(v:unknown):asserts v is string{ensure(typeof v==='string'&&v.length>0&&v.length<=2048&&!Array.from(v).some(c=>c.charCodeAt(0)<32)&&!/[A-Za-z]:[\\/]/.test(v));}
function strings(v:unknown):asserts v is string[]{ensure(Array.isArray(v)&&v.length>0&&v.length<=100);v.forEach(text);}
function number(v:unknown):asserts v is number{ensure(typeof v==='number'&&Number.isFinite(v));}
function instant(v:unknown):asserts v is string{ensure(typeof v==='string'&&Number.isFinite(Date.parse(v)));}
function date(v:unknown):asserts v is string{ensure(typeof v==='string'&&/^\d{4}-\d\d-\d\d$/.test(v)&&new Date(v+'T00:00:00Z').toISOString().slice(0,10)===v);}
function vector(v:unknown,n:number):asserts v is number[]{ensure(Array.isArray(v)&&v.length===n);v.forEach(number);}
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
function model(value:unknown){const m=object(value);keys(m,['model_id','version_id','model_version_id','processing']);[m.model_id,m.version_id,m.model_version_id].forEach(text);ensure(m.processing==='raw'||m.processing==='sigmoid');}
function summary(value:unknown,detail=false){
  const d=object(value);
  const strictStatus=detail&&Object.hasOwn(d,'snapshot_checks_passed');
  keys(d,[...(detail?['schema_version','input','tasks','limitations','comparison','limitation_context']:[]),...(strictStatus?['snapshot_checks_passed']:[]),'record_id','content_sha256','fixture','generated_at_utc','saved_at_utc','mode','publishable']);
  if(strictStatus)ensure(d.snapshot_checks_passed===true);
  ensure(typeof d.record_id==='string'&&UUID.test(d.record_id)&&typeof d.content_sha256==='string'&&HASH.test(d.content_sha256)&&d.mode==='development_preview'&&d.publishable===false);
  instant(d.generated_at_utc);instant(d.saved_at_utc);ensure(Date.parse(d.generated_at_utc)<=Date.parse(d.saved_at_utc));
  const f=object(d.fixture);keys(f,['provider_match_id','home_team','away_team','season_label','kickoff_at_utc']);
  ensure(Number.isSafeInteger(f.provider_match_id)&&(f.provider_match_id as number)>0);text(f.season_label);instant(f.kickoff_at_utc);
  for(const side of ['home_team','away_team']){const team=object(f[side]);keys(team,['name']);text(team.name);}
  return d;
}
function feature(value:unknown,contribution=false){const f=object(value);keys(f,['name','value','missing',...(contribution?['contributions']:[])]);text(f.name);ensure(f.value===null||typeof f.value==='number'&&Number.isFinite(f.value));ensure(f.missing===(f.value===null));return f;}
function probabilities(value:unknown,task:'wdl'|'ou'){
  const out=object(value);keys(out,['labels','probabilities']);ensure(same(out.labels,LABELS[task]));vector(out.probabilities,LABELS[task].length);
  const sum=out.probabilities.reduce((a,b)=>a+b,0);
  ensure(out.probabilities.every(p=>p>=0&&p<=1)&&sum>=1-1e-6&&sum<=1+1e-6);
}
export function parsePublicPredictionList(value:unknown):PublicPredictionList{
  const d=object(value);keys(d,['schema_version','items','unavailable_count']);ensure(d.schema_version==='public-predictions-v1'&&Array.isArray(d.items)&&d.items.length<=100);
  ensure(Number.isSafeInteger(d.unavailable_count)&&(d.unavailable_count as number)>=0);d.items.forEach(x=>summary(x));
  ensure(new Set(d.items.map(x=>object(x).record_id)).size===d.items.length);return d as PublicPredictionList;
}
export function parsePublicPrediction(value:unknown,recordId:string):PublicPrediction{
  const d=summary(value,true);ensure(d.schema_version==='public-prediction-v1'&&d.record_id===recordId);
  const input=object(d.input);keys(input,['features']);ensure(Array.isArray(input.features)&&input.features.length===FEATURE_NAMES.length);
  input.features.forEach((x,i)=>ensure(feature(x).name===FEATURE_NAMES[i]));
  const tasks=object(d.tasks);keys(tasks,PUBLIC_TASKS);
  for(const task of PUBLIC_TASKS){
    const t=object(tasks[task]);keys(t,['task','status','reason_code','model','output']);ensure(t.task===task);model(t.model);
    if(t.status==='unavailable'){ensure(t.reason_code==='PREDICTION_UNAVAILABLE'&&t.output===null);continue;}
    ensure(t.status==='computed'&&t.reason_code===null);
    if(task!=='goals')probabilities(t.output,task);
    else{
      const out=object(t.output);keys(out,['expected_home_goals','expected_away_goals','top_scorelines',...(Object.hasOwn(out,'goal_distribution')?['goal_distribution']:[])]);
      for(const k of ['expected_home_goals','expected_away_goals']){number(out[k]);ensure((out[k] as number)>0);}
      ensure(Array.isArray(out.top_scorelines)&&out.top_scorelines.length<=5);out.top_scorelines.forEach(x=>{const s=object(x);keys(s,['home_goals','away_goals','probability']);ensure(Number.isSafeInteger(s.home_goals)&&Number.isSafeInteger(s.away_goals)&&(s.home_goals as number)>=0&&(s.away_goals as number)>=0);number(s.probability);ensure(s.probability>=0&&s.probability<=1);});
    }
  }
  strings(d.limitations);comparisonContext(d);limitationContext(d);
  const goals=object(tasks.goals);
  if(goals.status==='computed'){
    const output=object(goals.output),projected=withPublicGoalDistribution(output);
    if(projected!==output)return {...d,tasks:{...tasks,goals:{...goals,output:projected}}} as PublicPrediction;
  }
  return d as PublicPrediction;
}
const SHOT_FIELDS=CS_FEATURES.filter(name=>!CORE_FEATURES.includes(name));
function utcMicros(value:unknown):bigint|null{
  if(typeof value!=='string')return null;
  const match=/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(value);
  if(!match)return null;const base=Date.parse(`${match[1]}Z`);
  if(!Number.isFinite(base)||new Date(base).toISOString().slice(0,19)!==match[1])return null;
  return BigInt(base)*1000n+BigInt((match[2]??'').padEnd(6,'0'));
}
function optionalInstant(v:unknown){if(v!==null)ensure(utcMicros(v)!==null);}
function optionalText(v:unknown){if(v!==null)text(v);}
function code(v:unknown):asserts v is string{ensure(typeof v==='string'&&/^[A-Z][A-Z0-9_]{0,95}$/.test(v));}
function comparisonContext(record:Record<string,unknown>){
  const c=object(record.comparison);keys(c,['input_cutoff_at_utc','data_fetched_at_utc','dataset_version','configuration_version','timing_state','reason_codes']);
  optionalInstant(c.input_cutoff_at_utc);optionalInstant(c.data_fetched_at_utc);optionalText(c.dataset_version);optionalText(c.configuration_version);
  ensure(['recorded','unknown','inconsistent'].includes(c.timing_state as string)&&Array.isArray(c.reason_codes)&&c.reason_codes.length<=8&&new Set(c.reason_codes).size===c.reason_codes.length);c.reason_codes.forEach(code);
  if(c.timing_state==='recorded'){
    const cutoff=utcMicros(c.input_cutoff_at_utc),fetched=utcMicros(c.data_fetched_at_utc),generated=utcMicros(record.generated_at_utc),saved=utcMicros(record.saved_at_utc),kickoff=utcMicros(object(record.fixture).kickoff_at_utc);
    ensure(cutoff!==null&&fetched!==null&&generated!==null&&saved!==null&&kickoff!==null&&fetched<=cutoff&&cutoff<=generated&&generated<=saved&&saved<kickoff&&c.reason_codes.length===0);
  }
}
function limitationContext(record:Record<string,unknown>){
  const c=object(record.limitation_context),comparison=object(record.comparison);keys(c,['input_cutoff_at_utc','missing_shots','zero_shots','tasks','supplementary']);
  optionalInstant(c.input_cutoff_at_utc);ensure(c.input_cutoff_at_utc===comparison.input_cutoff_at_utc);
  const features=object(record.input).features as PublicFeature[],byName=new Map(features.map(f=>[f.name,f.value]));
  for(const key of ['missing_shots','zero_shots']){
    if(c[key]===null)continue;ensure(Array.isArray(c[key]));
    ensure(same(c[key],SHOT_FIELDS.filter(n=>byName.get(n)===(key==='missing_shots'?null:0))));
  }
  ensure(Array.isArray(c.tasks)&&c.tasks.length===PUBLIC_TASKS.length);
  c.tasks.forEach((raw,i)=>{const t=object(raw),task=PUBLIC_TASKS[i];keys(t,['task','feature_set','counts','fitted_missing_handling_recorded']);ensure(t.task===task&&typeof t.fitted_missing_handling_recorded==='boolean');
    if(t.feature_set===null){ensure(t.counts===null&&t.fitted_missing_handling_recorded===false);return;}
    ensure(t.feature_set===(task==='goals'?'CS25':'C21'));const names=task==='goals'?CS_FEATURES:CORE_FEATURES;
    if(t.counts!==null){const counts=object(t.counts);keys(counts,['fields','numeric','zero','missing']);ensure(counts.fields===names.length&&counts.missing===names.filter(n=>byName.get(n)===null).length&&counts.numeric===names.filter(n=>byName.get(n)!==null).length&&counts.zero===names.filter(n=>byName.get(n)===0).length);}
    if(t.fitted_missing_handling_recorded)ensure(t.counts!==null&&(object(t.counts).missing as number)>0&&object(object(record.tasks)[task]).status==='computed');
  });
  const s=object(c.supplementary);keys(s,['included_in_selected_models','availability']);ensure((s.included_in_selected_models===false||s.included_in_selected_models===null)&&s.availability==='unknown');
}
const EXPLANATION_REASONS=['EXPLANATION_NOT_RETAINED','EXPLANATION_UNAVAILABLE','EXPLANATION_NOT_CONFIGURED','EXPLANATION_DISABLED','EXPLANATION_INVALID'];
function sigmoid(v:number){if(v>=0)return 1/(1+Math.exp(-v));const e=Math.exp(v);return e/(1+e);}
export function parsePublicExplanation(value:unknown,record:PublicPrediction,task:PublicTaskName):PublicExplanation{
  const d=object(value);keys(d,['schema_version','record_id','content_sha256','task','state','reason_code','explanation']);
  ensure(d.schema_version==='public-explanation-v1'&&d.record_id===record.record_id&&d.content_sha256===record.content_sha256&&d.task===task);
  if(d.state!=='available'){ensure(d.state==='unavailable'&&EXPLANATION_REASONS.includes(d.reason_code as string)&&d.explanation===null);return d as PublicExplanation;}
  ensure(d.reason_code===null&&record.tasks[task].status==='computed');
  const e=object(d.explanation);keys(e,['model','output_scale','labels','method','shap_version','absolute_tolerance','computed_at_utc','background_sha256','local','global','limitations']);model(e.model);
  ensure(same(e.model,record.tasks[task].model)&&e.output_scale===SCALE_CODES[task]&&same(e.labels,LABELS[task])&&e.method==='shap.LinearExplainer'&&e.shap_version==='0.48.0'&&e.absolute_tolerance===1e-10);
  instant(e.computed_at_utc);ensure(Date.parse(e.computed_at_utc)>=Date.parse(record.saved_at_utc)&&typeof e.background_sha256==='string'&&HASH.test(e.background_sha256));
  const l=object(e.local),g=object(e.global),names=task==='goals'?CS_FEATURES:CORE_FEATURES,n=LABELS[task].length;
  keys(l,['generated_at_utc','saved_at_utc','baselines','scores','features']);
  ensure(l.generated_at_utc===record.generated_at_utc&&l.saved_at_utc===record.saved_at_utc);vector(l.baselines,n);vector(l.scores,n);
  ensure(Array.isArray(l.features)&&l.features.length===names.length);const total=Array<number>(n).fill(0);
  l.features.forEach((raw,i)=>{const f=feature(raw,true),saved=record.input.features.find(x=>x.name===names[i]);ensure(f.name===names[i]&&saved&&f.value===saved.value&&f.missing===saved.missing);vector(f.contributions,n);f.contributions.forEach((v,j)=>total[j]+=v);if(task==='ou')ensure(f.contributions[0]===-f.contributions[1]);});
  l.baselines.forEach((v,j)=>ensure(Math.abs(v+total[j]-(l.scores as number[])[j])<=1e-10));
  const output=record.tasks[task].output;
  if(task==='goals'){
    ensure(output&&'expected_home_goals'in output);[output.expected_home_goals,output.expected_away_goals].forEach((v,j)=>ensure(Number.isFinite(Math.exp((l.scores as number[])[j]))&&Math.abs(Math.exp((l.scores as number[])[j])-v)<=1e-10));
  }else{
    ensure(output&&'probabilities'in output);
    if(task==='ou'){ensure(l.baselines[0]===-l.baselines[1]&&l.scores[0]===-l.scores[1]);l.scores.forEach((v,j)=>ensure(Math.abs(sigmoid(v)-output.probabilities[j])<=1e-6));}
    else{const weights=l.scores.map(v=>Math.exp(v-Math.max(...l.scores as number[]))),sum=weights.reduce((a,b)=>a+b,0);weights.forEach((v,j)=>ensure(Math.abs(v/sum-output.probabilities[j])<=1e-6));}
  }
  keys(g,['rows','seasons','first_match_date','last_match_date','aggregation','features']);ensure(Number.isSafeInteger(g.rows)&&(g.rows as number)>0);strings(g.seasons);date(g.first_match_date);date(g.last_match_date);
  ensure(g.first_match_date<=g.last_match_date&&g.aggregation==='mean(abs(phi_value + phi_missing))'&&Array.isArray(g.features)&&g.features.length===names.length);
  g.features.forEach((raw,i)=>{const f=object(raw);keys(f,['name','importance']);ensure(f.name===names[i]);vector(f.importance,n);ensure(f.importance.every(v=>v>=0));if(task==='ou')ensure(f.importance[0]===f.importance[1]);});
  strings(e.limitations);return d as PublicExplanation;
}
function calibrationPeriod(value:unknown,operator:'<'|'>='){
  const p=object(value);keys(p,['rows','season','date_operator','cutoff','recorded_first_date','recorded_last_date']);
  ensure(Number.isSafeInteger(p.rows)&&(p.rows as number)>0&&p.date_operator===operator);text(p.season);date(p.cutoff);date(p.recorded_first_date);date(p.recorded_last_date);
  ensure(p.recorded_first_date<=p.recorded_last_date&&(operator==='<'?p.recorded_last_date<p.cutoff:p.recorded_first_date>=p.cutoff));
  return p;
}
export function parsePublicCalibration(value:unknown,record:PublicPrediction):PublicCalibration{
  const d=object(value);keys(d,['schema_version','record_id','content_sha256','scope','state','reason_code','dataset_version','training','calibration','assessment','tasks','limitations']);
  ensure(d.schema_version==='public-calibration-v1'&&d.record_id===record.record_id&&d.content_sha256===record.content_sha256&&d.scope==='validation_selection');
  ensure(['available','partial','unavailable'].includes(d.state as string));optionalText(d.dataset_version);strings(d.limitations);
  ensure(Array.isArray(d.tasks)&&d.tasks.length===PUBLIC_TASKS.length);let matched=0;
  for(const [i,raw] of d.tasks.entries()){
    const t=object(raw),task=PUBLIC_TASKS[i];keys(t,['task','model','state','reason_code','events','variants']);model(t.model);
    ensure(t.task===task&&same(t.model,record.tasks[task].model)&&Array.isArray(t.events)&&Array.isArray(t.variants));
    if(task==='goals'){ensure(t.state==='not_applicable'&&t.reason_code==='CLASSIFIER_CALIBRATION_NOT_APPLICABLE'&&t.events.length===0&&t.variants.length===0);continue;}
    if(t.state!=='matched'){ensure(['unavailable','unverified'].includes(t.state as string)&&['CALIBRATION_UNAVAILABLE','CALIBRATION_UNVERIFIED'].includes(t.reason_code as string)&&t.events.length===0&&t.variants.length===0);continue;}
    matched++;ensure(t.reason_code===null&&record.tasks[task].status==='computed');
    const assessment=calibrationPeriod(d.assessment,'>='),n=assessment.rows as number,events=task==='wdl'?['H','D','A']:['0','1'];
    ensure(t.events.length===events.length&&t.variants.length===2);const positives=new Map<string,number>();
    t.events.forEach((raw,j)=>{const e=object(raw);keys(e,['event','label','meaning','positive_count']);ensure(e.event===events[j]&&e.label===(task==='wdl'?['Home','Draw','Away']:['Under','Over'])[j]);text(e.meaning);ensure(Number.isSafeInteger(e.positive_count)&&(e.positive_count as number)>=0&&(e.positive_count as number)<=n);positives.set(e.event as string,e.positive_count as number);});
    for(const [j,raw] of t.variants.entries()){
      const v=object(raw),variant=j===0?'raw':'sigmoid';keys(v,['model_id','variant','selected','metrics','bins']);text(v.model_id);
      ensure(v.variant===variant&&v.selected===(variant===record.tasks[task].model.processing));if(v.selected)ensure(v.model_id===record.tasks[task].model.model_id);
      const metrics=object(v.metrics);keys(metrics,task==='wdl'?['log_loss','accuracy','brier','macro_f1']:['log_loss','accuracy','brier','f1','roc_auc','roc_auc_reason']);
      for(const [name,m] of Object.entries(metrics)){
        if(name==='roc_auc_reason'){ensure(m===null);continue;}
        if(name==='roc_auc'&&m===null)continue;number(m);ensure(m>=0&&m<=(name==='log_loss'?1_000_000:task==='wdl'&&name==='brier'?2:1));
      }
      const bins=object(v.bins);keys(bins,events);
      for(const event of events){const series=bins[event];ensure(Array.isArray(series)&&series.length===10);let count=0,hits=0;
        series.forEach((raw,k)=>{const b=object(raw);keys(b,['bin','lower','upper','upper_inclusive','count','mean_probability','observed_frequency']);ensure(b.bin===k&&b.lower===k/10&&b.upper===(k+1)/10&&b.upper_inclusive===(k===9)&&Number.isSafeInteger(b.count)&&(b.count as number)>=0&&(b.count as number)<=n);count+=b.count as number;
          if(b.count===0)ensure(b.mean_probability===null&&b.observed_frequency===null);
          else{number(b.mean_probability);number(b.observed_frequency);ensure(b.mean_probability>=k/10&&(k===9?b.mean_probability<=1:b.mean_probability<(k+1)/10)&&b.observed_frequency>=0&&b.observed_frequency<=1&&Math.abs(b.observed_frequency*(b.count as number)-Math.round(b.observed_frequency*(b.count as number)))<=1e-9);hits+=b.observed_frequency*(b.count as number);}
        });ensure(count===n&&Math.abs(hits-positives.get(event)!)<=1e-8);
      }
    }
  }
  ensure(d.state===(matched===2?'available':matched===1?'partial':'unavailable'));
  if(matched===2)ensure(d.reason_code===null);else ensure(['CALIBRATION_NOT_CONFIGURED','CALIBRATION_UNAVAILABLE','CALIBRATION_UNVERIFIED'].includes(d.reason_code as string));
  if(matched){
    const train=object(d.training);keys(train,['rows','seasons']);ensure(Number.isSafeInteger(train.rows)&&(train.rows as number)>0);strings(train.seasons);
    const fit=calibrationPeriod(d.calibration,'<'),assessment=calibrationPeriod(d.assessment,'>=');ensure(fit.cutoff===assessment.cutoff&&fit.season===assessment.season&&d.dataset_version!==null);
  }else ensure(d.training===null&&d.calibration===null&&d.assessment===null&&d.dataset_version===null);
  return d as PublicCalibration;
}
const REASONS:Record<string,string>={
  EXPLANATION_NOT_RETAINED:'No explanation has been retained for this prediction and task. The saved prediction remains available.',
  EXPLANATION_UNAVAILABLE:'This explanation is unavailable. The saved prediction remains available.',
  EXPLANATION_NOT_CONFIGURED:'A matching explanation setup is not configured for this saved model version. The saved prediction remains available.',
  EXPLANATION_DISABLED:'Reading this explanation is currently disabled. The saved prediction remains available.',
  EXPLANATION_INVALID:'The retained explanation could not be verified for this prediction. The saved prediction remains available.',
  PUBLIC_RECORD_NOT_FOUND:'This saved prediction is not available for general viewing.',
  PUBLIC_RECORD_UNAVAILABLE:'This saved prediction could not be verified for general viewing.',
  INVALID_PUBLIC_QUERY:'The saved prediction request is invalid.',
  CALIBRATION_NOT_CONFIGURED:'Corresponding calibration-evaluation information is not configured. The saved probabilities are unchanged.',
  CALIBRATION_UNAVAILABLE:'Corresponding calibration-evaluation information is unavailable. The saved probabilities are unchanged.',
  CALIBRATION_UNVERIFIED:'The retained assessment could not be matched to this saved model version and processing. No other assessment was substituted.',
  CLASSIFIER_CALIBRATION_NOT_APPLICABLE:'Classifier sigmoid calibration is not applicable to Poisson goal rates or distributions.'};
export function publicPredictionReason(code:string){return REASONS[code]??'The saved prediction could not be read.';}
async function get(url:string,signal:AbortSignal){
  const response=await fetch(url,{method:'GET',signal,credentials:'omit',cache:'no-store'});
  if(!response.ok){const body=await response.json().catch(()=>null);const code=body&&typeof body==='object'&&'error'in body?body.error:null;throw new Error(typeof code==='string'?publicPredictionReason(code):'The saved prediction could not be read.');}
  return response.json();
}
export async function getPublicPredictions(signal:AbortSignal){return parsePublicPredictionList(await get('/api/v1/saved-predictions',signal));}
export async function getPublicPrediction(recordId:string,signal:AbortSignal){ensure(UUID.test(recordId));return parsePublicPrediction(await get(`/api/v1/saved-predictions/${encodeURIComponent(recordId)}`,signal),recordId);}
export async function getPublicExplanation(record:PublicPrediction,task:PublicTaskName,signal:AbortSignal){return parsePublicExplanation(await get(`/api/v1/saved-predictions/${encodeURIComponent(record.record_id)}/explanations/${task}`,signal),record,task);}
export async function getPublicCalibration(record:PublicPrediction,signal:AbortSignal){return parsePublicCalibration(await get(`/api/v1/saved-predictions/${encodeURIComponent(record.record_id)}/calibration`,signal),record);}
