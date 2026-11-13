import { useEffect, useRef, useState } from 'react';
import { CHECK_LABELS, getPreparation, LOCAL_CHECK_LABELS, PREPARATION_REASONS } from '../api/prediction-preparation';
import type { PreparationResponse } from '../api/prediction-preparation';
import { CONDITION_REASONS, utcLabel } from '../api/upcoming';
import type { UpcomingFixture } from '../api/upcoming';
import { CurrentSeasonCoverage } from './CurrentSeasonCoverage';
import { PROVIDER_CHECK_LABELS } from '../api/provider-observed';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {CurrentTeamComparison} from './CurrentTeamComparison';
import {CurrentPreparationLimitations} from './CurrentPreparationLimitations';

const LABELS = {passed: 'Passed', blocked: 'Blocked', missing: 'Missing', unknown: 'Unknown'};

// The parent keys this component by selected fixture/revision. Unmounting clears
// all results; the abort guard also ignores transports that complete after abort.
export function PredictionPreparation({fixture,onInspect}: {fixture: UpcomingFixture;onInspect?:()=>void}) {
  const [data, setData] = useState<PreparationResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const pending = useRef<{controller:AbortController;protected:boolean;sessionInvalidated:boolean} | null>(null);
  // Loading alone does not establish protected content: this route also serves
  // public summaries. Rechecks of known protected input retain session checks.
  useProtectedPreviewSession(data?.prepared_input!=null||Boolean(loading&&pending.current?.protected),()=>{
    const request=pending.current;if(!request)return;
    request.sessionInvalidated=true;
    if(request.protected){request.controller.abort();setData(null);setLoading(false);setFailed(true);}
  });
  useEffect(() => () => { pending.current?.controller.abort(); }, []);
  async function inspect() {
    onInspect?.();
    pending.current?.controller.abort();
    const controller = new AbortController();
    const request={controller,protected:data?.prepared_input!=null,sessionInvalidated:false};pending.current=request;
    setData(null); setFailed(false); setLoading(true);
    try {
      const result = await getPreparation(fixture, controller.signal);
      if (!controller.signal.aborted) {
        // A logout/expiry during an initially public/unknown request must not
        // permit a late administrator vector, even if transport ignores abort.
        if(request.sessionInvalidated&&result.prepared_input!=null)throw new Error('PREPARATION_SESSION_INVALIDATED');
        request.protected=result.prepared_input!=null;
        setData(result);
      }
    } catch {
      if (!controller.signal.aborted) setFailed(true);
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }
  return <section className="panel" aria-labelledby="prediction-preparation-heading">
    <h3 id="prediction-preparation-heading">Prediction preparation</h3>
    <p className="small">Check the selected match against server evidence. Snapshot checks and prediction availability are separate.</p>
    <button className="text-button" type="button" disabled={loading} onClick={() => { void inspect(); }}>Check prediction preparation</button>
    {loading ? <p role="status">Checking preparation with the server…</p>
      : failed ? <p role="alert">Preparation could not be reached or verified. No result is available. Retry the check, or refresh fixtures if the match has changed.</p>
      : data ? <>
        <p role="status"><strong>{data.status === 'blocked' ? 'Preparation blocked' : 'Preparation incomplete'}</strong></p>
        <p className="small">Checked by server: <time dateTime={data.checked_at_utc}>{utcLabel(data.checked_at_utc)}</time>. Results apply at this check time.</p>
        <p>{data.snapshot_checks_passed ? 'Snapshot contract and association checks passed. Freshness, source authenticity and model evidence remain unverified.' : 'Snapshot contract and association checks have not all passed.'}</p>
        <p className="small">Evidence: {data.evidence_mode === 'synthetic_test' ? 'Synthetic test fixture — no real forecast evidence.' : data.evidence_mode === 'prospective_unverified' ? 'Prospective declarations — source authenticity unverified.' : 'No snapshot evidence supplied.'}</p>
        {data.local_data && <section aria-label="Local data coverage">
          <h4>Local data coverage</h4>
          {data.local_data.current_season && <CurrentSeasonCoverage data={data.local_data.current_season}/>}
          {data.local_data.provider_observed && <section aria-label="Provider-observed input policy">
            <h4>Provider-observed input policy</h4>
            <p>{data.local_data.provider_observed.status === 'passed' ? 'Application input checks passed' : 'Application input checks blocked'} · provider-observed-prior-date-v1</p>
            <p>{data.local_data.provider_observed.admitted_results} admitted / {data.local_data.provider_observed.required_results} required prior FINISHED results. Maximum cache age: 300 seconds. No automatic refresh is performed by this check.</p>
            <ul>{Object.entries(PROVIDER_CHECK_LABELS).map(([key, label]) => <li key={key}>{label}: {data.local_data!.provider_observed!.checks[key as keyof typeof PROVIDER_CHECK_LABELS] ? 'Passed' : 'Blocked'}</li>)}</ul>
            <p className="small">Closure applies to the captured provider list. Independent coverage, actual completion and original publication remain unknown. This is separate from the strict snapshot contract.</p>
          </section>}
          <dl className="fixture-details">
            <div><dt>Files read for this check</dt><dd>Matches: {data.local_data.matches_read_at_utc ? utcLabel(data.local_data.matches_read_at_utc) : 'Not read'}. Configuration: {data.local_data.configuration_read_at_utc ? utcLabel(data.local_data.configuration_read_at_utc) : 'Not read'}.</dd></div>
            <div><dt>Recorded dataset coverage</dt><dd>{data.local_data.row_count === null ? 'Unknown' : `${data.local_data.row_count} ${data.local_data.row_count === 1 ? 'match' : 'matches'}`}; {data.local_data.first_match_date && data.local_data.latest_match_date ? `${data.local_data.first_match_date} to ${data.local_data.latest_match_date}` : 'Date range unknown'}. {data.local_data.seasons.length ? `Seasons ${data.local_data.seasons[0]} to ${data.local_data.seasons.at(-1)}.` : 'No recorded seasons.'}</dd></div>
            <div><dt>Eligible history for {data.local_data.target_season}</dt><dd>{data.local_data.eligible_match_count ?? 'Unknown'} matches. Latest eligible match: {data.local_data.latest_eligible_match_date ?? 'None established'}. Home: {data.local_data.home_history_count ?? 'Unknown'} (latest {data.local_data.home_latest_match_date ?? 'none'}); away: {data.local_data.away_history_count ?? 'Unknown'} (latest {data.local_data.away_latest_match_date ?? 'none'}).</dd></div>
            <div><dt>Excluded inputs</dt><dd>Target identity: {data.local_data.excluded_target_count ?? 'Unknown'}; target date or cutoff date and later: {data.local_data.excluded_date_count ?? 'Unknown'}. Other seasons are not used.</dd></div>
            <div><dt>Longest known history gap</dt><dd>{data.local_data.history_gap_days === null ? 'Unknown' : `${data.local_data.history_gap_days} days before kickoff date`}; server data-age limit: {data.local_data.max_history_gap_days ?? 'unknown'} days. This does not establish source freshness.</dd></div>
            <div><dt>Computed snapshot candidate</dt><dd>{data.local_data.candidate_built ? `${data.local_data.feature_count} features computed; ${data.local_data.core_missing_count} core and ${data.local_data.experimental_missing_count} experimental values missing. Core history and completeness requirements ${data.local_data.core_ready ? 'met' : 'not met'}.` : 'No candidate could be built.'}</dd></div>
            {data.local_data.candidate_built && data.local_data.home_venue_history_count !== undefined && <div><dt>History requirements</dt><dd>Existing minimums: 5 recent, 3 venue, 1 opponent context. Home venue/context: {data.local_data.home_venue_history_count ?? 'unknown'}/{data.local_data.home_opponent_history_count ?? 'unknown'}; away venue/context: {data.local_data.away_venue_history_count ?? 'unknown'}/{data.local_data.away_opponent_history_count ?? 'unknown'}.</dd></div>}
            {data.local_data.built_at_utc && <div><dt>Build and input cutoff</dt><dd>Built {utcLabel(data.local_data.built_at_utc)}; cutoff {data.local_data.input_cutoff_utc ? utcLabel(data.local_data.input_cutoff_utc) : 'unknown'}.</dd></div>}
          </dl>
          <p className="small">These are observed file contents and this check's local read times. Original completion and publication times, complete league coverage, source authenticity and freshness remain unverified. Content hashes identify bytes; they do not establish source reliability. Missing features were not filled.</p>
          {data.local_data.issues.length > 0 && <ul>{data.local_data.issues.map(reason => <li key={reason}>{PREPARATION_REASONS[reason][1]}</li>)}</ul>}
        </section>}
        {data.match_conditions && <dl className="fixture-details">{([
          ['Current kickoff check', data.match_conditions.kickoff],
          ['Current match status check', data.match_conditions.match_status],
          ['Current team mapping check', data.match_conditions.team_mapping],
        ] as const).map(([label, c]) => <div key={label}><dt>{label}</dt><dd><strong>{LABELS[c.status]}</strong> — {CONDITION_REASONS[c.reason_code]}</dd></div>)}</dl>}
        <dl className="fixture-details">{Object.entries({...CHECK_LABELS, ...(data.local_data ? LOCAL_CHECK_LABELS : {})}).map(([key, label]) => {
          const c = data.checks[key as keyof typeof data.checks]!;
          return <div key={key}><dt>{label}</dt><dd><strong>{LABELS[c.status]}</strong> — {PREPARATION_REASONS[c.reason_code][1]}</dd></div>;
        })}</dl>
        <CurrentPreparationLimitations key={`limitations-${JSON.stringify([data.prepared_input?.feature_snapshot_id,data.prepared_input?.feature_snapshot_sha256,data.prepared_input?.configuration_version])}`} fixture={fixture} preparation={data}/>
        <CurrentTeamComparison key={JSON.stringify([data.prepared_input?.feature_snapshot_id,data.prepared_input?.feature_snapshot_sha256,data.prepared_input?.dataset_version,data.prepared_input?.configuration_version,data.prepared_input?.fixture_revision])} fixture={fixture} preparation={data}/>
      </> : <p role="status">Preparation has not been checked for this selection.</p>}
    <p className="small"><strong>Predictions unavailable.</strong> Ordinary prediction generation and formal saving remain disabled. A passed check does not enable a forecast. Ordinary prediction dispatch remains disabled. Development previews use a separate local boundary.</p>
  </section>;
}
