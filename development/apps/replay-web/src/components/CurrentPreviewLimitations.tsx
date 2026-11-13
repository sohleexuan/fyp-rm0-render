import {parsePreview} from '../api/development-preview';
import type {Preview} from '../api/development-preview';
import type {UpcomingFixture} from '../api/upcoming';
import {currentProcessing} from './current-processing-context';

const titles={wdl:'W/D/L',ou:'O/U 2.5',goals:'Poisson goals'};
const processing={wdl:'raw classifier probabilities',ou:'sigmoid-processed classifier probabilities',goals:'raw expected-goal rates and separate Poisson-derived markets'};

// No preparation props: separate component states cannot authenticate a join
// between a preparation candidate and an execution, even for the same fixture.
export function CurrentPreviewLimitations({fixture,data}:{fixture:UpcomingFixture;data:Preview}){
  try{parsePreview(data,fixture);}catch{return <p role="status">Development preview evidence could not be verified. Processing and input limitations are unknown.</p>;}
  if(data.state!=='complete'&&data.state!=='partial')return <p className="small" role="status">No completed preview output is available in this response. Successful task processing and fitted missing-value handling are not established. No prediction is substituted.</p>;
  const contexts=(['wdl','ou','goals']as const).map(task=>currentProcessing(data,fixture,task));
  const recorded=contexts.some(c=>c.state==='recorded'),synthetic=contexts.some(c=>c.state==='synthetic');
  const supplied=data.processing_context!==undefined&&data.processing_context!==null;
  return <section className="panel evidence-notice" aria-label="Current preview uncertainty and limitations">
    <div className="panel-heading"><h4>Understanding this development preview</h4><span className="badge badge-subtle">Development preview / Not publishable</span></div>
    <ul>
      <li>Probabilities are model estimates. A higher probability does not guarantee the outcome.</li>
      <li>Expected goals are estimated scoring rates, not a promised score.</li>
      <li>Sigmoid processing alone does not establish calibration quality or accuracy. Historical evaluation does not guarantee an individual future result.</li>
      <li>Feature explanations describe model behaviour relative to their stated reference, not causal effects or what would happen if an input changed.</li>
    </ul>
    <ul aria-label="Reported current task processing">{(['wdl','ou','goals'] as const).map(task=>{
      const item=data.tasks![task];
      return <li key={task}><strong>{titles[task]}:</strong> {item.status==='computed'&&item.reason===null
        ?`The validated response reports computed ${processing[task]}.`
        :item.status==='unavailable'?'Task unavailable. Successful processing is not established; no other task’s output is substituted.'
        :'Task processing evidence is unverified; the response includes a task reason.'}</li>;
    })}</ul>
    <p className="small">The execution summary reports {data.missing_shot_features} missing shot fields. {recorded
      ?'Execution-scoped configuration and authenticated artifact digests are supplied for tasks marked recorded in the processing context; other tasks retain their own status. The named raw vector and fitted-transform evidence are not supplied.'
      :supplied?'Supplied processing metadata does not establish verified configuration/artifact identities for these tasks. The named raw vector and fitted-transform evidence are not supplied.'
      :'It does not establish the named raw vector, authenticated configuration/artifact identity or fitted-transform evidence.'} Model-specific completeness, genuine-zero counts and successful fitted missing-value handling remain unverified for this execution here. Successful handling would not establish predictive quality with missing shots.</p>
    <details className="disclosure"><summary>Current preview evidence limits</summary>
      <p>The separate preparation candidate is not joined to this execution. Its values, configuration or missing-field counts are not substituted for execution evidence. Configured feature membership is different from successful processing.</p>
      <p>{recorded?'This response includes bound selected-model execution provenance for the individually recorded tasks. Their supported C21/CS25 configurations do not include player, referee, weather or news fields.':synthetic
        ?'This response identifies synthetic execution metadata; it is not real model execution evidence. Supplementary-feature inclusion remains unverified.'
        :supplied?'Processing metadata is supplied, but its execution/artifact provenance cannot be verified here. Supplementary-feature inclusion remains unverified.'
        :'This response does not identify synthetic versus authenticated model execution. Real-model provenance and supplementary-feature inclusion remain unverified here;'} Player, referee, weather and news information was not checked or confirmed absent.</p>
      <p>Existing explanation scales remain WDL class scores, calibrated O/U event log odds and Poisson log expected-goal rates, where evidence exists. Contributions are not probability percentage points or additive goals. This notice does not establish an explanation for this execution, transform contributions or apply sigmoid to Poisson rates.</p>
      <p>Data acquisition, input cutoff and completion times shown with the output are distinct. They are not save, original publication or actual match-completion times. Current freshness and kickoff rules remain unchanged; no save event is inferred.</p>
      <p>No confidence interval, confidence score, quality grade or new performance statistic is inferred from this output or field availability.</p>
    </details>
    <p className="small">Source authenticity, independent history coverage, actual completion times and original publication remain unverified. The original strict snapshot has not passed. Prepared comparison, retained SHAP or calibration assessment does not establish eligibility or publication approval. Predictions remain unavailable.</p>
  </section>;
}
