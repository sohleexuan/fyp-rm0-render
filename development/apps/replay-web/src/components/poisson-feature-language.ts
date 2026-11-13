import {CS_FEATURES} from '../api/poisson-explanation';
import {WDL_FEATURE_LANGUAGE} from './wdl-feature-language';
import type {FeatureLanguage} from './wdl-feature-language';

// Source: epl_pipeline.features.mean/summarize/update_day, window=5 and
// reset_each_season=true. Missing observations are NOT skipped in these means.
const language:Record<string,FeatureLanguage>={...WDL_FEATURE_LANGUAGE};
for(const side of ['home','away'] as const){
  const team=side==='home'?'Home':'Away';
  for(const [field,statistic,unit] of [['shots_avg_5','shots','shots per game'],['shots_on_target_avg_5','shots on target','shots on target per game']]){
    language[`${side}_${field}`]={label:`${team} recent ${statistic}`,
      description:`Average ${statistic} by this team over up to five most recent EPL matches, home and away, in the same season before the target date. Missing if the window is empty or any selected match lacks this statistic; missing matches are not skipped or replaced by older matches. Genuine zeros are included.`,unit};
  }
}
export const POISSON_FEATURE_LANGUAGE:Readonly<Record<string,FeatureLanguage>>=language;
const order=new Map(CS_FEATURES.map((name,i)=>[name,i]));
function position(name:string){const i=order.get(name);if(i===undefined)throw new Error('Unknown Poisson input feature.');return i;}
export function poissonLocalFactors<T extends {name:string;contributions:readonly number[]}>(features:readonly T[],axis:number){
  const ranked=[...features].sort((a,b)=>Math.abs(b.contributions[axis])-Math.abs(a.contributions[axis])||position(a.name)-position(b.name));
  const positive=ranked.filter(f=>f.contributions[axis]>0),negative=ranked.filter(f=>f.contributions[axis]<0);
  return {positive:positive.slice(0,3),negative:negative.slice(0,3),positiveCount:positive.length,negativeCount:negative.length,zeroCount:ranked.filter(f=>f.contributions[axis]===0).length};
}
export function poissonGlobalFactors<T extends {name:string;importance:readonly number[]}>(features:readonly T[],axis:number){
  return [...features].sort((a,b)=>b.importance[axis]-a.importance[axis]||position(a.name)-position(b.name));
}
export function poissonFactorSentence(name:string,n:number,target:string){
  return n===0?`${language[name].label} had zero grouped contribution to ${target} log expected goals relative to the retained training reference.`
    :`${language[name].label} contributed ${n>0?'positively':'negatively'} to ${target} log expected goals relative to the retained training reference.`;
}
