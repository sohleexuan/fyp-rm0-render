import { useEffect, useRef, useState } from 'react';
import { CAPTURE_LABELS, CHECK_LABELS, FRESHNESS_LABELS, getPreparation, LOCAL_CHECK_LABELS, MODEL_TASK_LABELS, PREPARATION_REASONS, SOURCE_LABELS } from '../api/prediction-preparation';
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
  const [prepareError, setPrepareError] = useState('');
  const pending = useRef<{controller:AbortController;protected:boolean;sessionInvalidated:boolean} | null>(null);
  // Loading alone does not establish protected content: this route also serves
  // public summaries. Rechecks of known protected input retain session checks.
  useProtectedPreviewSession(data?.prepared_input!=null||data?.can_prepare_strict_inputs===true||Boolean(loading&&pending.current?.protected),()=>{
    const request=pending.current;if(!request)return;
    request.sessionInvalidated=true;
    if(request.protected){request.controller.abort();setData(null);setLoading(false);setFailed(true);}
  });
  useEffect(() => () => { pending.current?.controller.abort(); }, []);
  async function inspect(prepare = false) {
    if (!prepare) onInspect?.();
    pending.current?.controller.abort();
    const controller = new AbortController();
    const request={controller,protected:prepare||data?.prepared_input!=null||data?.can_prepare_strict_inputs===true,sessionInvalidated:false};pending.current=request;
    setData(null); setFailed(false); setPrepareError(''); setLoading(true);
    try {
      const result = await getPreparation(fixture, controller.signal, prepare);
      if (!controller.signal.aborted) {
        // A logout/expiry during an initially public/unknown request must not
        // permit a late administrator vector, even if transport ignores abort.
        request.protected=result.prepared_input!=null||result.can_prepare_strict_inputs===true;
        if(request.sessionInvalidated&&request.protected)throw new Error('PREPARATION_SESSION_INVALIDATED');
        if (prepare) onInspect?.();
        setData(result);
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        setFailed(true);
        if (prepare && error instanceof Error && error.message.startsWith('Strict input preparation stopped'))
          setPrepareError(error.message);
      }
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }
  return <section className="panel" aria-labelledby="prediction-preparation-heading">
    <h3 id="prediction-preparation-heading">Prediction preparation</h3>
    <p className="small">Check the selected match against server evidence. Snapshot checks and prediction availability are separate.</p>
    <button className="text-button" type="button" disabled={loading} onClick={() => { void inspect(); }}>Check prediction preparation</button>
    {data?.can_prepare_strict_inputs && <button type="button" disabled={loading} onClick={() => { void inspect(true); }}>Prepare strict forecast inputs</button>}
    {loading ? <p role="status">Checking preparation with the server…</p>
      : failed ? <p role="alert">{prepareError || 'Preparation could not be reached or verified. No result is available. Retry the check, or refresh fixtures if the match has changed.'}</p>
      : data ? <>
        <p role="status"><strong>{{passed: 'Preparation passed', blocked: 'Preparation blocked', incomplete: 'Preparation incomplete'}[data.status]}</strong></p>
        <p className="small">Checked by server: <time dateTime={data.checked_at_utc}>{utcLabel(data.checked_at_utc)}</time>. Results apply at this check time.</p>
        <p>{data.snapshot_checks_passed ? 'Snapshot contract and association checks passed.' : 'Snapshot contract and association checks have not all passed.'}</p>
        {data.strict_snapshot && <dl className="fixture-details" aria-label="Strict snapshot inputs">
          <div><dt>Information cutoff</dt><dd>{utcLabel(data.strict_snapshot.information_cutoff_utc)}</dd></div>
          {data.strict_snapshot.history_match_count != null && <div><dt>Historical matches selected</dt><dd>{data.strict_snapshot.history_match_count}</dd></div>}
          {data.strict_snapshot.home_form_ppg_5 != null && <div><dt>Home points per game (last five)</dt><dd>{data.strict_snapshot.home_form_ppg_5.toFixed(1)}</dd></div>}
          {data.strict_snapshot.away_form_ppg_5 != null && <div><dt>Away points per game (last five)</dt><dd>{data.strict_snapshot.away_form_ppg_5.toFixed(1)}</dd></div>}
        </dl>}
        <p className="small">{data.evidence_mode === 'synthetic_test' ? 'Synthetic test fixture.' : data.evidence_mode === 'prospective_unverified' ? 'Prospective input declarations.' : 'No snapshot evidence supplied.'}</p>
        {data.score_archive && <p className="small">
          Verified {data.score_archive.matches_verified} archived scores against {data.score_archive.capture_count} original captures.
          {' '}{data.score_archive.missing_actual_full_time_utc} matches are missing actual full-time UTC.
        </p>}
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
        {data.freshness_items && Object.keys(data.freshness_items).length > 0 && <section aria-label="Input freshness">
          <h4>Input freshness</h4>
          <dl className="fixture-details">{Object.entries(FRESHNESS_LABELS).map(([key, label]) => {
            const item = data.freshness_items?.[key as keyof typeof FRESHNESS_LABELS];
            return item && <div key={key}><dt>{label}</dt><dd><strong>{LABELS[item.status]}</strong>
              <p>Revision: {LABELS[item.revision_status]} — {PREPARATION_REASONS[item.revision_reason_code][1]}</p>
              <p>Policy: {LABELS[item.policy_status]} — {PREPARATION_REASONS[item.policy_reason_code][1]}</p>
            </dd></div>;
          })}</dl>
        </section>}
        {data.source_authentication_items && Object.keys(data.source_authentication_items).length > 0 && <section aria-label="Source authentication evidence">
          <h4>Source authentication evidence</h4>
          <dl className="fixture-details">{Object.entries(SOURCE_LABELS).map(([source, label]) => {
            const item = data.source_authentication_items?.[source as keyof typeof SOURCE_LABELS];
            return item && <div key={source}><dt>{label}</dt><dd><strong>{LABELS[item.status]}</strong>
              <ul>{item.evidence.map(receipt => <li key={receipt.role}>
                {CAPTURE_LABELS[receipt.role]} · <code>{receipt.capture_id}</code>
                <p>{LABELS[receipt.status]} — {PREPARATION_REASONS[receipt.reason_code][1]}</p>
              </li>)}</ul>
            </dd></div>;
          })}</dl>
        </section>}
        {data.model_tasks && Object.keys(data.model_tasks).length > 0 && <section aria-label="Model tasks">
          <h4>Model tasks</h4>
          <dl className="fixture-details">{Object.entries(MODEL_TASK_LABELS).map(([task, label]) => {
            const c = data.model_tasks?.[task as keyof typeof MODEL_TASK_LABELS];
            return c && <div key={task}><dt>{label}</dt><dd><strong>{LABELS[c.status]}</strong> — {PREPARATION_REASONS[c.reason_code][1]}</dd></div>;
          })}</dl>
        </section>}
        <CurrentPreparationLimitations key={`limitations-${JSON.stringify([data.prepared_input?.feature_snapshot_id,data.prepared_input?.feature_snapshot_sha256,data.prepared_input?.configuration_version])}`} fixture={fixture} preparation={data}/>
        <CurrentTeamComparison key={JSON.stringify([data.prepared_input?.feature_snapshot_id,data.prepared_input?.feature_snapshot_sha256,data.prepared_input?.dataset_version,data.prepared_input?.configuration_version,data.prepared_input?.fixture_revision])} fixture={fixture} preparation={data}/>
      </> : <p role="status">Preparation has not been checked for this selection.</p>}
    <p className="small"><strong>Formal inference disabled.</strong> Local administrator execution has its own controls.</p>
  </section>;
}
