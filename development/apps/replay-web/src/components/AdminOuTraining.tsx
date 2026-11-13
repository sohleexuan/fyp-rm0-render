import {useCallback,useEffect,useRef,useState} from 'react';
import {AuthError,notifySessionCleared} from '../api/admin';
import {TrainingRequestError} from '../api/admin-wdl-training';
import {fetchOuTraining,startOuTraining,interruptOuTraining,ouTrainingReason} from '../api/admin-ou-training';
import type {OuTrainingStatus} from '../api/admin-ou-training';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {sourceLabel} from '../api/training-execution-sources';
export function AdminOuTraining({onUnauthorized}:{onUnauthorized:()=>void}){
  const [data,setData]=useState<OuTrainingStatus|null>(null),[busy,setBusy]=useState(false),[note,setNote]=useState('');
  const pending=useRef<AbortController|null>(null);
  useProtectedPreviewSession(data!==null||busy,()=>{pending.current?.abort();setData(null);setBusy(false);setNote('Administrator session ended. O/U training details cleared.');});
  const read=useCallback(async()=>{
    pending.current?.abort();const c=new AbortController();pending.current=c;setBusy(true);setData(null);setNote('');
    try{const d=await fetchOuTraining(c.signal);if(!c.signal.aborted)setData(d);}
    catch(e){if(c.signal.aborted)return;if(e instanceof AuthError){notifySessionCleared();onUnauthorized();}else setNote('O/U training status unavailable or unverified.');}
    finally{if(!c.signal.aborted){pending.current=null;setBusy(false);}}
  },[onUnauthorized]);
  useEffect(()=>{void read();return()=>pending.current?.abort();},[read]);
  async function action(jobId?:string){
    if(!data||pending.current&&!pending.current.signal.aborted)return;
    const c=new AbortController();pending.current=c;setBusy(true);setNote('');let receipt='';
    try{
      const j=jobId?await interruptOuTraining(jobId,c.signal):await startOuTraining(data,crypto.randomUUID(),c.signal);if(c.signal.aborted)return;
      receipt=jobId?`Termination requested. Child cleanup ${j.cleanup_confirmed?'confirmed; the parent handler may still be settling':'unconfirmed; further execution remains blocked'}.`:`O/U job accepted: ${j.job_id}. Acceptance is not fitted calibration, completion or qualification.`;
      setNote(receipt);setData(null);const next=await fetchOuTraining(c.signal);if(!c.signal.aborted)setData(next);
    }catch(e){if(c.signal.aborted)return;setData(null);if(e instanceof AuthError){notifySessionCleared();onUnauthorized();}else setNote(receipt?`${receipt} Latest status could not be read.`:e instanceof TrainingRequestError?e.message:'The O/U training operation was not confirmed.');}
    finally{if(!c.signal.aborted){pending.current=null;setBusy(false);}}
  }
  return <section className="admin-data-sources" aria-label="Controlled O/U training"><h3>Controlled O/U training and sigmoid calibration</h3>
    <p>FR43 · O/U only · Default disabled. Training completion does not qualify, register or activate a model. Development preview / Not publishable.</p>
    {busy&&<p role="status">Reading or requesting a bounded O/U operation…</p>}{note&&<p role="status">{note}</p>}
    {data&&<>
      <p>Training enabled: {String(data.enabled)}. Execution authorized: {String(data.execution_authorized)}.</p>
      <p>Execution source binding: {sourceLabel(data.plan.execution_sources)} Historical selection and amendment identities remain separate; exact-v1 frozen evidence bytes remain unavailable.</p>
      <dl><dt>Server plan</dt><dd>{data.plan.plan_id}</dd><dt>Dataset snapshot</dt><dd>{data.plan.dataset_snapshot_id}</dd>
        <dt>Base / probability processing</dt><dd>lr_ou_C_raw → lr_ou_C_sigmoid · frozen-base sigmoid</dd>
        <dt>Plan SHA-256</dt><dd>{data.plan_sha256}</dd><dt>Configuration SHA-256</dt><dd>{data.plan.configuration_sha256}</dd>
        <dt>Calibration configuration SHA-256</dt><dd>{data.plan.calibration_sha256}</dd>
        <dt>Planned partitions</dt><dd>Training: 2015/16–2022/23, 3040 rows. Calibration: 2023/24 before 2024-01-01, 196 rows. Validation-selection: 2023/24 from 2024-01-01, 184 rows. No final-test payload.</dd></dl>
      <p>Under means 0–2 total goals; Over means 3 or more total goals. Encoded classes: 0 Under / 1 Over.</p>
      <p>Planned stages: {data.plan.planned_stages.join(' → ')}. Counts below describe accepted input rows; in-progress fit and calibration progress remains unknown.</p>
      <p>{data.plan.evidence_kind==='synthetic_test'?'Synthetic test inputs, fake trainer and fake calibrator only.':'Authorized separate input and calibration/source evidence is required before execution.'}</p>
      <details><summary>Ordered O/U C features</summary><ol>{data.plan.feature_names.map(n=><li key={n}>{n}</li>)}</ol></details>
      <ul aria-label="O/U training blockers">{data.blocking_reasons.map(r=><li key={r}>{ouTrainingReason(r)}</li>)}</ul>
      <button disabled={busy||data.blocking_reasons.length>0} onClick={()=>{void action();}}>Start controlled O/U training</button>
      <h4>Retained O/U jobs</h4>{!data.jobs.length?<p>No retained O/U training jobs.</p>:data.jobs.map(j=><article className="data-source-card" key={j.job_id} aria-label={`O/U training job ${j.job_id}`}>
        <h5>{j.job_id} · {j.state}</h5><p>{ouTrainingReason(j.reason_code)}</p><p>{j.plan.evidence_kind==='synthetic_test'?'Synthetic test evidence / fake trainer and calibrator':'Authorized input job; awaiting separate review'} · administrator {j.administrator}</p>
        <p>Retained execution source binding: {sourceLabel(j.plan.execution_sources)}</p>
        <details><summary>Retained input and feature references</summary><dl>
          <dt>Dataset snapshot</dt><dd>{j.plan.dataset_snapshot_id}</dd>
          <dt>Configuration ID / SHA-256</dt><dd>{j.plan.configuration_id} · {j.plan.configuration_sha256}</dd>
          <dt>Feature configuration SHA-256</dt><dd>{j.plan.feature_configuration_sha256}</dd>
          <dt>Input SHA-256</dt><dd>{j.plan.input_hashes&&Object.keys(j.plan.input_hashes).length>0?<ul>{Object.entries(j.plan.input_hashes).map(([partition,hash])=><li key={partition}>{partition}: {hash}</li>)}</ul>:'Unknown / input hashes not retained'}</dd>
        </dl></details>
        <dl><dt>Created (UTC)</dt><dd>{j.created_at_utc}</dd><dt>Started (UTC)</dt><dd>{j.started_at_utc??'Unknown / not started'}</dd><dt>Completion (UTC)</dt><dd>{j.completed_at_utc??'Unknown / not confirmed'}</dd>
          <dt>Measured running interval</dt><dd>{j.duration_seconds===null?'Unknown':`${j.duration_seconds} seconds (monotonic elapsed)`}</dd>
          <dt>Observed stage / progress</dt><dd>{j.stage} · percentage unknown</dd><dt>Accepted input rows</dt><dd>Train {j.counts.train??'unknown'} / calibration {j.counts.validation_calibration??'unknown'} / selection {j.counts.validation_selection??'unknown'}</dd>
          <dt>Job plan SHA-256</dt><dd>{j.plan_sha256}</dd><dt>Child cleanup confirmed</dt><dd>{String(j.cleanup_confirmed)}</dd></dl>
        {j.termination_requested_at_utc&&<p>Termination requested (UTC): {j.termination_requested_at_utc}. Confirmed child cleanup is separate from parent-handler completion.</p>}
        {j.outputs&&<>
          <p>Training and fitted sigmoid completed · Outputs awaiting review · Not qualified / Not active.</p>
          <p>{j.plan.evidence_kind==='synthetic_test'?'Observed evidence is synthetic; no real model was fitted.':'Observed evidence was checked against the pinned worker output.'}</p>
          <dl><dt>Artifact reference / SHA-256</dt><dd>{j.outputs.artifact_id} · {j.outputs.artifact_sha256}</dd><dt>Evaluation reference / SHA-256</dt><dd>{j.outputs.evaluation_id} · {j.outputs.evaluation_sha256}</dd>
            <dt>Calibration bound to base</dt><dd>{j.outputs.calibration_binding.component_id} → {j.outputs.calibration_binding.base_component_id}</dd>
            <dt>Observed fit / assessment rows</dt><dd>Preprocessing {j.outputs.observed.preprocessing_fit_rows}; sigmoid {j.outputs.observed.calibration_fit_rows}; shared assessment cohort {j.outputs.observed.selection_rows}. Base unchanged: true.</dd></dl>
          <table><caption>Raw and sigmoid · same validation-selection cohort</caption><thead><tr><th>Variant</th><th>Accuracy</th><th>F1</th><th>Log Loss</th><th>Brier</th></tr></thead><tbody>{(['raw','sigmoid'] as const).map(v=><tr key={v}><th>{v}</th><td>{j.outputs!.assessments[v].accuracy}</td><td>{j.outputs!.assessments[v].f1}</td><td>{j.outputs!.assessments[v].log_loss}</td><td>{j.outputs!.assessments[v].brier}</td></tr>)}</tbody></table>
          <p>Raw minus sigmoid Log Loss: {j.outputs.assessments.comparison.raw_minus_sigmoid_log_loss}. This comparison changes no selected or active version.</p>
          <p>Integration notes retained at job completion; current model admission is checked separately in Model Control.</p>
          {j.outputs.integration_blockers.map(r=><p key={r}>{ouTrainingReason(r)}</p>)}
        </>}
        {['queued','running'].includes(j.state)&&<button disabled={busy} onClick={()=>{void action(j.job_id);}}>Request O/U training interruption</button>}
      </article>)}
      <p>WDL, O/U and Poisson share one store admission scope, at most one active worker and a 120-second execution limit. Unknown cleanup blocks all three tasks. At most {data.history_limit} retained jobs across the shared store. No automatic restart rerun.</p>
    </>}
    <button disabled={busy} onClick={()=>{void read();}}>Read O/U training status</button>
    <p>No model search or automatic approval in this O/U path. Earlier models, saved forecasts and FR42 active bindings remain separate.</p>
  </section>;
}
