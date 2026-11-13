import type {SavedRecord} from '../api/development-history';
import {comparisonCells,TeamFeatureComparisonTables} from './TeamFeatureComparisonTables';

const text=(value:unknown):value is string=>typeof value==='string'&&value.trim().length>0;
const sha=(value:unknown)=>typeof value==='string'&&/^[a-f0-9]{64}$/.test(value);

// Preserve microsecond ordering for the retained UTC timestamp format. This is
// a display consistency check, not FR31 eligibility or strict-snapshot validation.
function instant(value:unknown):bigint|null{
  if(typeof value!=='string')return null;
  const match=/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(value);
  if(!match)return null;
  const base=Date.parse(`${match[1]}Z`);
  if(!Number.isFinite(base)||new Date(base).toISOString().slice(0,19)!==match[1])return null;
  return BigInt(base)*1000n+BigInt((match[2]??'').padEnd(6,'0'));
}
function RecordedTime({value}:{value:unknown}){
  return instant(value)===null?<span>Unknown — absent or invalid</span>:<time dateTime={value as string}>{value as string}</time>;
}
export function RetainedTeamComparison({record}:{record:SavedRecord}){
  const {document:doc}=record,input=doc.input,preview=doc.preview,fixture=doc.fixture;
  const values=comparisonCells(input),unavailable=[...values.values()].filter(c=>c.kind==='unavailable').length,missing=[...values.values()].filter(c=>c.kind==='missing').length;
  const times=[['Recorded input cutoff (UTC)',preview?.input_cutoff_utc],['Original prediction generated (UTC)',preview?.completed_at_utc],
    ['Original record saved (UTC)',record.saved_at_utc],['Kickoff recorded at generation (UTC)',fixture?.kickoff_at_utc],
    ['Recorded data fetched (UTC)',preview?.data_fetched_at_utc]] as const;
  const [cutoff,generated,saved,kickoff,fetched]=times.map(([,value])=>instant(value));
  const issues:string[]=[];
  if(times.some(([,value])=>instant(value)===null))issues.push('One or more recorded times are absent or invalid; a common pre-match cutoff cannot be fully checked.');
  if(cutoff!==null&&generated!==null&&cutoff>generated)issues.push('The input cutoff is later than prediction generation.');
  if(generated!==null&&saved!==null&&generated>saved)issues.push('Prediction generation is later than the save time.');
  if(saved!==null&&kickoff!==null&&saved>=kickoff)issues.push('The save time is not before the kickoff recorded at generation.');
  if(fetched!==null&&cutoff!==null&&fetched>cutoff)issues.push('The recorded data fetch is later than the input cutoff.');
  if(!text(input?.dataset_version)||!text(input?.configuration_version)||!sha(input?.revision)||!sha(input?.feature_snapshot_sha256))issues.push('Dataset, configuration, input revision or snapshot evidence is absent or invalid.');
  if(input?.configuration_version&&input.configuration_version!=='increment-1-v1')issues.push('This saved configuration is not covered by the retained feature definitions.');
  if(doc.execution_id!==record.execution_id||preview?.execution_id!==record.execution_id||preview?.input_revision!==input?.revision||fixture?.provider_match_id!==record.provider_match_id)issues.push('The saved record, execution, fixture or input revision is inconsistent.');
  if(unavailable)issues.push(`${unavailable} selected-model input cells are unavailable or inconsistent.`);
  if(missing)issues.push(`${missing} selected-model input cells are explicitly missing in the saved snapshot.`);
  const state=unavailable===values.size?'Comparison unavailable':issues.length?'Partial comparison':'Recorded comparison';
  return <section className="retained-team-comparison panel" aria-label="Retained team feature comparison">
    <div className="panel-heading"><h4>Team feature comparison</h4><span className="badge badge-subtle">Development preview / Not publishable</span></div>
    <p role="status">{state}</p>
    <p>Recorded inputs for this saved prediction, before fitted imputation or scaling. Separate SHAP sections explain model attribution. Higher values are not universally better.</p>
    {doc.evidence_kind==='synthetic_test'&&<p><strong>Synthetic test record — authored presentation evidence, not a real forecast.</strong></p>}
    {issues.length>0&&<ul aria-label="Comparison limitations">{issues.map(issue=><li key={issue}>{issue}</li>)}</ul>}
    <dl className="evidence-times">{times.map(([label,value])=><div key={label}><dt>{label}</dt><dd><RecordedTime value={value}/></dd></div>)}</dl>
    <p className="small">The recorded input cutoff applies to both teams when present; absent or inconsistent timing is flagged above. It is distinct from generation, saving, kickoff, historical match dates and source publication. Historical match dates are not supplied by this input DTO. Definitions describe same-season EPL history strictly before the target match date; they do not prove historical availability or source authenticity.</p>
    <TeamFeatureComparisonTables values={values} homeName={fixture.home_team.name} awayName={fixture.away_team.name} stage="history"/>
    <details className="disclosure"><summary>Recorded comparison context</summary>
      <p>Season {fixture.season_label} · Dataset {text(input?.dataset_version)?input.dataset_version:'Unknown'} · Configuration {text(input?.configuration_version)?input.configuration_version:'Unknown'}</p>
      <p className="source-code">Input revision: {text(input?.revision)?input.revision:'Unknown'}<br/>Snapshot SHA-256: {text(input?.feature_snapshot_sha256)?input.feature_snapshot_sha256:'Unknown'}<br/>Saved content SHA-256: {record.content_sha256}</p>
      <p className="small">Opponent-adjusted fields are excluded from this selected-model comparison and remain in the full raw-input table. This presentation does not establish source authenticity, strict-snapshot validity or prediction/evaluation eligibility. The original strict snapshot has not passed; predictions_available=false.</p>
    </details>
  </section>;
}
