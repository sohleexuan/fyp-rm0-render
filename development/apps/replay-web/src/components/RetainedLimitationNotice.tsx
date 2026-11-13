import type {SavedRecord} from '../api/development-history';
import {retainedInputLimitations,SHOT_FIELDS} from './retained-input-limitations';
import {POISSON_FEATURE_LANGUAGE as language} from './poisson-feature-language';

const titles={wdl:'W/D/L',ou:'O/U 2.5',goals:'Poisson goals'};
function cutoff(value:unknown):value is string{
  if(typeof value!=='string'||!/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value))return false;
  const parsed=Date.parse(value);return Number.isFinite(parsed)&&new Date(parsed).toISOString().slice(0,19)===value.slice(0,19);
}
export function RetainedLimitationNotice({record}:{record:SavedRecord}){
  const context=retainedInputLimitations(record),known=context.tasks.filter(t=>t.configured),time=record.document.preview.input_cutoff_utc;
  return <section className="panel evidence-notice" aria-label="Saved prediction uncertainty and limitations">
    <div className="panel-heading"><h4>Understanding this saved prediction</h4><span className="badge badge-subtle">Development preview / Not publishable</span></div>
    <ul>
      <li>Probabilities are model estimates. A higher probability does not guarantee the outcome. Expected goals are estimated scoring rates, not a promised score.</li>
      <li>Sigmoid processing alone does not establish calibration quality or accuracy. Historical evaluation does not guarantee performance on a particular future match.</li>
      <li>Feature contributions describe model behaviour relative to the stated reference, not causal effects or what would happen if an input were changed.</li>
    </ul>
    {record.document.evidence_kind==='synthetic_test'&&<p><strong>Synthetic test record — not authenticated model execution or a real forecast.</strong></p>}
    {context.reason&&<p role="status">{context.reason}</p>}
    {context.missing_shots!==null&&<p>{context.missing_shots.length} of the 4 named shot input fields are retained as missing. A genuine zero is a recorded value; missing means no value was retained. Neither is the same as absent or inconsistent metadata.</p>}
    <ul aria-label="Task-specific input limitations">{context.tasks.map(t=><li key={t.task}>
      <strong>{titles[t.task]}:</strong> {!t.configured?'Selected feature configuration is unsupported or unverified; shot relevance and model-specific field counts are unknown.':
        t.task==='goals'?<>The selected CS25 configuration includes the four shot inputs. {t.fitted_missing_handling_recorded
          ?'The saved Poisson execution used its retained fitted missing-value handling; raw missing values remain missing. Successful preprocessing does not establish predictive quality with missing shots.'
          :t.execution==='recorded'?'No missing CS25 inputs require handling in this retained snapshot. Successful preprocessing does not establish predictive quality.'
          :'Successful fitted missing-value handling is unverified for this task; no other task’s execution evidence is substituted.'}</>
          :'The selected C21 configuration does not directly use the four shot columns.'}
      {t.configured&&t.execution!=='recorded'&&<span> Execution evidence: {t.execution}; successful real processing is not established by this notice.</span>}
    </li>)}</ul>
    <p className="small">{known.length?<>Player availability, referee, weather and news inputs are not included in the selected feature sets for {known.map(t=>titles[t.task]).join(', ')}. </>:'Supplementary-feature inclusion is unknown for the unverified configurations. '}
      Whether such information was available is unknown/unverified; this notice does not check it or confirm its absence.</p>
    <p className="small">Retained generation-time input cutoff: {cutoff(time)?<time dateTime={time}>{time}</time>:'Unknown — missing or invalid timing evidence'}. This is not proof of source authenticity. This historical record is not refreshed or invalidated using the current clock or live-cache age.</p>
    <p><strong>The original strict-snapshot checks have not passed. This saved development preview is not publishable.</strong> Retained SHAP, a matching calibration assessment or successful preprocessing does not establish prediction eligibility.</p>
    <details className="disclosure"><summary>Retained input and explanation limitations</summary>
      <p>Counts below refer only to the selected model’s named raw input fields, before fitted imputation or scaling. Numeric counts include genuine zeros. They do not establish complete source coverage, freshness, authenticity or historical publication evidence.</p>
      <ul aria-label="Model-specific retained field counts">{context.tasks.map(t=><li key={t.task}>{titles[t.task]} · {t.configured?t.feature_set:'Unverified feature set'}: {t.counts
        ?`${t.counts.fields} configured raw fields; ${t.counts.numeric} numeric (including ${t.counts.zero} zeros), ${t.counts.missing} retained missing.`
        :'Counts unavailable — input or selected-configuration evidence is unverified.'}</li>)}</ul>
      <p>C21 comprises the paired form, goals, venue, season, EPL rest-day and opponent-context fields plus three retained differences. CS25 adds only these shot fields:</p>
      <ul>{SHOT_FIELDS.map(name=><li key={name}>{language[name].label} · <code>{name}</code></li>)}</ul>
      <p className="small">Shot means use up to five same-season EPL matches across venues. Any missing selected observation leaves the mean missing; observations are not skipped or backfilled. No raw values are replaced with zero or reconstructed fitted values here.</p>
      {context.missing_shots!==null&&<p className="small">Missing shot names: {context.missing_shots.length?context.missing_shots.join(', '):'None among these four retained fields'}. Genuine zero shot names: {context.zero_shots!.length?context.zero_shots!.join(', '):'None among these four retained fields'}.</p>}
      <p>Opponent-adjusted fields remain in the full 27-value table but are not used by the verified C21/CS25 configurations. “Not used by this selected model” differs from a missing value.</p>
      <p>Where retained explanations are available, their scales remain WDL class scores, calibrated O/U event log odds and Poisson log expected-goal rates. Contributions are not probability percentage points or additive goals. This notice does not establish that an explanation is available for this record.</p>
      <p>Independent history coverage, actual completion times, original publication and source authenticity remain unverified. Recorded cutoff, generation, save and kickoff times are distinct; their existing context remains below. No confidence interval, confidence score, quality grade or new performance statistic is inferred from field availability.</p>
    </details>
  </section>;
}
