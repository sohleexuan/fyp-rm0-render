import {Fragment, useCallback, useEffect, useRef, useState} from 'react';
import {AuthError} from '../api/admin';
import {COUNT_LABELS,fetchRefreshStatus,refreshReason,runControlledRefresh} from '../api/controlled-refresh';
import type {RefreshStatus} from '../api/controlled-refresh';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';

const unknown='Unknown / not recorded';
export function AdminControlledRefresh({onUnauthorized}:{onUnauthorized:()=>void}) {
  const [data,setData]=useState<RefreshStatus|null>(null);
  const [selected,setSelected]=useState('');const [busy,setBusy]=useState(false);const [note,setNote]=useState('');
  const pending=useRef<AbortController|null>(null);
  useProtectedPreviewSession(data!==null||busy,()=>{
    pending.current?.abort();setData(null);setSelected('');setBusy(false);setNote('Administrator session ended. Refresh status cleared.');
  });
  const accept=useCallback((value:RefreshStatus)=>{setData(value);setSelected(old=>value.targets.some(t=>String(t.provider_match_id)===old)?old:String(value.targets[0]?.provider_match_id??''));},[]);
  const load=useCallback(async(refresh=false,match='')=>{
    // Synchronous guard also covers two clicks before React commits disabled.
    if(pending.current&&!pending.current.signal.aborted)return;
    const controller=new AbortController();pending.current=controller;setBusy(true);setNote('');
    try{
      if(refresh){
        const result=await runControlledRefresh(Number(match),controller.signal);
        if(controller.signal.aborted)return;
        accept(result.status);setNote(result.state==='refreshed'?`Refresh completed. ${refreshReason(result.reason_code)} Recheck preparation before any separate development preview.`:refreshReason(result.reason_code));
      }else{
        const result=await fetchRefreshStatus(controller.signal);if(!controller.signal.aborted)accept(result);
      }
    }catch(error){
      if(controller.signal.aborted)return;
      if(error instanceof AuthError&&(error.status===401||error.status===403)){setData(null);setSelected('');onUnauthorized();}
      else setNote('Refresh status unavailable or the operation was not confirmed. Retained cache times are not changed by this message.');
    }finally{if(!controller.signal.aborted){setBusy(false);pending.current=null;}}
  },[accept,onUnauthorized]);
  useEffect(()=>{void load();return()=>pending.current?.abort();},[load]);
  return <section className="panel" aria-label="Controlled data refresh">
    <h4>Controlled data refresh</h4>
    <p>FR40 · Administrator action · football-data.org EPL. One captured season list updates fixture and validated completed-result data in the local operating cache, not a database import.</p>
    <p>Only explicitly supplied team shots and shots on target are supported optional statistics. Absent or invalid fields stay missing. Other statistical sources are unsupported; a fixture refresh does not refresh them.</p>
    {busy&&<p role="status">{data?'Processing the explicit action or reading its status…':'Loading refresh metadata…'}</p>}
    {note&&<p role="status">{note}</p>}
    {data&&<>
      <p>Operation availability: <strong>{data.state}</strong>. {refreshReason(data.reason_code)}</p>
      <p>Supported season: {data.target_season?.season_label??unknown}. Provider requests recorded in this process: {data.provider_gets??unknown} / {data.request_ceiling}.
        {data.retry_after_seconds!==null&&` Retry eligible in ${data.retry_after_seconds} seconds at this status check.`}</p>
      <p>Supported cached target fixtures in the current 14 UTC day window: {data.targets.length}. These are refresh targets, not prediction-eligibility confirmations.</p>
      <label>Refresh target match<select value={selected} disabled={busy||data.state!=='ready'} onChange={e=>setSelected(e.target.value)}>
        {data.targets.length===0&&<option value="">No supported cached target</option>}
        {data.targets.map(t=><option key={t.provider_match_id} value={t.provider_match_id}>{t.home_team} v {t.away_team} · {t.season_label} · {t.provider_match_id}</option>)}
      </select></label>
      <button type="button" disabled={busy||data.state!=='ready'||!selected} onClick={()=>{void load(true,selected);}}>Refresh EPL fixtures and results</button>
      <h5>Current / last acquisition attempt</h5>
      {data.last_attempt?<>
        <p>{data.last_attempt.state}. {refreshReason(data.last_attempt.reason_code)}</p>
        <dl><dt>Attempt started (UTC)</dt><dd>{data.last_attempt.started_at_utc}</dd>
          <dt>Attempt completed (UTC)</dt><dd>{data.last_attempt.completed_at_utc??unknown}</dd>
          <dt>Processing duration</dt><dd>{data.last_attempt.duration_seconds===null?unknown:`${data.last_attempt.duration_seconds} seconds (monotonic elapsed time)`}</dd>
          {(Object.keys(COUNT_LABELS)as(keyof typeof COUNT_LABELS)[]).map(k=><Fragment key={k}><dt>{COUNT_LABELS[k]}</dt><dd>{data.last_attempt!.counts[k]??unknown}</dd></Fragment>)}
        </dl>
      </>:<p>No recorded acquisition attempt is available. Legacy missing counts and completion times remain unknown.</p>}
      <p className="small">Fetched counts include all returned statuses. Accepted counts include only valid FINISHED full-time results; other inventory records are excluded from that result projection. Persisted counts describe the captured inventory in the operating cache, not inserted result rows. Shot counts are individual fields on accepted results, not matches.</p>
      <h5>Last retained successful retrieval</h5>
      {data.last_successful?<dl>
        <dt>Actual data retrieval (UTC)</dt><dd>{data.last_successful.fetched_at_utc}</dd>
        <dt>Retained cache state</dt><dd>{data.last_successful.state}. {refreshReason(data.last_successful.reason_code)}</dd>
        <dt>Retained inventory records</dt><dd>{data.last_successful.inventory_records}</dd>
        <dt>Retained accepted completed results</dt><dd>{data.last_successful.accepted_completed_results}</dd>
        <dt>Results with missing shot statistics</dt><dd>{data.last_successful.missing_shot_statistics}</dd>
      </dl>:<p>No successful retained retrieval is recorded.</p>}
    </>}
    <button type="button" disabled={busy} onClick={()=>{void load();}}>Read refresh status</button>
    <p className="small">Status reads do not acquire data. Retrieval, provider update, match completion and publication times are distinct. Refresh does not link results, establish evaluation eligibility or source authenticity, accept the strict snapshot, activate models, or generate/save predictions. Development preview / Not publishable. Predictions remain unavailable.</p>
  </section>;
}
