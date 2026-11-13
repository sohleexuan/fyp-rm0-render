import {AuthError} from './admin';

export type CalibrationBin={bin:number;lower:number;upper:number;upper_inclusive:boolean;count:number;mean_probability:number|null;observed_frequency:number|null};
export type CalibrationVariant={model_id:string;variant:'raw'|'sigmoid';selected:boolean;status:'ok';metrics:Record<string,number|null>;bins:Record<string,CalibrationBin[]>;artifact_sha256:string|null};
export type CalibrationTask={task:'wdl'|'ou';candidate_id:string;selected_model_id:string;selected_variant:'raw'|'sigmoid';fit_status:'available';fit_rows:196;fit_class_counts:Record<string,number>;
  base_unchanged:true;raw_minus_sigmoid_log_loss:number;events:{event:string;label:string;meaning:string;positive_count:number}[];variants:CalibrationVariant[]};
type Period={rows:number;season:'2023/24';date_operator:'<'|'>=';cutoff:'2024-01-01';recorded_first_date:string;recorded_last_date:string};
export type CalibrationAssessment={schema_version:'admin-calibration-assessment-v1';state:'available'|'unavailable'|'disabled';issue_code:string|null;read_at_utc:string;
  scope:'validation_selection';cohort:'retrospective_model_selection';dataset_version:'increment1-v1';date_meaning:string;
  fitted_at_utc:null;published_at_utc:null;activated_at_utc:null;source_alignment:{basis:'dated_audit_observations';audit_date:'2026-10-23';runtime_source_bytes_checked:false;observations:{source_name:string;observed_sha256:string;recorded_sha256:string}[]};
  binning:{count:10;method:'equal_width_keep_empty';rule:string};poisson_sigmoid:'not_applicable';independent_final_test:false;prospective_performance_included:false;
  manifest_status:'review_pending'|null;recorded_final_test_authorized:false|null;recorded_final_test_unopened:true|null;recorded_code_commit:string|null;recorded_working_tree_dirty:boolean|null;
  training:{rows:3040;seasons:string[]}|null;calibration:Period|null;assessment:Period|null;tasks:CalibrationTask[];
  metadata:Record<string,{state:string;sha256:string|null;expected_sha256:string}>};
export const CALIBRATION_ISSUES:Record<string,string>={DEVELOPMENT_MODE_DISABLED:'Retrospective calibration display is disabled on this server.',
  METADATA_MISSING:'A required retained metadata file is missing.',METADATA_UNREADABLE:'A required retained metadata file cannot be safely read.',
  METADATA_TOO_LARGE:'A retained metadata file exceeds the read limit.',METADATA_MALFORMED:'A retained metadata file has invalid JSON or values.',
  METADATA_CHANGED:'Retained metadata bytes differ from the audited content. No curves were adopted.',
  METADATA_INCONSISTENT:'The retained identities, partitions, metrics or bins are inconsistent.',METADATA_PROHIBITED_PATH:'The metadata path is not permitted.'};
