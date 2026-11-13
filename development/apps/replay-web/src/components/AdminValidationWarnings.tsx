import { Fragment, useEffect, useState } from 'react';
import {AdminCurrentWarnings} from './AdminCurrentWarnings';
import { AuthError } from '../api/admin';
import { fetchValidationWarnings, ISSUE_LABELS, REASON_LABELS, RECORD_STATES, SEASON_LABELS, TOTAL_LABELS } from '../api/admin-validation-warnings';
import type { ValidationWarnings } from '../api/admin-validation-warnings';

const unknown = 'Unknown / not recorded（未知／未记录）';
const quantity = (value:number | null) => value === null ? unknown : value === 0 ? '0 · recorded zero（记录为零）' : String(value);

export function AdminValidationWarnings({onUnauthorized}:{onUnauthorized:() => void}) {
  const [data, setData] = useState<ValidationWarnings | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    fetchValidationWarnings(controller.signal).then(value => { if (active) setData(value); }).catch(error => {
      if (!active) return;
      if (error instanceof AuthError && error.status === 401) onUnauthorized();
      else setFailed(true);
    });
    return () => { active = false; controller.abort(); };
  }, [onUnauthorized]);

  return <><section className="admin-data-sources admin-validation-warnings" aria-labelledby="validation-warnings-heading">
    <h3 id="validation-warnings-heading">Historical validation warnings</h3>
    <p>FR41 · Read-only existing historical pipeline records. No validation was rerun for this view.</p>
    {failed ? <p role="alert">Validation warnings unavailable.</p> : data === null ? <p role="status">Loading historical validation records…</p> : <>
      <article className="data-source-card">
        <h4>Selected historical dataset: {data.dataset}</h4>
        <dl>
          <dt>Historical snapshot</dt><dd>{data.snapshot}</dd>
          <dt>Quality summary record</dt><dd>{RECORD_STATES[data.report_state]}</dd>
          <dt>Report created (UTC)</dt><dd>{data.report_created_at_utc ?? unknown}</dd>
          <dt>Seasons with summary records</dt><dd>{data.seasons.map(item => item.season).join(', ') || unknown}</dd>
          {(Object.keys(TOTAL_LABELS) as (keyof typeof TOTAL_LABELS)[]).map(key => <Fragment key={key}>
            <dt>{TOTAL_LABELS[key]}</dt><dd>{quantity(data.totals[key])}</dd>
          </Fragment>)}
          <dt>Unmapped team rows in complete quarantine log</dt><dd>{quantity(data.unmapped_rows)}</dd>
          <dt>Original raw missing values</dt><dd>{unknown}</dd>
          <dt>Missing values after imputation</dt><dd>{unknown}</dd>
        </dl>
        <p>Source: the selected business pipeline quality summary and its quarantine, duplicate and cleaning warning logs. Report time is the recorded summary creation time; individual log times are not recorded.</p>
        <p>Source-stat missing counts describe accepted rows after cleaning, including invalid statistics converted to missing values. They are not original raw missing counts. Feature missing counts describe generated features before any model imputation; short prior histories can leave features missing. Post-imputation results are not recorded here.</p>
        <p>Counts use different units and may overlap; do not add them. A recorded zero applies only to that measure. Partial or unknown records do not establish that all data is problem-free. This view does not verify raw CSV integrity, report hashes or current provider availability.</p>
      </article>
      {data.seasons.map(item => <details className="data-source-card" key={item.season}>
        <summary>{item.season} · recorded season measures</summary>
        <dl>{(Object.keys(SEASON_LABELS) as (keyof typeof SEASON_LABELS)[]).map(key => <Fragment key={key}>
          <dt>{SEASON_LABELS[key]}</dt><dd>{quantity(item.counts[key])}</dd>
        </Fragment>)}</dl>
      </details>)}
      {data.issues.map(issue => <article className="data-source-card" key={issue.kind}>
        <h4>{ISSUE_LABELS[issue.kind]}</h4>
        <p>{RECORD_STATES[issue.state]} · Log rows: {quantity(issue.recorded_rows)}</p>
        {issue.reason_counts.length === 0 ? <p>{issue.state === 'valid' && issue.recorded_rows === 0
          ? 'This log records zero entries.' : 'Reasons unknown / not recorded.'}</p>
          : <ul aria-label={`${ISSUE_LABELS[issue.kind]} reasons`}>{issue.reason_counts.map(reason => <li key={reason.reason}>{REASON_LABELS[reason.reason]}: {reason.count}</li>)}</ul>}
        {issue.details.length > 0 && <ul aria-label={`${ISSUE_LABELS[issue.kind]} selected details`}>{issue.details.map((detail, index) => <li key={index}>
          {detail.season} · source row {detail.source_row ?? unknown} · {REASON_LABELS[detail.reason]}{detail.side ? ` · ${detail.side} team` : ''}
        </li>)}</ul>}
        {issue.details_truncated && <p>Details limited / truncated: showing {issue.details.length} of {issue.recorded_rows} recorded log rows (maximum 20). Omitted or invalid details are not shown.</p>}
      </article>)}
    </>}
  </section><AdminCurrentWarnings onUnauthorized={onUnauthorized}/></>;
}
