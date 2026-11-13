const percent=(p:number)=>`${(p*100).toFixed(2)}%`;
export function GoalDistributionTable({home,away,homeLabel='Home',awayLabel='Away',formatProbability=percent}:{
  home:number[];away:number[];homeLabel?:string;awayLabel?:string;formatProbability?:(probability:number)=>string;
}){
  return <div className="table-region" role="region" aria-label="Goal distribution table" tabIndex={0}>
    <table><caption>Poisson-derived goal distributions</caption><thead><tr><th scope="col">Goals</th><th scope="col">{homeLabel}</th><th scope="col">{awayLabel}</th></tr></thead>
      <tbody>{home.map((p,i)=><tr key={i}><th scope="row">{i}</th><td>{formatProbability(p)}</td><td>{formatProbability(away[i])}</td></tr>)}</tbody>
    </table>
  </div>;
}
