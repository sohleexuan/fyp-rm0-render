import {CORE_FEATURES} from '../api/contracts';
import type {WdlExplanation} from '../api/wdl-explanation';

type Evidence=NonNullable<WdlExplanation['explanation']>;
export type LocalFeature=Evidence['local']['features'][number];
export type FeatureLanguage={label:string;description:string;unit:string};

// Definitions follow epl_pipeline.features.summarize / _FeatureState and the
// retained window=5 configuration. Values remain the DTO's original raw values.
const language:Record<string,FeatureLanguage>={};
for(const side of ['home','away'] as const){
  const team=side==='home'?'Home':'Away',venue=side==='home'?'home':'away';
  const definitions:Record<string,FeatureLanguage>={
    form_ppg_5:{label:`${team} recent points per game`,description:'Average points over up to five most recent EPL matches, home and away.',unit:'points per game'},
    goals_for_avg_5:{label:`${team} recent goals scored`,description:'Average goals scored over up to five most recent EPL matches, home and away.',unit:'goals per game'},
    goals_against_avg_5:{label:`${team} recent goals conceded`,description:'Average goals conceded over up to five most recent EPL matches, home and away.',unit:'goals per game'},
    venue_ppg_5:{label:`${team} points per ${venue} game`,description:`Average points over up to five most recent EPL matches played ${venue==='home'?'at home':'away'}.`,unit:'points per game'},
    venue_goals_for_avg_5:{label:`${team} goals scored per ${venue} game`,description:`Average goals scored over up to five most recent EPL matches played ${venue==='home'?'at home':'away'}.`,unit:'goals per game'},
    venue_goals_against_avg_5:{label:`${team} goals conceded per ${venue} game`,description:`Average goals conceded over up to five most recent EPL matches played ${venue==='home'?'at home':'away'}.`,unit:'goals per game'},
    season_ppg:{label:`${team} season points per game`,description:'Average points over all earlier EPL matches in the same season.',unit:'points per game'},
    rest_days_epl:{label:`${team} days since last EPL match`,description:'Calendar-date gap since the previous EPL match in this season; other competitions are not included.',unit:'calendar days'},
    opponent_strength_avg_5:{label:`${team} recent opponents’ points per game`,description:'Mean opponents’ season points per game, measured before each historical match date, over eligible games among the last five EPL matches. Only games with both opponent and league points-per-game history enter this mean.',unit:'points per game'},
  };
  for(const [name,definition] of Object.entries(definitions))language[`${side}_${name}`]=definition;
}
Object.assign(language,{
  form_ppg_diff:{label:'Recent points-per-game difference (home minus away)',description:'Home recent points per game minus away recent points per game.',unit:'points per game difference'},
  season_ppg_diff:{label:'Season points-per-game difference (home minus away)',description:'Home season points per game minus away season points per game.',unit:'points per game difference'},
  rest_days_epl_diff:{label:'EPL rest-day difference (home minus away)',description:'Home calendar days since the last EPL match minus away calendar days since the last EPL match.',unit:'calendar-day difference'},
} satisfies Record<string,FeatureLanguage>);

export const WDL_FEATURE_LANGUAGE:Readonly<Record<string,FeatureLanguage>>=language;
const index=new Map(CORE_FEATURES.map((name,i)=>[name,i]));
const featureOrder=(name:string)=>index.get(name)??CORE_FEATURES.length;

export function localFactors<T extends {name:string;contributions:readonly number[]}>(features:readonly T[],axis:number){
  // Compare retained full-precision magnitudes. Exact ties use C feature order.
  // No epsilon, rounding, thresholding or modification of the source array.
  const ranked=[...features].sort((a,b)=>Math.abs(b.contributions[axis])-Math.abs(a.contributions[axis])||featureOrder(a.name)-featureOrder(b.name));
  const positive=ranked.filter(f=>f.contributions[axis]>0),negative=ranked.filter(f=>f.contributions[axis]<0);
  return {positive:positive.slice(0,3),negative:negative.slice(0,3),positiveCount:positive.length,negativeCount:negative.length,
    zeroCount:ranked.filter(f=>f.contributions[axis]===0).length};
}

export function globalFactors<T extends {name:string;importance:readonly number[]}>(features:readonly T[],axis:number){
  return [...features].sort((a,b)=>b.importance[axis]-a.importance[axis]||featureOrder(a.name)-featureOrder(b.name));
}

export function factorSentence(name:string,contribution:number,className:string){
  const direction=contribution>0?'positively':contribution<0?'negatively':null;
  return direction?`${language[name].label} contributed ${direction} to the ${className} class score relative to the retained training reference.`
    :`${language[name].label} had zero grouped contribution to the ${className} class score relative to the retained training reference.`;
}
