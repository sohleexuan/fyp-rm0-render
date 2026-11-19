import type {Preview,Market,Goals} from '../api/development-preview';
import {utcLabel} from '../api/upcoming';
import {GoalDistributionTable} from './GoalDistributionTable';
const pct=(p:number)=>`${(p*100).toFixed(2)}%`;
export function PreviewOutput({data,historical=false}:{data:Preview;historical?:boolean}) {
  if(data.state!=='complete'&&data.state!=='partial')return null;
  const strict=data.execution_scope==='local_strict_forecast';
  return <>

      <p><strong>{strict?'Local strict forecast':historical?'Saved development preview':data.state==='partial'?'Partial development preview':'Development preview ready'}</strong> · Not publishable</p>
      {!strict&&<>
        <p className="small">Data acquired: {utcLabel(data.data_fetched_at_utc!)}. Input cutoff: {utcLabel(data.input_cutoff_utc!)}. Completed: {utcLabel(data.completed_at_utc!)}.</p>
        <p className="small">The application input policy passed. The original strict snapshot contract has not passed. Independent coverage, actual completion times and original publication remain unverified.</p>
      </>}
      {strict&&!historical&&<p className="small">Input cutoff {data.input_cutoff_utc}. Started {data.started_at_utc}. Completed {data.completed_at_utc}.</p>}
      {historical&&<p className="small">{data.missing_shot_features} shot features are missing. The existing fitted model preprocessing handled missing values; raw inputs were not zero-filled or refitted.</p>}
      {(['wdl','ou','goals'] as const).map(task=>{
        const value=data.tasks![task];
        return <section key={task} aria-label={`${task} development output`}>
          <h4>{task==='wdl'?'W/D/L':task==='ou'?'O/U 2.5':'Goals and scorelines'} · {value.processing==='sigmoid'?'Sigmoid calibrated':'Raw'}</h4>
          <p className="small">Selected model: {value.model_id}</p>
          {task==='ou'&&<p className="small">Under means 0–2 total goals; Over means 3 or more total goals.</p>}
          {value.status==='unavailable'?<p>Task unavailable. No substitute output was used.</p>:task!=='goals'?<ul>{(value.output as Market).labels.map((label,i)=><li key={label}>{label==='H'?'Home win':label==='D'?'Draw':label==='A'?'Away win':label}: {pct((value.output as Market).probabilities[i])}</li>)}</ul>:(()=>{
            const goals=value.output as Goals;
            return <><p>Expected goals: home {goals.expected_home_goals.toFixed(3)} · away {goals.expected_away_goals.toFixed(3)}. Independent Poisson model.</p>
              <GoalDistributionTable home={goals.home_goal_distribution} away={goals.away_goal_distribution}/>
              <h4>Top five scorelines · Poisson-derived</h4><ol>{goals.top_scorelines.map(s=><li key={`${s.home_goals}-${s.away_goals}`}>{s.home_goals}–{s.away_goals}: {pct(s.probability)}</li>)}</ol>
              <p className="small">Poisson-derived W/D/L: {goals.wdl_probabilities.map(pct).join(' / ')}. Poisson-derived Under/Over: {goals.ou_probabilities.map(pct).join(' / ')}. These are separate from the selected classifier outputs. K={goals.K}; omitted tail mass {goals.tail_mass.toExponential(2)}.</p></>;
          })()}</section>;
      })}
      </>;
}
