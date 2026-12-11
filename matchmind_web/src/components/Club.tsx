import { clubName } from '../footballNames';
export function crestUrl(id: string) { return id === 'coventry' ? 'https://crests.football-data.org/1076.png' : '/crests/' + encodeURIComponent(id) + '.png'; }
const shortNames: Record<string, string> = {
  brighton: 'Brighton', bournemouth: 'Bournemouth', newcastle: 'Newcastle United', wolves: 'Wolves',
  west_brom: 'West Brom', tottenham: 'Tottenham', west_ham: 'West Ham',
};
export function shortClubName(id: string, name: string) { return clubName(name, shortNames[id]); }

export function Club({ id, name, home = false, href }: {id: string; name: string; home?: boolean; href?: string}) {
  const crest = <img src={crestUrl(id)} alt="" width="36" height="36"/>;
  const displayName = shortClubName(id, name);
  return <span className={'score-club' + (home ? ' home-club' : '')}>
    {!home && crest}
    <strong>{href ? <a className="score-club-link" href={href}>{displayName}</a> : displayName}</strong>
    {home && crest}
  </span>;
}
