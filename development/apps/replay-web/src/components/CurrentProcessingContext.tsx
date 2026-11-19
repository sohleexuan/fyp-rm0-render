import {useEffect,useRef,useState} from 'react';
import type {Preview} from '../api/development-preview';
import type {UpcomingFixture} from '../api/upcoming';
import {AuthError,notifySessionCleared} from '../api/admin';
import {CALIBRATION_ISSUES,fetchCalibration} from '../api/admin-calibration';
import type {CalibrationAssessment} from '../api/admin-calibration';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {currentProcessing} from './current-processing-context';
import {correspondingAssessment} from './corresponding-calibration';
import {fixtureSelectionKey} from '../api/prediction-preparation';

const titles={wdl:'W/D/L classifier',ou:'O/U 2.5 classifier',goals:'Poisson expected goals'};
export function CurrentProcessingContext({fixture,data}:{fixture:UpcomingFixture;data:Preview}){
  const [assessment,setAssessment]=useState<CalibrationAssessment|null>(null),[loading,setLoading]=useState(false),[error,setError]=useState('');
  const pending=useRef<AbortController|null>(null);
  const selection=fixtureSelectionKey(fixture);
  useEffect(()=>{setAssessment(null);setLoading(false);setError('');return()=>pending.current?.abort();},[data.execution_id,data.input_revision,selection]);
  useProtectedPreviewSession(loading||assessment!==null,()=>{pending.current?.abort();setAssessment(null);setLoading(false);setError('Administrator session ended or could not be confirmed. Sign in again to read assessment evidence.');});
  const tasks={wdl:currentProcessing(data,fixture,'wdl'),ou:currentProcessing(data,fixture,'ou'),goals:currentProcessing(data,fixture,'goals')};
  if(data.state!=='complete'&&data.state!=='partial')return null;
  async function load(){
    pending.current?.abort();const controller=new AbortController();pending.current=controller;setAssessment(null);setError('');setLoading(true);
    try{const response=await fetchCalibration(controller.signal);if(!controller.signal.aborted)setAssessment(response);}
    catch(failure){if(!controller.signal.aborted){if(failure instanceof AuthError&&(failure.status===401||failure.status===403))notifySessionCleared();else setError('Retrospective assessment could not be read or verified. Current probabilities and rates are unchanged.');}}
    finally{if(!controller.signal.aborted)setLoading(false);}
  }
  return <section className="panel" aria-label="Current probability processing context">
    <div className="panel-heading"><h4>Current probability processing and calibration context</h4><span className="badge badge-subtle">Development preview / Not publishable</span></div>
    <p>Execution processing and retrospective calibration quality are separate. This section does not transform probabilities, fit a mapping or recompute inputs.</p>
    {(['wdl','ou','goals'] as const).map(task=>{
      const context=tasks[task],match=task==='goals'?null:correspondingAssessment(context,task,assessment,'current');
      return <section key={task} aria-label={`${titles[task]} current processing`}>
        <h5>{titles[task]}</h5><p>Execution evidence: <strong>{context.state}</strong>. {context.message}</p>
        <p className="small">Model: <code>{context.model_id}</code>{context.artifact_sha256&&<> · Authenticated artifact SHA-256: {context.artifact_sha256}</>}</p>
        {match&&<p role="status">{match.message}</p>}
        {match?.state==='matched'&&<>
          <p>{task==='wdl'?'The matched retrospective selection assessment supports retaining this raw W/D/L configuration.':'The matched retrospective selection assessment selected this sigmoid O/U configuration.'} This does not establish good calibration, accuracy or guaranteed outcomes.</p>
          <p className="small">Selected {match.variant.model_id} · {match.variant.variant}. Retained assessment Log Loss: raw {String(match.task.variants.find(v=>v.variant==='raw')!.metrics.log_loss)}; sigmoid {String(match.task.variants.find(v=>v.variant==='sigmoid')!.metrics.log_loss)}. N={assessment!.assessment!.rows}, recorded match dates {assessment!.assessment!.recorded_first_date}–{assessment!.assessment!.recorded_last_date}.</p>
        </>}
        {task==='goals'&&<p className="small">Classifier calibration assessment: Not applicable to Poisson rates or distributions. No classifier reliability curve is attributed to this task.</p>}
      </section>;
    })}
    <button type="button" disabled={loading||!(['wdl','ou'] as const).some(t=>tasks[t].state==='recorded')} onClick={()=>void load()}>{loading?'Checking current execution assessment…':assessment?'Recheck current execution assessment':'Check current execution assessment'}</button>
    {loading&&<p role="status">Reading existing retrospective assessment metadata…</p>}{error&&<p role="alert">{error}</p>}
    {assessment&&assessment.state!=='available'&&<p role="status">{CALIBRATION_ISSUES[assessment.issue_code!]}</p>}
    {assessment?.state==='available'&&<>
      <p>Retrospective source context: training reference {assessment.training!.rows.toLocaleString('en-GB')} rows; sigmoid fitting {assessment.calibration!.rows} rows; later selection assessment {assessment.assessment!.rows} rows. The 2023/24 cutoff is {assessment.calibration!.cutoff}: fitting before it, assessment on or after it.</p>
      <p className="small">The retrospective cohort ({assessment.dataset_version}) and this execution’s match-input dataset are different concepts; their identifiers need not be equal. This is retrospective model-selection evidence, not independent final-test or saved prospective performance. {assessment.date_meaning}</p>
      <p className="small">Sparse bins remain sparse: ten retained equal-width bins, null empty-bin coordinates, no smoothing or invented curves. {assessment.binning.rule} Sigmoid alone does not demonstrate calibration quality. Manifest status {assessment.manifest_status} is not activation or publication approval.</p>
      <p className="small">Source-alignment observations are dated {assessment.source_alignment.audit_date}; source bytes are not checked at request time. Per-configuration rosters and row-level probabilities are not retained here; no independent cohort reconstruction is claimed. Metadata read at {assessment.read_at_utc} is not fitting, publication or activation time; those remain unknown.</p>
    </>}
    <p><a href="/?view=admin#retrospective-calibration">Open FR36 reliability diagrams in Admin</a></p>
    {data.execution_scope==='local_strict_forecast'
      ? <p className="small">This local execution used the checked strict snapshot. The saved record contains the selected model versions.</p>
      : <p className="small">The link alone establishes no correspondence. No curves are built from this match. Named execution inputs and fitted-transform evidence are not supplied by this processing metadata; no preparation candidate is substituted. Original strict snapshot unpassed; predictions_available=false.</p>}
  </section>;
}
