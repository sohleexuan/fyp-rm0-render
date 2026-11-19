import type { UpcomingFixture } from './upcoming';
import { CURRENT_ISSUES } from './current-season';
import { CONDITION_REASONS } from './upcoming';
import {parseReceipt} from './development-history';
import type {SaveReceipt} from './development-history';

export const PREVIEW_REASONS: Record<string,string> = {
  STRICT_FIXTURE_REVISION_MISMATCH:'The accepted fixture changed. This strict snapshot cannot be used for generation.',
  PREVIEW_CLEANUP_UNCONFIRMED:'The previous preview process has not been confirmed stopped and reaped. Another preview cannot start.',
  PREVIEW_PROCESS_BUSY:'The previous preview process is still being tracked. Another preview cannot start.',
  PREVIEW_RUNTIME_CLOSED:'The local preview runtime has been closed. No new preview can start.',
  HISTORY_NOT_CONFIGURED:'Prediction storage is not configured. No development preview was generated.',
  PREVIEW_SAVE_FAILED:'Generation finished, but database saving was not confirmed. Retry saving this same execution; no model will run again.',
  DEVELOPMENT_MODE_DISABLED:'Local development preview mode is disabled.',
  PREVIEW_BUSY:'Another match is being processed. No task was queued. Try again after it completes.',
  UNSUPPORTED_SEASON:'The match does not belong to the supported server season.',
  SCHEDULE_INVALID:'The cached schedule could not be verified. No preview is available.',
  FIXTURE_NOT_UPCOMING:'The match is no longer in the upcoming schedule.', FIXTURE_IDENTITY_CHANGED:'The match identity changed. Refresh the fixture selection.',
  MATCH_CONDITIONS_BLOCKED:'Kickoff, match status or team mappings block this preview.', SCHEDULE_NOT_FRESH:'The schedule is stale. An administrator must explicitly refresh data.',
  INPUT_EVIDENCE_MISSING:'Server input evidence is missing.', INPUT_REFRESH_IN_PROGRESS:'Data refresh is running. Recheck after it completes.',
  STRICT_INPUT_CHECKS_INCOMPLETE:'The local strict forecast requires passing snapshot, freshness, source authentication and model compatibility checks.',
  STRICT_EXECUTION_TIME_INVALID:'The local execution times could not be verified before kickoff.',
  STRICT_MODEL_OUTPUTS_INCOMPLETE:'The local strict forecast requires all three selected models to return a computed result.',
  STRICT_MODEL_BINDING_UNVERIFIED:'The selected model versions or artifacts could not be verified for this execution.',
  CONTROLLED_EXECUTION_NOT_AUTHORIZED:'Local controlled execution requires an authorized active model registry.',
  PINNED_RUNNER_UNAVAILABLE:'The configured local runner cannot execute the selected model versions.',
  PINNED_EXECUTION_BINDING_MISMATCH:'The worker returned an output that disagrees with the selected model version binding.',
  STRICT_ARCHIVE_REFRESH_UNAVAILABLE:'The local strict forecast reads the retained archive. Refresh is unavailable from this page.',
  MODEL_RUNTIME_UNAVAILABLE:'The development model runtime is unavailable.', DEVELOPMENT_RUN_LIMIT:'The server development run limit has been reached.',
  DEVELOPMENT_GET_LIMIT:'The development provider request limit has been reached. No additional request was made.',
  PREVIEW_EXECUTION_FAILED:'The preview process failed or exceeded its time limit. No result is available.', ALL_TASKS_UNAVAILABLE:'All model tasks were unavailable.',
  PREVIEW_TIMEOUT:'The preview exceeded its 120-second execution limit. No result is available.',
  PREVIEW_CHILD_FAILED:'The local model process failed. No preview output was substituted.', PREVIEW_BINDING_MISMATCH:'The model output did not match the requested inputs.',
  REFRESH_ALREADY_RUNNING:'A data refresh is already running; no duplicate provider request was made.', REFRESH_FAILED:'Data refresh failed. Previous data and acquisition time were retained.',
  BINDING_NOT_SATISFIED:'Input content or target binding failed.', COVERAGE_NOT_SATISFIED:'Captured prior-result inventory is incomplete.',
  AVAILABILITY_NOT_SATISFIED:'Input content was not observed by the cutoff.', HISTORY_NOT_SATISFIED:'The existing history or feature completeness requirements are not met.',
  DATA_AGE_NOT_SATISFIED:'The 300-second data age limit was exceeded. Explicit refresh is required.', TIMING_NOT_SATISFIED:'Cutoff, build or kickoff time checks failed.',
  ...CURRENT_ISSUES, ...CONDITION_REASONS,
};
export function previewReason(code: string | null) { return code?.split(',').map(c=>PREVIEW_REASONS[c] ?? 'The development request could not be completed.').join(' ') ?? ''; }
type Market = {labels:string[]; probabilities:number[]; calibration:string; origin:string};
type Goals = {expected_home_goals:number;expected_away_goals:number;K:number;tail_mass:number;home_goal_distribution:number[];away_goal_distribution:number[];
  top_scorelines:{home_goals:number;away_goals:number;probability:number}[];wdl_probabilities:number[];ou_probabilities:number[];
  origin:'selected_poisson_role';derived_wdl_origin:'poisson_derived';derived_ou_origin:'poisson_derived'};
