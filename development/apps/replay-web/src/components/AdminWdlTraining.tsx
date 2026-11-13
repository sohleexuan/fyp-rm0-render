import {useCallback,useEffect,useRef,useState} from 'react';
import {AuthError,notifySessionCleared} from '../api/admin';
import {fetchTraining,startTraining,interruptTraining,trainingReason,TrainingRequestError} from '../api/admin-wdl-training';
import type {TrainingStatus} from '../api/admin-wdl-training';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {sourceLabel} from '../api/training-execution-sources';
export function AdminWdlTraining({onUnauthorized}:{onUnauthorized:()=>void}){
  const [data,setData]=useState<TrainingStatus|null>(null),[busy,setBusy]=useState(false),[note,setNote]=useState('');
  const pending=useRef<AbortController|null>(null);
  useProtectedPreviewSession(data!==null||busy,()=>{pending.current?.abort();setData(null);setBusy(false);setNote('Administrator session ended. Training details cleared.');});
  const read=useCallback(async()=>{
    pending.current?.abort();const c=new AbortController();pending.current=c;setData(null);setBusy(true);setNote('');
    try{const value=await fetchTraining(c.signal);if(!c.signal.aborted)setData(value);}
    catch(e){if(c.signal.aborted)return;if(e instanceof AuthError){notifySessionCleared();onUnauthorized();}else setNote('WDL training status unavailable or unverified.');}
    finally{if(!c.signal.aborted){pending.current=null;setBusy(false);}}
  },[onUnauthorized]);
  useEffect(()=>{void read();return()=>pending.current?.abort();},[read]);
  async function action(interruptId?:string){
    if(!data||pending.current&&!pending.current.signal.aborted)return;
    const c=new AbortController();pending.current=c;setBusy(true);setNote('');
    let receipt='';
    try{
      const j=interruptId?await interruptTraining(interruptId,c.signal):await startTraining(data,crypto.randomUUID(),c.signal);
      if(c.signal.aborted)return;
      receipt=interruptId?`Termination requested. Cleanup ${j.cleanup_confirmed?'confirmed':'not confirmed; further execution remains blocked'}.`:`Training job accepted: ${j.job_id}. Acceptance is not training completion or model approval.`;
      setNote(receipt);
      setData(null);const next=await fetchTraining(c.signal);if(!c.signal.aborted)setData(next);
    }catch(e){if(c.signal.aborted)return;setData(null);if(e instanceof AuthError){notifySessionCleared();onUnauthorized();}else setNote(receipt?`${receipt} Latest status could not be read. Read status again.`:e instanceof TrainingRequestError?e.message:'The training operation was not confirmed.');}
    finally{if(!c.signal.aborted){pending.current=null;setBusy(false);}}
  }
  return <section className="admin-data-sources" aria-label="Controlled WDL training"><h3>Controlled WDL training</h3>
    <p>FR43 · WDL only · selected logistic regression / raw probabilities. Default disabled. Training completion does not qualify, register or activate a model.</p>
    {busy&&<p role="status">Reading or requesting a bounded training operation…</p>}{note&&<p role="status">{note}</p>}
    {data&&<>
      <p>Training enabled: {String(data.enabled)}. Execution authorized: {String(data.execution_authorized)}.</p>
      <p>Execution source binding: {sourceLabel(data.plan.execution_sources)} Historical selection and amendment identities remain separate; exact-v1 frozen evidence bytes remain unavailable.</p>
      <dl><dt>Server plan</dt><dd>{data.plan.plan_id}</dd><dt>Dataset snapshot</dt><dd>{data.plan.dataset_snapshot_id}</dd>
        <dt>Training configuration</dt><dd>{data.plan.configuration_id} · {data.plan.selected_model_id} · raw</dd>
        <dt>Plan SHA-256</dt><dd>{data.plan_sha256}</dd><dt>Configuration SHA-256</dt><dd>{data.plan.configuration_sha256}</dd>
        <dt>Feature configuration SHA-256</dt><dd>{data.plan.feature_configuration_sha256}</dd>
        <dt>Chronological boundaries</dt><dd>Training: {data.plan.train_seasons.join(', ')} (3040 rows). Validation-selection: 2023/24 from 2024-01-01 (184 rows). No calibration partition or final-test payload.</dd></dl>
      <details><summary>Ordered C input features</summary><ol>{data.plan.feature_names.map(n=><li key={n}>{n}</li>)}</ol></details>
      <p>Evidence: {data.plan.evidence_kind==='synthetic_test'?'Synthetic test inputs and fake trainer only':'Retained plan; authorized training-only input evidence must be supplied separately'}. Input bytes and source hashes are checked on explicit start; a passive view does not load datasets.</p>
      <ul aria-label="WDL training blockers">{data.blocking_reasons.map(r=><li key={r}>{trainingReason(r)}</li>)}</ul>
      <button type="button" disabled={busy||data.blocking_reasons.length>0} onClick={()=>{void action();}}>Start controlled WDL training</button>
      <h4>Retained WDL jobs</h4>{!data.jobs.length?<p>No retained training jobs.</p>:data.jobs.map(j=><article className="data-source-card" key={j.job_id} aria-label={`WDL training job ${j.job_id}`}>
        <h5>{j.job_id} · {j.state}</h5><p>{trainingReason(j.reason_code)}</p>
        <p>Retained execution source binding: {sourceLabel(j.plan.execution_sources)}</p>
        <p>{j.plan.evidence_kind==='synthetic_test'?'Synthetic test evidence / fake trainer':'Authorized input job; qualification remains separate'} · administrator {j.administrator}</p>
        <dl><dt>Created (UTC)</dt><dd>{j.created_at_utc}</dd><dt>Started (UTC)</dt><dd>{j.started_at_utc??'Unknown / not started'}</dd>
          <dt>Completion (UTC)</dt><dd>{j.completed_at_utc??'Unknown / not confirmed'}</dd><dt>Measured running interval</dt><dd>{j.duration_seconds===null?'Unknown':`${j.duration_seconds} seconds (monotonic elapsed)`}</dd>
          <dt>Stage / progress</dt><dd>{j.stage} · percentage unknown</dd><dt>Accepted input rows</dt><dd>Training {j.counts.train??'unknown'} / validation-selection {j.counts.validation_selection??'unknown'}</dd>
          <dt>Job plan SHA-256</dt><dd>{j.plan_sha256}</dd><dt>Cleanup confirmed</dt><dd>{String(j.cleanup_confirmed)}</dd></dl>
        {j.termination_requested_at_utc&&<p>Termination requested (UTC): {j.termination_requested_at_utc}. A request alone is not confirmed process exit.</p>}
        {j.outputs&&<><p>Outputs awaiting review · Not validated / Not active</p><dl><dt>New artifact reference</dt><dd>{j.outputs.artifact_id} · {j.outputs.artifact_sha256}</dd><dt>Validation evaluation reference</dt><dd>{j.outputs.evaluation_id} · {j.outputs.evaluation_sha256}</dd></dl>{j.outputs.integration_blockers.map(r=><p key={r}>{trainingReason(r)}</p>)}</>}
        {['queued','running'].includes(j.state)&&<button disabled={busy} type="button" onClick={()=>{void action(j.job_id);}}>Request training interruption</button>}
      </article>)}
      <p>At most {data.history_limit} retained jobs, one active job and a {data.plan.limit_seconds}-second worker limit. No automatic rerun after restart. Unresolved cleanup blocks another execution.</p>
    </>}
    <button type="button" disabled={busy} onClick={()=>{void read();}}>Read WDL training status</button>
    <p>Separate job-owned staging preserves earlier models and active FR42 bindings. No model search, sigmoid fitting, O/U or Poisson retraining, automatic promotion or activation. Development preview / Not publishable. Predictions remain unavailable; the strict snapshot remains unpassed.</p>
  </section>;
}
