import { CURRENT_ISSUES, EXCLUSION_LABELS } from '../api/current-season';
import type { CurrentSeasonSummary } from '../api/current-season';
import { utcLabel } from '../api/upcoming';

export function CurrentSeasonCoverage({data}: {data: CurrentSeasonSummary}) {
  return <section aria-label="Current-season results">
    <h4>Current-season results</h4>
    <p><strong>{data.state === 'stale' ? 'Stale results' : data.state === 'unavailable' ? 'Results unavailable' : 'Cached season results'}</strong> · football-data.org · EPL {data.season_label ?? 'season unknown'}</p>
    {data.issue && <p role="status">{CURRENT_ISSUES[data.issue]}</p>}
    <p>{data.accepted_results} accepted FINISHED results from {data.response_count} returned matches; {data.eligible_results} eligible for this calculation. Repeated checks reuse valid cached results.</p>
    <dl className="fixture-details">
      <div><dt>Actual acquisition</dt><dd>{data.fetched_started_at_utc && data.fetched_at_utc ? `${utcLabel(data.fetched_started_at_utc)} to ${utcLabel(data.fetched_at_utc)}` : 'No successful acquisition retained'}</dd></div>
      <div><dt>Provider lastUpdated (latest in this response)</dt><dd>{data.provider_updated_at_utc ? utcLabel(data.provider_updated_at_utc) : 'Not supplied'}</dd></div>
      <div><dt>First observations of FINISHED</dt><dd>{data.first_finished_observed_at_utc && data.latest_finished_observed_at_utc ? `${utcLabel(data.first_finished_observed_at_utc)} to ${utcLabel(data.latest_finished_observed_at_utc)}` : 'None retained'}</dd></div>
      <div><dt>Shot statistics</dt><dd>{data.missing_shot_statistics} of {data.accepted_results} accepted results lack at least one shot statistic. {data.shot_statistics_fields.valid} valid fields; {data.shot_statistics_fields.absent} not supplied; {data.shot_statistics_fields.invalid} invalid. Missing feature inputs remain missing.</dd></div>
    </dl>
    {Object.keys(data.excluded_counts).length > 0 && <details><summary>Excluded provider records</summary><ul>{Object.entries(data.excluded_counts).map(([key, count]) => <li key={key}>{EXCLUSION_LABELS[key]}: {count}</li>)}</ul></details>}
    <p className="small">Kickoff, provider updates, acquisition and FINISHED observations are separate. Actual completion time and original publication time remain unknown. This list does not independently prove complete league history or source freshness.</p>
  </section>;
}
