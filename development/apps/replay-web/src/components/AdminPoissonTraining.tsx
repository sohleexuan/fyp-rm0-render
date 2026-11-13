import {useCallback,useEffect,useRef,useState} from 'react';
import {AuthError,notifySessionCleared} from '../api/admin';
import {TrainingRequestError} from '../api/admin-wdl-training';
import {fetchPoissonTraining,startPoissonTraining,interruptPoissonTraining,poissonTrainingReason} from '../api/admin-poisson-training';
import type {PoissonTrainingStatus} from '../api/admin-poisson-training';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {sourceLabel} from '../api/training-execution-sources';
export function AdminPoissonTraining({onUnauthorized}:{onUnauthorized:()=>void}){
  const [data,setData]=useState<PoissonTrainingStatus|null>(null),[busy,setBusy]=useState(false),[note,setNote]=useState('');
  const pending=useRef<AbortController|null>(null);
  useProtectedPreviewSession(data!==null||busy,()=>{pending.current?.abort();setData(null);setBusy(false);setNote('Administrator session ended. Poisson training details cleared.');});
  const read=useCallback(async()=>{
    pending.current?.abort();const c=new AbortController();pending.current=c;setBusy(true);setData(null);setNote('');
    try{const d=await fetchPoissonTraining(c.signal);if(!c.signal.aborted)setData(d);}
    catch(e){if(c.signal.aborted)return;if(e instanceof AuthError){notifySessionCleared();onUnauthorized();}else setNote('Poisson training status unavailable or unverified.');}
    finally{if(!c.signal.aborted){pending.current=null;setBusy(false);}}
  },[onUnauthorized]);
  useEffect(()=>{void read();return()=>pending.current?.abort();},[read]);
  async function action(jobId?:string){
    if(!data||pending.current&&!pending.current.signal.aborted)return;
    const c=new AbortController();pending.current=c;setBusy(true);setNote('');let receipt='';
    try{
      const j=jobId?await interruptPoissonTraining(jobId,c.signal):await startPoissonTraining(data,crypto.randomUUID(),c.signal);if(c.signal.aborted)return;
      receipt=jobId?`Termination requested. Child cleanup ${j.cleanup_confirmed?'confirmed; the parent handler may still be settling':'unconfirmed; further execution remains blocked'}.`:`Poisson job accepted: ${j.job_id}. Acceptance is not completed goal-model fitting, completion or qualification.`;
      setNote(receipt);setData(null);const next=await fetchPoissonTraining(c.signal);if(!c.signal.aborted)setData(next);
    }catch(e){if(c.signal.aborted)return;setData(null);if(e instanceof AuthError){notifySessionCleared();onUnauthorized();}else setNote(receipt?`${receipt} Latest status could not be read.`:e instanceof TrainingRequestError?e.message:'The Poisson training operation was not confirmed.');}
    finally{if(!c.signal.aborted){pending.current=null;setBusy(false);}}
  }
  return <section className="admin-data-sources" aria-label="Controlled Poisson training"><h3>Controlled Poisson goal-model training</h3>
    <p>FR43 · Poisson only · Default disabled. Development preview / Not publishable. Training completion is not model qualification or activation.</p>
    {busy&&<p role="status">Reading or requesting a bounded Poisson operation…</p>}{note&&<p role="status">{note}</p>}
    {data&&<>
      <p>Training enabled: {String(data.enabled)}. Execution authorized: {String(data.execution_authorized)}.</p>
      <p>Execution source binding: {sourceLabel(data.plan.execution_sources)} Historical selection and amendment remain separate; exact-v1 frozen evidence bytes remain unavailable.</p>
      <dl><dt>Server plan</dt><dd>{data.plan.plan_id}</dd><dt>Dataset snapshot</dt><dd>{data.plan.dataset_snapshot_id}</dd>
        <dt>Selected configuration / processing</dt><dd>poisson_goals_CS_raw · raw goal rates · no calibration</dd>
        <dt>Plan SHA-256</dt><dd>{data.plan_sha256}</dd><dt>Configuration SHA-256</dt><dd>{data.plan.configuration_sha256}</dd>
        <dt>Planned partitions</dt><dd>Training: 2015/16–2022/23, 3040 rows. Validation-selection: 2023/24 from 2024-01-01, 184 rows. No calibration partition or final-test payload.</dd>
        <dt>Targets</dt><dd>home_goals / away_goals · separate fitted pipelines · expected goals per match</dd></dl>
      <p>Planned stages: {data.plan.planned_stages.join(' → ')}. Accepted input counts are not observed fitting progress. Unknown progress remains unknown.</p>
      <p>{data.plan.evidence_kind==='synthetic_test'?'Synthetic test inputs, fake numerical helpers and NON-MODEL bytes only.':'Separately authorized, pinned training and validation-selection inputs and qualified sources are required.'}</p>
      <details><summary>Ordered Poisson CS features</summary><ol>{data.plan.feature_names.map(n=><li key={n}>{n}</li>)}</ol></details>
      <ul aria-label="Poisson training blockers">{data.blocking_reasons.map(r=><li key={r}>{poissonTrainingReason(r)}</li>)}</ul>
      <button disabled={busy||data.blocking_reasons.length>0} onClick={()=>{void action();}}>Start controlled Poisson training</button>
      <h4>Retained Poisson jobs</h4>{!data.jobs.length?<p>No retained Poisson training jobs.</p>:data.jobs.map(j=><article className="data-source-card" key={j.job_id} aria-label={`Poisson training job ${j.job_id}`}>
        <h5>{j.job_id} · {j.state}</h5><p>{poissonTrainingReason(j.reason_code)}</p>
        <p>{j.plan.evidence_kind==='synthetic_test'?'Synthetic test evidence / fake trainer':'Authorized input job; awaiting separate review'} · administrator {j.administrator}</p>
        <p>Retained execution source binding: {sourceLabel(j.plan.execution_sources)}</p>
        <details><summary>Retained input and feature references</summary><dl>
          <dt>Dataset snapshot</dt><dd>{j.plan.dataset_snapshot_id}</dd>
          <dt>Configuration ID / SHA-256</dt><dd>{j.plan.configuration_id} · {j.plan.configuration_sha256}</dd>
          <dt>Feature configuration SHA-256</dt><dd>{j.plan.feature_configuration_sha256}</dd>
          <dt>Input SHA-256</dt><dd>{j.plan.input_hashes&&Object.keys(j.plan.input_hashes).length>0?<ul>{Object.entries(j.plan.input_hashes).map(([partition,hash])=><li key={partition}>{partition}: {hash}</li>)}</ul>:'Unknown / input hashes not retained'}</dd>
        </dl></details>
        <dl><dt>Created (UTC)</dt><dd>{j.created_at_utc}</dd><dt>Started (UTC)</dt><dd>{j.started_at_utc??'Unknown / not started'}</dd><dt>Completion (UTC)</dt><dd>{j.completed_at_utc??'Unknown / not confirmed'}</dd>
          <dt>Measured running interval</dt><dd>{j.duration_seconds===null?'Unknown':`${j.duration_seconds} seconds (monotonic elapsed)`}</dd>
          <dt>Observed stage / progress</dt><dd>{j.stage} · percentage unknown</dd><dt>Accepted input rows</dt><dd>Train {j.counts.train??'unknown'} / selection {j.counts.validation_selection??'unknown'}</dd>
          <dt>Job plan SHA-256</dt><dd>{j.plan_sha256}</dd><dt>Child cleanup confirmed</dt><dd>{String(j.cleanup_confirmed)}</dd></dl>
        {j.termination_requested_at_utc&&<p>Termination requested (UTC): {j.termination_requested_at_utc}. Confirmed child cleanup is separate from parent-handler completion.</p>}
        {j.outputs&&<>
          <p>Poisson training completed · Outputs awaiting review · Not qualified / Not active.</p>
          <p>{j.plan.evidence_kind==='synthetic_test'?'Observed evidence is synthetic; no real model was fitted.':'Observed evidence was checked against the pinned worker output.'}</p>
          <dl><dt>Artifact reference / SHA-256</dt><dd>{j.outputs.artifact_id} · {j.outputs.artifact_sha256}</dd><dt>Evaluation reference / SHA-256</dt><dd>{j.outputs.evaluation_id} · {j.outputs.evaluation_sha256}</dd>
            <dt>Observed estimator fits / selection rows</dt><dd>{j.outputs.observed.estimator_fits} / {j.outputs.observed.selection_rows}. Calibration: none.</dd></dl>
          <ul>{j.outputs.model_binding.components.map(c=><li key={c.target}>{c.target}: {c.component_id} · {c.unit} · raw</li>)}</ul>
          <table><caption>Raw Poisson · validation-selection assessment</caption><thead><tr><th>Metric</th><th>Value</th></tr></thead><tbody>{Object.entries(j.outputs.metrics).map(([k,v])=><tr key={k}><th>{k}</th><td>{v}</td></tr>)}</tbody></table>
          <p>Integration notes retained at job completion; current model admission is checked separately in Model Control.</p>
          {j.outputs.integration_blockers.map(r=><p key={r}>{poissonTrainingReason(r)}</p>)}
        </>}
        {['queued','running'].includes(j.state)&&<button disabled={busy} onClick={()=>{void action(j.job_id);}}>Request Poisson training interruption</button>}
      </article>)}
      <p>WDL, O/U and Poisson share one store admission scope and at most one active worker, with a 120-second execution limit. Unknown cleanup blocks all three tasks. At most {data.history_limit} retained jobs. No automatic restart rerun.</p>
    </>}
    <button disabled={busy} onClick={()=>{void read();}}>Read Poisson training status</button>
    <p>No model search, calibration or automatic approval. Earlier models, saved forecasts and FR42 active bindings remain separate.</p>
  </section>;
}
