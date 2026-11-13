import type {ResultStatus} from '../api/development-history';
import {EVALUATION_REASONS} from '../api/development-history';
import {utcLabel} from '../api/upcoming';

export function VerifiedResult({status}:{status:ResultStatus}){
  const result=status.result;
  return <div aria-label="Verified result status">
    <p><strong>{status.label}</strong></p>
    {status.state==='awaiting_verified_result'&&<p className="small">No verified result association is available. This match is excluded from completed-match evaluation. Elapsed kickoff and saved fixture status do not establish a result.</p>}
    {status.state==='result_conflict'&&<p role="alert">Conflicting result information was retained for review. The original result was not overwritten. This match is excluded from completed-match evaluation.</p>}
    {result&&<>
      <p>{status.state==='result_conflict'?'Previously retained final score':'Verified final score'}: {result.home_goals}–{result.away_goals} (home–away)</p>
      <p>Actual W/D/L: {result.wdl==='H'?'Home win':result.wdl==='A'?'Away win':'Draw'} · Actual O/U 2.5: {result.ou_2_5}</p>
      <p className="small">Result source: {result.source.name} · Acquired {utcLabel(result.source.fetched_at_utc)} · Linked {utcLabel(result.linked_at_utc)}</p>
      <p className="small">Provider last updated: {result.source.provider_updated_at_utc?utcLabel(result.source.provider_updated_at_utc):'Unknown'}. Actual completion and original publication times: Unknown.</p>
      <p className="small">Source-recorded kickoff: {result.source.kickoff_at_utc?utcLabel(result.source.kickoff_at_utc):'Unknown'}. This is the provider utcDate in the adopted snapshot, not independent proof of actual kickoff.</p>
      <p><strong>Completed-match evaluation: {status.eligible_for_completed_evaluation?'Eligible':status.evaluation_eligibility?.state==='ineligible'?'Not eligible':'Unknown — not eligible'}.</strong>{' '}
        {status.evaluation_eligibility?.reason_codes.map(code=>EVALUATION_REASONS[code]).join(' ')??'The source kickoff and pre-match time checks have not been established.'}</p>
      <p className="small">Pre-match timing: {status.evaluation_eligibility?.timing_state??'unknown'}. Required: input cutoff ≤ generation completed ≤ saved time &lt; source-recorded kickoff. Result association alone does not establish evaluation eligibility.</p>
      <p className="small">Verification covers the retained source identity and final-score fields. It does not independently establish every source fact. These results are separate from the original prediction.</p>
      {result.evidence_kind==='synthetic_test'&&<p><strong>Synthetic test result. Excluded from real completed-match evaluation.</strong></p>}
    </>}
  </div>;
}
