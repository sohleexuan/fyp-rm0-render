import {parsePublicGoalDistribution} from '../api/public-goal-distribution';
import {GoalDistributionTable} from './GoalDistributionTable';
const percent=(p:number)=>`${p>0&&p*100<.01?(p*100).toExponential(4):(p*100).toFixed(2)}%`;
export function PublicGoalDistribution({value,homeTeam,awayTeam}:{value:unknown;homeTeam:string;awayTeam:string}){
  const distribution=parsePublicGoalDistribution(value);
  if(distribution.state!=='available')return <p role="status">Saved goal distributions are unavailable for this record. Other saved prediction outputs remain available.</p>;
  return <div className="public-goal-distribution">
    <GoalDistributionTable home={distribution.home_goal_distribution} away={distribution.away_goal_distribution}
      homeLabel={`Home: ${homeTeam}`} awayLabel={`Away: ${awayTeam}`} formatProbability={percent}/>
    <p className="small">Goal counts 0–{distribution.K} (K={distribution.K}). Each column sums the saved scoreline probabilities for that team’s goal count. The saved scoreline grid was truncated to 0–K goals for both teams and normalized to total 1. These table values are copied without further normalization; expected goals above remain the original model estimates.</p>
    <p className="small">Saved joint omitted tail mass: {distribution.tail_mass.toExponential(6)}. This is the probability that at least one team scores more than {distribution.K} goals, not a separate omitted probability for each team. It is not added to either column.</p>
  </div>;
}