export type PreviewTask = {status:'computed'|'unavailable';model_id:string;processing:'raw'|'sigmoid';output:Market|Goals|null;reason:string|null};
export type Preview = {schema_version:'development-preview-v1';mode:'development_preview';provider_match_id:number;fixed_match_id?:number;selection_scope?:'supported_season_window';
  state:'disabled'|'idle'|'running'|'saving'|'save_failed'|'complete'|'partial'|'blocked'|'failed';reason_code:string|null;predictions_available:false;publishable:false;strict_snapshot_passed:false;
  checked_at_utc:string;execution_id?:string;input_revision?:string;data_fetched_at_utc?:string;completed_at_utc?:string;input_cutoff_utc?:string;missing_shot_features?:number;
  execution_scope?:'local_strict_forecast';snapshot_checks_passed?:true;started_at_utc?:string;feature_snapshot_sha256?:string;
  tasks:Record<'wdl'|'ou'|'goals',PreviewTask>|null;
  save_receipt?:SaveReceipt;
  // Auxiliary evidence is independently validated by currentProcessing. Missing
  // or inconsistent metadata must not discard otherwise validated outputs.
  processing_context?:unknown};
function ensure(value: unknown): asserts value { if(!value) throw new Error('Development preview response could not be verified.'); }
function object(value: unknown) { ensure(value && typeof value==='object' && !Array.isArray(value)); return value as Record<string,unknown>; }
function finite(n: unknown): n is number { return typeof n==='number' && Number.isFinite(n); }
function probabilities(value: unknown,count:number) { ensure(Array.isArray(value) && value.length===count && value.every(p=>finite(p)&&p>=0&&p<=1) && Math.abs(value.reduce((a,b)=>a+b,0)-1)<1e-9); }
function instant(value: unknown): asserts value is string { ensure(typeof value==='string' && /^\d{4}-\d{2}-\d{2}T.*(?:Z|\+00:00)$/.test(value) && Number.isFinite(Date.parse(value))); }
export function parsePreview(value:unknown, fixture:UpcomingFixture): Preview {
  const d=object(value); ensure(d.schema_version==='development-preview-v1' && d.mode==='development_preview' && d.provider_match_id===fixture.provider_match_id);
  ensure(d.predictions_available===false && d.publishable===false && d.strict_snapshot_passed===false);
  ensure(['disabled','idle','running','saving','save_failed','complete','partial','blocked','failed'].includes(d.state as string)); instant(d.checked_at_utc);
  ensure(d.reason_code===null || typeof d.reason_code==='string');
  if(['running','saving','save_failed','complete','partial'].includes(d.state as string))ensure(typeof d.execution_id==='string'&&/^[a-f0-9-]{36}$/i.test(d.execution_id));
  if(d.save_receipt!==undefined)parseReceipt(d.save_receipt,fixture.provider_match_id,d.execution_id as string);
  if(d.fixture) {
    const selected=object(d.fixture);
    ensure(selected.provider_match_id===fixture.provider_match_id && selected.season_id===fixture.season_id && selected.status===fixture.status
      && selected.kickoff_at_utc===fixture.kickoff_at_utc && selected.provider_updated_at_utc===fixture.provider_updated_at_utc
      && object(selected.home_team).provider_id===fixture.home_team.provider_id && object(selected.away_team).provider_id===fixture.away_team.provider_id
      && object(selected.home_team).canonical_team_id===fixture.home_team.canonical_team_id && object(selected.away_team).canonical_team_id===fixture.away_team.canonical_team_id);
  }
  if(d.state==='complete'||d.state==='partial') {
    instant(d.input_cutoff_utc); instant(d.completed_at_utc);
    if(d.execution_scope==='local_strict_forecast'){
      instant(d.started_at_utc);
      ensure(d.state==='complete'&&d.snapshot_checks_passed===true&&typeof d.feature_snapshot_sha256==='string'
        &&/^[a-f0-9]{64}$/.test(d.feature_snapshot_sha256)&&Date.parse(d.input_cutoff_utc)<=Date.parse(d.started_at_utc)
        &&Date.parse(d.started_at_utc)<=Date.parse(d.completed_at_utc));
    }else{
      instant(d.data_fetched_at_utc);
      ensure(Date.parse(d.data_fetched_at_utc)<=Date.parse(d.input_cutoff_utc));
    }
    ensure(Date.parse(d.input_cutoff_utc)<=Date.parse(d.completed_at_utc)
      && Date.parse(d.completed_at_utc)<=Date.parse(d.checked_at_utc) && fixture.kickoff_at_utc && Date.parse(d.checked_at_utc)<Date.parse(fixture.kickoff_at_utc));
    ensure(typeof d.input_revision==='string' && /^[a-f0-9]{64}$/.test(d.input_revision));
    ensure(Number.isInteger(d.missing_shot_features) && (d.missing_shot_features as number)>=0 && (d.missing_shot_features as number)<=4);
    const tasks=object(d.tasks); ensure(Object.keys(tasks).length===3);
    const ids={wdl:'lr_wdl_C_raw',ou:'lr_ou_C_sigmoid',goals:'poisson_goals_CS_raw'};
    let computed=0;
    for(const task of ['wdl','ou','goals'] as const) {
      const t=object(tasks[task]); ensure(t.model_id===ids[task] && t.processing===(task==='ou'?'sigmoid':'raw'));
      ensure(t.status==='computed'||t.status==='unavailable');
      if(t.status==='unavailable') { ensure(t.output===null); continue; }
      computed++; const o=object(t.output);
      if(task==='goals') {
        ensure(finite(o.expected_home_goals)&&o.expected_home_goals>0 && finite(o.expected_away_goals)&&o.expected_away_goals>0);
        ensure(Number.isInteger(o.K)&&(o.K as number)>=10&&(o.K as number)<=100 && finite(o.tail_mass)&&o.tail_mass>=0&&o.tail_mass<=1e-10);
        probabilities(o.home_goal_distribution,(o.K as number)+1); probabilities(o.away_goal_distribution,(o.K as number)+1);
        probabilities(o.wdl_probabilities,3); probabilities(o.ou_probabilities,2);
        ensure(o.origin==='selected_poisson_role' && o.derived_wdl_origin==='poisson_derived' && o.derived_ou_origin==='poisson_derived');
        ensure(Array.isArray(o.top_scorelines)&&o.top_scorelines.length===5);
        for(const v of o.top_scorelines) { const s=object(v); ensure(Number.isInteger(s.home_goals)&&Number.isInteger(s.away_goals)
          && (s.home_goals as number)>=0&&(s.away_goals as number)>=0&&(s.home_goals as number)<= (o.K as number)&&(s.away_goals as number)<= (o.K as number)
          &&finite(s.probability)&&s.probability>=0&&s.probability<=1); }
      } else {
        ensure(JSON.stringify(o.labels)===JSON.stringify(task==='wdl'?['H','D','A']:['Under','Over'])); probabilities(o.probabilities,task==='wdl'?3:2);
        ensure(o.calibration===(task==='ou'?'sigmoid':'none')&&o.origin==='selected_classifier_role');
      }
    }
    ensure(d.state===(computed===3?'complete':'partial')&&computed>0);
  } else ensure(d.tasks===null);
  return d as unknown as Preview;
}
export class PreviewRequestError extends Error { constructor(public status:number) { super(status===401?'Sign in as an administrator to refresh data or generate a development preview.':status===403?'This operation requires administrator access and the configured local origin.':'Development preview service unavailable. No current output is available.'); } }
async function request(path:string,signal:AbortSignal,post=false) {
  const response=await fetch(path,{signal,cache:'no-store',credentials:'same-origin',...(post?{method:'POST',headers:{'Content-Type':'application/json','X-FYP-Admin':'1'},body:'{}'}:{})});
  if(!response.ok) throw new PreviewRequestError(response.status); return response.json() as Promise<unknown>;
}
export async function getPreview(fixture:UpcomingFixture,signal:AbortSignal,generate=false) {
  const result=parsePreview(await request(`/api/v1/upcoming-fixtures/${fixture.provider_match_id}/development-preview`,signal,generate),fixture);
  // A live successful generation must carry a committed database receipt.
  // Historical snapshots remain readable without this newer response metadata.
  if(result.state==='complete'||result.state==='partial')ensure(result.save_receipt);
  return result;
}
export async function refreshPreviewData(fixture:UpcomingFixture,signal:AbortSignal) {
  const d=object(await request(`/api/v1/admin/upcoming-fixtures/${fixture.provider_match_id}/refresh`,signal,true));
  ensure(d.provider_match_id===fixture.provider_match_id && ['refreshed','failed','refreshing','disabled','blocked'].includes(d.state as string)
    && d.predictions_available===false && (d.reason_code===null||typeof d.reason_code==='string'));
  return {state:d.state as string,reason_code:d.reason_code as string|null};
}
export type {Market,Goals};
