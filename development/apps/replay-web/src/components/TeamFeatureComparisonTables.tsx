import {POISSON_FEATURE_LANGUAGE as language} from './poisson-feature-language';
import './retained-team-comparison.css';

// Explicit presentation inputs. Neither context needs a fabricated SavedRecord.
export type ComparisonInput={feature_names:readonly string[];feature_values:readonly (number|null)[];missing_features:readonly string[]};
const metrics=[
  ['form_ppg_5','Recent points per game'],
  ['goals_for_avg_5','Recent goals scored'],
  ['goals_against_avg_5','Recent goals conceded'],
  ['venue_ppg_5','Venue points per game'],
  ['venue_goals_for_avg_5','Venue goals scored'],
  ['venue_goals_against_avg_5','Venue goals conceded'],
  ['season_ppg','Season points per game'],
  ['rest_days_epl','Days since last EPL match'],
  ['opponent_strength_avg_5','Recent opponents’ points per game'],
  ['shots_avg_5','Recent shots'],
  ['shots_on_target_avg_5','Recent shots on target'],
] as const;
const differences=['form_ppg_diff','season_ppg_diff','rest_days_epl_diff'] as const;
const required=[...metrics.flatMap(([name])=>[`home_${name}`,`away_${name}`]),...differences];
type Cell={kind:'value';value:number}|{kind:'missing'|'unavailable';reason:string};
const text=(value:unknown):value is string=>typeof value==='string'&&value.trim().length>0;

// Presentation-only lookup. No feature calculation, imputation or new differences.
export function comparisonCells(input:ComparisonInput|undefined):Map<string,Cell>{
  const names=input?.feature_names,values=input?.feature_values,missing=input?.missing_features;
  const shape=Array.isArray(names)&&names.every(text)&&Array.isArray(values)&&names.length===values.length
    &&Array.isArray(missing)&&missing.every(text)&&new Set(missing).size===missing.length&&missing.every(n=>names.includes(n));
  return new Map<string,Cell>(required.map((name):[string,Cell]=>{
    if(!shape)return [name,{kind:'unavailable',reason:'Invalid or absent input evidence'}];
    const indices=names.flatMap((n,i)=>n===name?[i]:[]);
    if(indices.length!==1)return [name,{kind:'unavailable',reason:indices.length?'Ambiguous feature name':'Feature not retained'}];
    const value=values[indices[0]];
    if(value!==null&&(typeof value!=='number'||!Number.isFinite(value)))return [name,{kind:'unavailable',reason:'Invalid retained value'}];
    if(missing.includes(name)!==(value===null))return [name,{kind:'unavailable',reason:'Missing flag does not match the retained value'}];
    return [name,value===null?{kind:'missing',reason:'Retained null'}:{kind:'value',value}];
  }));
}

function Value({cell,name}:{cell:Cell;name:string}){
  return <>{cell.kind==='value'?<span>{String(cell.value)}</span>:<span className="missing-value">{cell.kind==='missing'?'Missing':'Unavailable'} · {cell.reason}</span>}<code className="feature-name">{name}</code></>;
}

export function TeamFeatureComparisonTables({values,homeName,awayName,stage}:{values:Map<string,Cell>;homeName:string;awayName:string;stage:'history'|'current'}){
  return <>
    <div className="table-region" role="region" aria-label={stage==='history'?'Paired retained team metrics':'Paired prepared team metrics'} tabIndex={0}><table>
      <caption>11 paired metrics · selected-model C21 / CS25 inputs</caption>
      <thead><tr><th scope="col">Metric</th><th scope="col">Unit</th><th scope="col">Home · {homeName}</th><th scope="col">Away · {awayName}</th><th scope="col">Window / context</th></tr></thead>
      <tbody>{metrics.map(([name,label])=><tr key={name}><th scope="row">{label}</th><td>{language[`home_${name}`].unit}</td>
        <td><Value cell={values.get(`home_${name}`)!} name={`home_${name}`}/></td><td><Value cell={values.get(`away_${name}`)!} name={`away_${name}`}/></td>
        <td>{name.startsWith('venue_')?<><p>Home team: {language[`home_${name}`].description}</p><p>Away team: {language[`away_${name}`].description}</p></>:language[`home_${name}`].description}</td></tr>)}</tbody>
    </table></div>
    <p className="small">Points: win 3, draw 1, loss 0. Recent windows use up to five matches and reset each season; venue windows filter home or away first. Shot means are missing if any selected observation is missing; observations are not skipped or backfilled. Genuine zero stays zero. Missing cells, including rows missing on both sides, remain visible.</p>
    <div className="table-region" role="region" aria-label={stage==='history'?'Retained home-minus-away differences':'Prepared home-minus-away differences'} tabIndex={0}><table>
      <caption>Three retained home-minus-away differences · {stage==='history'?'saved':'prepared'} values, not recomputed</caption>
      <thead><tr><th scope="col">Difference</th><th scope="col">{stage==='history'?'Saved value':'Prepared value'}</th><th scope="col">Unit / definition</th></tr></thead>
      <tbody>{differences.map(name=><tr key={name}><th scope="row">{language[name].label}</th><td><Value cell={values.get(name)!} name={name}/></td><td>{language[name].unit}<p>{language[name].description}</p></td></tr>)}</tbody>
    </table></div>
  </>;
}
