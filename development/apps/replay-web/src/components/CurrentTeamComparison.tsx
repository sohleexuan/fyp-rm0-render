import type {PreparationResponse} from '../api/prediction-preparation';
import {parsePreparation} from '../api/prediction-preparation';
import type {UpcomingFixture} from '../api/upcoming';
import {comparisonCells,TeamFeatureComparisonTables} from './TeamFeatureComparisonTables';

export function CurrentTeamComparison({fixture,preparation}:{fixture:UpcomingFixture;preparation:PreparationResponse}){
  let valid=true;try{parsePreparation(preparation,fixture);}catch{valid=false;}
  const input=valid?preparation.prepared_input:null;
  const values=comparisonCells(input??undefined),unavailable=[...values.values()].filter(v=>v.kind==='unavailable').length,missing=[...values.values()].filter(v=>v.kind==='missing').length;
  return <section className="retained-team-comparison panel" aria-label="Current prepared team feature comparison">
    <div className="panel-heading"><h4>Prepared team feature comparison</h4><span className="badge badge-subtle">Development preview / Not publishable</span></div>
    {!input?<p role="status">{valid?'No bound prepared input snapshot was supplied. Comparison requires the explicit local development mode, administrator access and usable server input evidence.':'Comparison withheld: preparation or input bindings could not be verified for this selection.'}</p>:<>
      <p role="status">{missing||unavailable?'Partial prepared comparison':'Prepared input comparison'}</p>
      <p>These are the server’s prepared inputs for this selection, before fitted preprocessing. Preparation is not a completed or saved prediction. Higher values are not universally better.</p>
      {input.evidence_mode==='synthetic_test'&&<p><strong>Synthetic preparation fixture — no real forecast evidence.</strong></p>}
      {missing>0&&<p>{missing} selected-model input cells are retained as missing. Values were not filled.</p>}
      <dl className="evidence-times">
        <div><dt>Recorded input cutoff (UTC)</dt><dd><time dateTime={input.information_cutoff_utc}>{input.information_cutoff_utc}</time></dd></div>
        <div><dt>Candidate built (UTC)</dt><dd>{input.built_at_utc?<time dateTime={input.built_at_utc}>{input.built_at_utc}</time>:'Unknown — not retained'}</dd></div>
        <div><dt>Input retrieval recorded (UTC)</dt><dd>{input.retrieved_at_utc?<time dateTime={input.retrieved_at_utc}>{input.retrieved_at_utc}</time>:'Unknown — not retained'}</dd></div>
        <div><dt>Preparation checked (UTC)</dt><dd><time dateTime={preparation.checked_at_utc}>{preparation.checked_at_utc}</time></dd></div>
      </dl>
      {preparation.local_data?.current_season?.fetched_at_utc&&<p className="small">Provider content acquired: {preparation.local_data.current_season.fetched_at_utc}. Acquisition is not publication or actual completion time.</p>}
      <p className="small">The cutoff, build, retrieval, server check, scheduled kickoff ({fixture.kickoff_at_utc}) and historical match dates have different meanings. Unknown permitted times stay unknown. No generation or save time is inferred from preparation.</p>
      <TeamFeatureComparisonTables values={values} homeName={fixture.home_team.name} awayName={fixture.away_team.name} stage="current"/>
      <details className="disclosure"><summary>Prepared comparison context</summary>
        <p>Dataset {input.dataset_version} · Configuration {input.configuration_version}</p>
        <p className="source-code">Snapshot ID: {input.feature_snapshot_id}<br/>Snapshot SHA-256: {input.feature_snapshot_sha256}<br/>Domain fixture: {input.fixture_id} · revision {input.fixture_revision}</p>
        <p>The snapshot ID and content digest identify this preparation candidate. They are not an execution ID or the development worker’s generation/input revision. No saved record identity is fabricated.</p>
      </details>
      <details className="disclosure"><summary>Inspect all 27 prepared raw input values</summary><p className="small">C21/CS25 use their configured subsets. Opponent-adjusted fields are retained here but excluded from the selected-model comparison.</p>
        <div className="table-region" role="region" aria-label="Prepared raw input features" tabIndex={0}><table><caption>27 server input fields in original order</caption><thead><tr><th>Feature</th><th>Value</th><th>Missing</th></tr></thead><tbody>{input.feature_names.map((name,i)=><tr key={name}><th scope="row">{name}</th><td>{input.feature_values[i]??'Missing'}</td><td>{input.feature_values[i]===null?'Yes':'No'}</td></tr>)}</tbody></table></div>
      </details>
      <p className="small">This comparison does not establish source authenticity, strict-snapshot acceptance, prediction eligibility or publication approval. Predictions remain unavailable; the original strict snapshot boundary is unchanged.</p>
    </>}
  </section>;
}