const SHA=/^[a-f0-9]{64}$/,META=['selection','validation','comparison','checkpoint','protocol'];
const EVENTS={wdl:['H','D','A'],ou:['0','1']};
const METRICS={wdl:['log_loss','accuracy','macro_f1','brier'],ou:['log_loss','accuracy','f1','brier','roc_auc','roc_auc_reason']};
function check(value:unknown):asserts value{if(!value)throw new AuthError(503);}
function object(value:unknown){check(value&&typeof value==='object'&&!Array.isArray(value));return value as Record<string,unknown>;}
function number(value:unknown):value is number{return typeof value==='number'&&Number.isFinite(value);}
function integer(value:unknown):value is number{return Number.isSafeInteger(value)&&(value as number)>=0;}
function hash(value:unknown){check(typeof value==='string'&&SHA.test(value));}
function keys(value:Record<string,unknown>,expected:string[]){check(JSON.stringify(Object.keys(value).sort())===JSON.stringify([...expected].sort()));}
export function parseCalibration(value:unknown):CalibrationAssessment{
  const d=object(value);check(d.schema_version==='admin-calibration-assessment-v1'&&['available','unavailable','disabled'].includes(d.state as string));
  check(typeof d.read_at_utc==='string'&&/^\d{4}-\d\d-\d\dT.*Z$/.test(d.read_at_utc)&&Number.isFinite(Date.parse(d.read_at_utc)));
  check(d.scope==='validation_selection'&&d.cohort==='retrospective_model_selection'&&d.dataset_version==='increment1-v1'&&typeof d.date_meaning==='string'
    &&d.fitted_at_utc===null&&d.published_at_utc===null&&d.activated_at_utc===null&&d.poisson_sigmoid==='not_applicable'&&d.independent_final_test===false&&d.prospective_performance_included===false);
  const alignment=object(d.source_alignment);check(alignment.basis==='dated_audit_observations'&&alignment.audit_date==='2026-10-23'&&alignment.runtime_source_bytes_checked===false&&Array.isArray(alignment.observations)&&alignment.observations.length===2);
  for(const [i,raw] of alignment.observations.entries()){const o=object(raw);check(o.source_name===['validation_data.py','validation_cli.py'][i]);hash(o.observed_sha256);hash(o.recorded_sha256);check(o.observed_sha256!==o.recorded_sha256);}
  const binning=object(d.binning);check(binning.count===10&&binning.method==='equal_width_keep_empty'&&typeof binning.rule==='string');
  const metadata=object(d.metadata);keys(metadata,META);
  for(const raw of Object.values(metadata)){const m=object(raw);check(['valid','not_read','missing','unreadable','too_large','malformed','changed','prohibited_path'].includes(m.state as string));hash(m.expected_sha256);if(m.sha256!==null)hash(m.sha256);if(m.state==='valid')check(m.sha256===m.expected_sha256);}
  check(Array.isArray(d.tasks));
  if(d.state!=='available'){
    check(typeof d.issue_code==='string'&&Object.hasOwn(CALIBRATION_ISSUES,d.issue_code)&&d.tasks.length===0&&d.training===null&&d.calibration===null&&d.assessment===null&&d.manifest_status===null
      &&d.recorded_final_test_authorized===null&&d.recorded_final_test_unopened===null&&d.recorded_code_commit===null&&d.recorded_working_tree_dirty===null);
    check(d.state==='disabled'?d.issue_code==='DEVELOPMENT_MODE_DISABLED'&&Object.values(metadata).every(m=>object(m).state==='not_read'):d.issue_code!=='DEVELOPMENT_MODE_DISABLED');
    return d as unknown as CalibrationAssessment;
  }
  check(d.issue_code===null&&Object.values(metadata).every(m=>object(m).state==='valid')&&d.manifest_status==='review_pending'&&d.recorded_final_test_authorized===false&&d.recorded_final_test_unopened===true
    &&typeof d.recorded_code_commit==='string'&&/^[a-f0-9]{40}$/.test(d.recorded_code_commit)&&typeof d.recorded_working_tree_dirty==='boolean');
  const train=object(d.training);check(train.rows===3040&&JSON.stringify(train.seasons)===JSON.stringify(Array.from({length:8},(_,i)=>`${2015+i}/${String(2016+i).slice(-2)}`)));
  for(const stage of ['calibration','assessment']){
    const p=object(d[stage]);check(p.rows===(stage==='calibration'?196:184)&&p.season==='2023/24'&&p.cutoff==='2024-01-01'&&p.date_operator===(stage==='calibration'?'<':'>=')
      &&p.recorded_first_date===(stage==='calibration'?'2023-08-11':'2024-01-01')&&p.recorded_last_date===(stage==='calibration'?'2023-12-31':'2024-05-19'));
  }
  check(d.tasks.length===2);
  for(const [index,raw] of d.tasks.entries()){
    const t=object(raw),task=index===0?'wdl':'ou',selected=task==='wdl'?'raw':'sigmoid';
    check(t.task===task&&t.candidate_id===`lr_${task}_C`&&t.selected_variant===selected&&t.selected_model_id===`lr_${task}_C_${selected}`&&t.fit_status==='available'&&t.fit_rows===196&&t.base_unchanged===true&&number(t.raw_minus_sigmoid_log_loss));
    const fit=object(t.fit_class_counts),expected:Record<string,number>=task==='wdl'?{H:94,D:36,A:66}:{'0':73,'1':123};keys(fit,Object.keys(expected));check(Object.entries(expected).every(([key,n])=>fit[key]===n));
    check(Array.isArray(t.events)&&t.events.length===EVENTS[task].length&&Array.isArray(t.variants)&&t.variants.length===2);
    const positives:Record<string,number>={};
    for(const [i,event] of t.events.entries()){const e=object(event);check(e.event===EVENTS[task][i]&&e.label===(task==='wdl'?['Home','Draw','Away']:['Under','Over'])[i]
      &&typeof e.meaning==='string'&&e.positive_count===(task==='wdl'?[81,46,57]:[61,123])[i]);positives[e.event as string]=e.positive_count as number;}
    for(const [i,variant] of t.variants.entries()){
      const a=object(variant),mode=i===0?'raw':'sigmoid';check(a.variant===mode&&a.model_id===`lr_${task}_C_${mode}`&&a.status==='ok'&&a.selected===(mode===selected));
      if(mode===selected)hash(a.artifact_sha256);else check(a.artifact_sha256===null);
      const metrics=object(a.metrics);keys(metrics,METRICS[task]);for(const [name,n] of Object.entries(metrics))check(name==='roc_auc_reason'?n===null:number(n)&&n>=0&&n<=(name==='log_loss'?1_000_000:task==='wdl'&&name==='brier'?2:1));
      const curves=object(a.bins);keys(curves,EVENTS[task]);
      for(const [event,rows] of Object.entries(curves)){
        check(Array.isArray(rows)&&rows.length===10);let count=0,hits=0;
        for(const [i,raw] of rows.entries()){
          const b=object(raw);keys(b,['bin','lower','upper','upper_inclusive','count','mean_probability','observed_frequency']);
          check(b.bin===i&&b.lower===i/10&&b.upper===(i+1)/10&&b.upper_inclusive===(i===9)&&integer(b.count)&&b.count<=184);count+=b.count;
          if(b.count===0)check(b.mean_probability===null&&b.observed_frequency===null);
          else{const p=b.mean_probability,f=b.observed_frequency;check(number(p)&&number(f)&&p>=i/10&&(i===9?p<=1:p<(i+1)/10)&&f>=0&&f<=1&&Math.abs(f*b.count-Math.round(f*b.count))<=1e-9);hits+=f*b.count;}
        }
        check(count===184&&Math.abs(hits-positives[event])<=1e-8);
      }
    }
    const variants=t.variants as unknown as CalibrationVariant[];check(Math.abs((t.raw_minus_sigmoid_log_loss as number)-(variants[0].metrics.log_loss!-variants[1].metrics.log_loss!))<=1e-12);
  }
  return d as unknown as CalibrationAssessment;
}
export async function fetchCalibration(signal:AbortSignal){
  const response=await fetch('/api/v1/admin/calibration',{credentials:'same-origin',cache:'no-store',signal});
  if(!response.ok)throw new AuthError(response.status);
  return parseCalibration(await response.json());
}
