import { Fragment, useEffect, useState } from 'react';
import { AuthError } from '../api/admin';
import { fetchDataSources, METADATA_LABELS, METADATA_STATES, TIME_LABELS } from '../api/admin-data-sources';
import type { DataSource } from '../api/admin-data-sources';
import {AdminControlledRefresh} from './AdminControlledRefresh';
import {AdminSourceAvailability} from './AdminSourceAvailability';
import {AdminStrictCollections} from './AdminStrictCollections';

const unknown = 'Unknown / not recorded（未知／未记录）';
const historicalWarningLabels:Record<string,string> = {
  'Metadata only: CSV integrity, database import and online availability have not been checked.':
    'Historical metadata alone does not verify CSV integrity, database import or online availability. Explicit access checks are shown separately below.',
  'Online provider has not been checked. Configuration and previous tests do not establish current availability.':
    'Historical metadata contains no recorded provider access check. Configuration and previous tests do not establish current availability; see the separate explicit check results.',
  'Metadata only; online availability has not been checked.':
    'Historical metadata contains no recorded source access check; see the separate explicit check results.',
};

export function AdminDataSources({onUnauthorized}: {onUnauthorized: () => void}) {
  const [sources, setSources] = useState<DataSource[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    fetchDataSources(controller.signal).then(value => { if (active) setSources(value); }).catch(error => {
      if (!active) return;
      if (error instanceof AuthError && error.status === 401) onUnauthorized();
      else setFailed(true);
    });
    return () => { active = false; controller.abort(); };
  }, [onUnauthorized]);

  return <section className="admin-data-sources" aria-labelledby="data-sources-heading">
    <h3 id="data-sources-heading">Data source status</h3>
    <p>FR39 · Historical metadata and recorded processing information. Explicit source availability checks are shown separately below.</p>
    {failed ? <p role="alert">Data source status unavailable.</p> : sources === null ? <p role="status">Loading data source metadata…</p>
      : sources.length === 0 ? <p>No data source metadata is configured.</p>
        : sources.map(source => <article className="data-source-card" key={source.id}>
          <h4>{source.name}</h4><p>{source.purpose}</p>
          <dl>
            <dt>Availability recorded in historical metadata</dt><dd>Not checked（未检查）</dd>
            <dt>Configured seasons</dt><dd>{source.configured_seasons.join(', ') || unknown}</dd>
            <dt>Manifest-recorded seasons</dt><dd>{source.recorded_seasons.join(', ') || unknown}</dd>
            <dt>Recorded date coverage</dt><dd>{source.date_coverage.from ? `${source.date_coverage.from} to ${source.date_coverage.to} · source calendar dates` : unknown}</dd>
            {(Object.keys(METADATA_LABELS) as (keyof typeof METADATA_LABELS)[]).map(key => <Fragment key={key}>
              <dt>{METADATA_LABELS[key]}</dt><dd>{METADATA_STATES[source.metadata[key]]}</dd>
            </Fragment>)}
            {(Object.keys(TIME_LABELS) as (keyof typeof TIME_LABELS)[]).map(key => <Fragment key={key}>
              <dt>{TIME_LABELS[key]}</dt><dd>{source.times[key] ?? unknown}</dd>
            </Fragment>)}
          </dl>
          {source.warnings.length > 0 && <ul aria-label={`${source.name} metadata warnings`}>{source.warnings.map(warning => <li key={warning}>{Object.hasOwn(historicalWarningLabels,warning)?historicalWarningLabels[warning]:warning}</li>)}</ul>}
        </article>)}
    <AdminSourceAvailability onUnauthorized={onUnauthorized}/>
    <AdminStrictCollections onUnauthorized={onUnauthorized}/>
    <AdminControlledRefresh onUnauthorized={onUnauthorized}/>
  </section>;
}
