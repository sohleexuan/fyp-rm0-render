import { Fragment, useEffect, useState } from 'react';
import {AdminModelControl} from './AdminModelControl';
import {AdminWdlTraining} from './AdminWdlTraining';
import {AdminOuTraining} from './AdminOuTraining';
import {AdminPoissonTraining} from './AdminPoissonTraining';
import {AdminCandidateHandoff} from './AdminCandidateHandoff';
import { AuthError } from '../api/admin';
import { FAMILY_LABELS, FLAG_LABELS, METADATA_LABELS, METRIC_LABELS, RECORD_STATES, TASK_LABELS, TASK_METRICS, VARIANT_LABELS, fetchModelVersions } from '../api/admin-model-versions';
import type { ModelVersions } from '../api/admin-model-versions';

const unknown='Unknown / not recorded（未知／未记录）';
export function AdminModelVersions({onUnauthorized}:{onUnauthorized:() => void}) {
  const [data,setData]=useState<ModelVersions | null>(null);
  const [failed,setFailed]=useState(false);
  useEffect(() => {
    let active=true;
    const controller=new AbortController();
    fetchModelVersions(controller.signal).then(value => { if (active) setData(value); }).catch(error => {
      if (!active) return;
      if (error instanceof AuthError && error.status === 401) onUnauthorized(); else setFailed(true);
    });
    return () => { active=false; controller.abort(); };
  },[onUnauthorized]);
  return <><section className="admin-data-sources" aria-labelledby="model-versions-heading">
    <h3 id="model-versions-heading">Model version information</h3>
    <p>FR42 · Read-only historical metadata. Selection, metadata presence and actual prediction availability are separate states.</p>
    {failed ? <p role="alert">Model version information unavailable.</p> : data === null ? <p role="status">Loading model version metadata…</p> : <>
      <article className="data-source-card">
        <h4>Recorded selection and readiness</h4>
        <dl>
          <dt>Selection manifest status</dt><dd>{data.manifest_status === 'review_pending' ? 'Review pending (manifest record)' : unknown}</dd>
          <dt>Readiness v2 state</dt><dd>{data.readiness_state === 'security_review_pending' ? 'Security review pending (readiness record)' : unknown}</dd>
          {(Object.keys(METADATA_LABELS) as (keyof typeof METADATA_LABELS)[]).map(k => <Fragment key={k}>
            <dt>{METADATA_LABELS[k]}</dt><dd>{RECORD_STATES[data.metadata[k]]}</dd>
            <dt>{METADATA_LABELS[k]} record created (UTC)</dt><dd>{data.recorded_at_utc[k] ?? unknown}</dd>
          </Fragment>)}
          {(Object.keys(FLAG_LABELS) as (keyof typeof FLAG_LABELS)[]).map(k => <Fragment key={k}>
            <dt>{FLAG_LABELS[k]}</dt><dd>{data.readiness_flags[k] === null ? unknown : data.readiness_flags[k] ? 'Yes' : 'No'}</dd>
          </Fragment>)}
          <dt>Model trained (UTC)</dt><dd>{unknown}</dd><dt>Model published (UTC)</dt><dd>{unknown}</dd>
        </dl>
        <p>Source: fixed published selection manifest, validation metrics, readiness v2 and associated feature configuration. These are existing metadata records, not a new model check. Record creation times are separate from training or publication times; file modification times are not used.</p>
        <p>Readiness flags describe the historical record. They do not authorize final testing, activation, deployment or serving. No model binary is read or loaded and no inference is performed.</p>
      </article>
      {data.records.map(model => <article className="data-source-card" key={model.task} aria-label={`${TASK_LABELS[model.task]} model metadata`}>
        <h4>{TASK_LABELS[model.task]}</h4>
        <dl>
          <dt>Task metadata</dt><dd>{RECORD_STATES[model.metadata_state]}</dd>
          <dt>Selection recorded</dt><dd>{model.selection_state === 'selected' ? 'Selected in manifest' : unknown}</dd>
          <dt>Actual prediction availability</dt><dd>Not verified · metadata does not establish serving availability</dd>
          <dt>Model identifier</dt><dd>{model.model_id ?? unknown}</dd>
          <dt>Independent model version</dt><dd>{unknown}</dd>
          <dt>Selection record schema version</dt><dd>{model.record_version ?? unknown}</dd>
          <dt>Model type</dt><dd>{model.family ? FAMILY_LABELS[model.family] : unknown}</dd>
          <dt>Dataset version</dt><dd>{model.dataset_version ?? unknown}</dd>
          <dt>Feature set / configuration</dt><dd>{model.feature_set ?? unknown} · {model.feature_configuration_version ?? unknown}</dd>
          <dt>Recorded feature count</dt><dd>{model.feature_count ?? unknown}</dd>
          <dt>Feature columns</dt><dd>{model.feature_columns.join(', ') || unknown}</dd>
          <dt>Probability processing</dt><dd>{model.variant ? VARIANT_LABELS[model.variant] : unknown}</dd>
          <dt>Component status (recorded)</dt><dd>{model.component_status === 'ok' ? 'OK in metadata record' : model.component_status === 'unavailable' ? 'Unavailable in metadata record' : unknown}</dd>
          <dt>Validation metric record</dt><dd>{RECORD_STATES[model.validation_state]}</dd>
          <dt>Metric stage</dt><dd>Validation selection partition</dd>
          <dt>Validation selection rows</dt><dd>{model.validation_rows ?? unknown}</dd>
          {TASK_METRICS[model.task].map(k => <Fragment key={k}>
            <dt>{METRIC_LABELS[k]} · validation selection</dt><dd>{model.validation_metrics[k] ?? unknown}</dd>
          </Fragment>)}
          <dt>Development metrics</dt><dd>Not included in this view; do not substitute development results for validation selection metrics.</dd>
          <dt>Final test metrics</dt><dd>Not read · final testing was not run for this view.</dd>
        </dl>
      </article>)}
      <p>Independent model versions, effective serving times and deployment history are not established by these records. This historical information region provides no activation, switching, retraining, download or deployment controls. The separate controlled-version region retains its own server-side boundaries.</p>
    </>}
  </section><AdminModelControl onUnauthorized={onUnauthorized}/><AdminWdlTraining onUnauthorized={onUnauthorized}/><AdminOuTraining onUnauthorized={onUnauthorized}/><AdminPoissonTraining onUnauthorized={onUnauthorized}/><AdminCandidateHandoff onUnauthorized={onUnauthorized}/></>;
}
