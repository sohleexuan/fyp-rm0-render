import {CORE_FEATURES} from '../api/contracts';
import {CS_FEATURES} from '../api/poisson-explanation';
import {parsePreparation} from '../api/prediction-preparation';
import type {PreparationResponse} from '../api/prediction-preparation';
import type {UpcomingFixture} from '../api/upcoming';
import {SHOT_FIELDS} from './retained-input-limitations';
import {POISSON_FEATURE_LANGUAGE as language} from './poisson-feature-language';

// Presentation of the same validated preparation candidate only. Membership is
// the existing increment-1-v1 C/CS mapping, never proof of model execution.
export function currentPreparedLimitations(fixture:UpcomingFixture,preparation:PreparationResponse){
  try{parsePreparation(preparation,fixture);}catch{return {state:'unverified' as const,input:null,counts:null,shots:null};}
  const input=preparation.prepared_input;
  if(!input)return {state:'unavailable' as const,input:null,counts:null,shots:null};
  if(input.configuration_version!=='increment-1-v1')return {state:'unsupported' as const,input,counts:null,shots:null};
  const values=new Map(input.feature_names.map((name,i)=>[name,input.feature_values[i]]));
  const count=(names:readonly string[])=>({fields:names.length,numeric:names.filter(n=>values.get(n)!==null).length,
    missing:names.filter(n=>values.get(n)===null).length,zero:names.filter(n=>values.get(n)===0).length});
  return {state:'supported' as const,input,counts:{C21:count(CORE_FEATURES),CS25:count(CS_FEATURES)},
    shots:{missing:SHOT_FIELDS.filter(n=>values.get(n)===null),zero:SHOT_FIELDS.filter(n=>values.get(n)===0)}};
}

export function CurrentPreparationLimitations({fixture,preparation}:{fixture:UpcomingFixture;preparation:PreparationResponse}){
  const context=currentPreparedLimitations(fixture,preparation),{input,counts,shots}=context;
  return <section className="evidence-notice" aria-label="Prepared input limitations">
    <h4>Prepared input limitations</h4>
    <p>This is preparation evidence only. It does not show that a prediction was generated, fitted preprocessing ran, sigmoid was applied or a prediction was saved.</p>
    {input?.evidence_mode==='synthetic_test'&&<p><strong>Synthetic preparation fixture — not real execution evidence.</strong></p>}
    {input?.evidence_mode==='prospective_unverified'&&<p>Prospective input declarations; source authenticity remains unverified.</p>}
    {context.state!=='supported'?<p role="status">{context.state==='unsupported'
      ?'The prepared configuration is unsupported for this notice. Model-specific membership, missing/zero counts and supplementary-feature inclusion are unknown.'
      :'Bound prepared input is unavailable or unverified. No protected field counts or vector are shown by this notice.'}</p>:<>
      <p>{shots!.missing.length} of the 4 named shot raw fields are prepared as missing; {shots!.zero.length} contain genuine zero. C21 for the selected W/D/L and O/U configurations excludes these four columns; CS25 for the selected Poisson configuration includes them. Configured membership does not establish successful execution.</p>
      <p>A prepared null remains missing. Fitted missing-value handling has not been established by this snapshot. Even successful handling would not establish predictive quality with missing shots.</p>
      <details className="disclosure"><summary>Prepared model-input scope</summary>
        <p>Counts refer only to named model-specific raw fields, before preprocessing; numeric fields include genuine zeros. They do not measure complete source coverage.</p>
        <ul aria-label="Prepared model-specific raw field counts">{(['C21','CS25'] as const).map(set=><li key={set}>{set} · {counts![set].fields} configured raw fields; {counts![set].numeric} numeric (including {counts![set].zero} zeros), {counts![set].missing} prepared missing.</li>)}</ul>
        <ul>{SHOT_FIELDS.map(name=><li key={name}>{language[name].label} · <code>{name}</code>: {input!.feature_values[input!.feature_names.indexOf(name)]===null?'Missing':input!.feature_values[input!.feature_names.indexOf(name)]}</li>)}</ul>
        <p>Shot means use up to five earlier same-season EPL matches across venues. Any missing selected observation leaves the mean missing; observations are not skipped or backfilled. No features, differences or fitted replacements are calculated here.</p>
        <p>Opponent-adjusted fields remain in the 27-value snapshot but are outside the supported C21/CS25 subsets. A field outside a model’s configuration is different from a missing input.</p>
        <p>Player availability, referee, weather and news inputs are outside these supported feature sets. Whether such information was available is unknown/unverified; it was not checked or confirmed absent.</p>
      </details>
    </>}
    {input&&<p className="small">Recorded preparation cutoff: <time dateTime={input.information_cutoff_utc}>{input.information_cutoff_utc}</time>. Existing preparation/comparison context retains check, build, retrieval and available acquisition times; unknown times stay unknown. These are not generation or save times.</p>}
    <p className="small">Input comparison, retained SHAP and calibration evidence do not establish eligibility. Source authenticity, independent coverage and original publication remain unverified. Original strict checks are unchanged. Development preview / Not publishable; predictions remain unavailable.</p>
  </section>;
}
