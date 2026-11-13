export type PublicGoalDistribution = {
  state:'available';reason_code:null;K:number;tail_mass:number;
  home_goal_distribution:number[];away_goal_distribution:number[];
}|{
  state:'unavailable';reason_code:'GOAL_DISTRIBUTION_UNAVAILABLE';K:null;tail_mass:null;
  home_goal_distribution:null;away_goal_distribution:null;
};
export type PublicGoalsOutput={expected_home_goals:number;expected_away_goals:number;
  top_scorelines:{home_goals:number;away_goals:number;probability:number}[];
  goal_distribution:PublicGoalDistribution};

const unavailable=():PublicGoalDistribution=>({state:'unavailable',reason_code:'GOAL_DISTRIBUTION_UNAVAILABLE',K:null,tail_mass:null,home_goal_distribution:null,away_goal_distribution:null});
const fields=['state','reason_code','K','tail_mass','home_goal_distribution','away_goal_distribution'];
// A missing or incompatible auxiliary distribution must not hide otherwise valid
// saved rates, scorelines or other tasks. No saved probability is repaired.
export function parsePublicGoalDistribution(value:unknown):PublicGoalDistribution{
  if(!value||typeof value!=='object'||Array.isArray(value))return unavailable();
  const d=value as Record<string,unknown>;
  if(Object.keys(d).length!==fields.length||!fields.every(k=>Object.hasOwn(d,k)))return unavailable();
  if(d.state==='unavailable')return d.reason_code==='GOAL_DISTRIBUTION_UNAVAILABLE'&&d.K===null&&d.tail_mass===null&&d.home_goal_distribution===null&&d.away_goal_distribution===null?d as PublicGoalDistribution:unavailable();
  if(d.state!=='available'||d.reason_code!==null||!Number.isSafeInteger(d.K)||(d.K as number)<10||(d.K as number)>100||
    typeof d.tail_mass!=='number'||!Number.isFinite(d.tail_mass)||d.tail_mass<0||d.tail_mass>1e-10)return unavailable();
  for(const key of ['home_goal_distribution','away_goal_distribution']){
    const probabilities=d[key];
    if(!Array.isArray(probabilities)||probabilities.length!==(d.K as number)+1||
      !probabilities.every(p=>typeof p==='number'&&Number.isFinite(p)&&p>=0&&p<=1)||
      Math.abs(probabilities.reduce((sum:number,p:number)=>sum+p,0)-1)>1e-12)return unavailable();
  }
  return d as PublicGoalDistribution;
}
export function withPublicGoalDistribution(output:Record<string,unknown>){
  const distribution=parsePublicGoalDistribution(output.goal_distribution);
  return distribution===output.goal_distribution?output:{...output,goal_distribution:distribution};
}
