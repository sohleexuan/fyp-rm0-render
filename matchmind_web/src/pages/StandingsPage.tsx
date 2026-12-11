import { clubName } from '../footballNames';
import { tr, locale } from '../i18n';
import { useEffect, useState } from 'react';
import { Club, crestUrl } from '../components/Club';
import { tableUrl, type TableVenue } from '../tableUrl';
import './standings.css';

interface Fixture {
  home: string; away: string; day: string; goals: [number, number] | null;
  kickoff: string | null; detail: boolean;
}
interface RecordLine {
  extra?: Record<string,number>;
  name: string; won: number; drawn: number; lost: number; gf: number; ga: number; shots: number; shot_games: number; clean_sheets: number; recent: Fixture | null;
  home_won: number; away_won: number; home_played: number; away_played: number;
  home_drawn: number; away_drawn: number; home_gf: number; away_gf: number; home_ga: number; away_ga: number;
}
export interface Season {
  through: string; clubs: Record<string, RecordLine>; fixtures: Fixture[]; forecasts: Fixture[];
}

const date = (day: string) => new Date(day + 'T00:00:00Z').toLocaleDateString(locale(), {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
});
const venueLabels = {all:'All', home:'Home', away:'Away'};

function standingRecord(club: RecordLine, venue: TableVenue) {
  if (venue === 'all') return {...club, played: club.won + club.drawn + club.lost};
  const played = club[`${venue}_played`];
  const won = club[`${venue}_won`];
  const drawn = club[`${venue}_drawn`];
  return {...club, played, won, drawn, lost: played - won - drawn, gf: club[`${venue}_gf`], ga: club[`${venue}_ga`]};
}
function matchUrl(season: string, f: Fixture) {
  return '/?' + new URLSearchParams({ day: f.day, match: ['EPL', season.replace('/', '_'), f.home, f.away].join('_') });
}
function MatchRow({ fixture: f, data, season }: {fixture: Fixture; data: Season; season: string}) {
  const centre = f.goals ? f.goals.join(' – ') : new Date(f.kickoff!).toLocaleTimeString('en-GB', {
    timeZone: 'Asia/Kuala_Lumpur', hour: '2-digit', minute: '2-digit',
  });
  const row = <><Club home id={f.home} name={data.clubs[f.home].name}/><strong className="score-num">{centre}</strong>
    <Club id={f.away} name={data.clubs[f.away].name}/></>;
  return <><p className="club-dateline">{date(f.day)}</p>{f.detail
    ? <a className="club-match" href={matchUrl(season, f)}>{row}</a>
    : <div className="club-match">{row}</div>}</>;
}
export function StandingsPage() {
  const [archive, setArchive] = useState<Record<string, Season> | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetch('/season-tables.json', {signal: controller.signal}).then(r => {
      if (!r.ok) throw Error('Missing archive');
      return r.json();
    }).then(setArchive).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, []);
  if (!archive) return <p role="status">{failed ? tr('Season tables could not be loaded.') : tr('Loading season tables…')}</p>;
  const seasons = Object.keys(archive).sort().reverse();
  const query = new URLSearchParams(location.search);
  const season = query.get('season') ?? seasons[0];
  const data = archive[season];
  const clubId = query.get('club');
  if (!Object.hasOwn(archive, season) || (clubId && !Object.hasOwn(data.clubs, clubId)))
    return <p>{tr("This season or club is unavailable.")} <a href="/table">{tr("Back to table")}</a></p>;
  const requestedVenue = query.get('venue');
  const venue = requestedVenue === 'home' || requestedVenue === 'away' ? requestedVenue : 'all';
  const recordVenue = clubId ? 'all' : venue;
  const deductions: Record<string, number> = season === '2023/24' ? {everton: 8, nottingham_forest: 4} : {};
  const rows = Object.entries(data.clubs).map(([id, club]) => {
    const record = standingRecord(club, recordVenue);
    const deduction = recordVenue === 'all' ? deductions[id] ?? 0 : 0;
    return {...record, id, gd: record.gf - record.ga, pts: 3 * record.won + record.drawn - deduction};
  }).sort((a,b) => b.pts - a.pts || b.gd - a.gd || b.gf - a.gf || a.name.localeCompare(b.name));
  const club = rows.find(r => r.id === clubId);
  if (club) {
    const involvesClub = (f: Fixture) => [f.home, f.away].includes(club.id);
    const next = data.fixtures.find(f => involvesClub(f) && f.kickoff && Date.parse(f.kickoff) >= Date.now());
    const history = data.forecasts.filter(involvesClub);
    return <section className="public-scorebook standings-page">
      <a className="back-link" href={tableUrl(season, undefined, venue)}>{tr("← Back to table")}</a>
      <header className="club-heading"><img src={crestUrl(club.id)} alt=""/><div><p className="league-label">{tr("Premier League ·")} {season}</p>
        <h1 className="scorebook-title">{clubName(club.name)}</h1></div></header>
      <h2>{tr("Season record")}</h2><p className="club-dateline">{tr("Through")} {date(data.through)}</p>
      <dl className="club-record">{Object.entries({Played: club.played, Won: club.won, Drawn: club.drawn, Lost: club.lost, Points: club.pts}).map(([label, value]) =>
        <div key={label}><dt>{tr(label)}</dt><dd>{value}</dd></div>)}</dl>
      <h2>{tr("Recent result")}</h2>{club.recent ? <MatchRow fixture={club.recent} data={data} season={season}/> : <p>{tr("No result recorded.")}</p>}
      <h2>{tr("Next fixture")}</h2>{next ? <MatchRow fixture={next} data={data} season={season}/> : <p>{tr("No upcoming fixture in this season’s archive.")}</p>}
      {history.length > 0 && <details><summary>{tr("View prediction history")}</summary>{history.map(f =>
        <p key={f.day}><a href={matchUrl(season, f) + '&view=pre-match'}>{date(f.day)} · {clubName(data.clubs[f.home].name)} v {clubName(data.clubs[f.away].name)}</a></p>)}</details>}
    </section>;
  }
  return <section className="public-scorebook standings-page">
    <p className="league-label">{tr("Premier League")}</p><h1 className="scorebook-title">{tr("Premier League Table")}</h1>
    <div className="season-bar">
      <div className="standings-controls">
        <label>{tr("Season")} <select value={season} onChange={e => location.assign(tableUrl(e.target.value, undefined, venue))}>
          {seasons.map(s => <option key={s}>{s}</option>)}</select></label>
        <nav className="standings-venues" aria-label={tr('Venue')}>
          {(['all', 'home', 'away'] as const).map(option =>
            <a key={option} aria-current={option === venue ? 'page' : undefined} href={tableUrl(season, undefined, option)}>
              {tr(venueLabels[option])}
            </a>)}
        </nav>
      </div>
      <span>{tr("Results through")} {date(data.through)}</span>
    </div>
    <div className="table-region season-ranking" role="region" aria-label={tr("Season standings")} tabIndex={0}>
      <p className="standings-scroll-hint" aria-hidden="true">↔ {tr("Swipe for more")}</p>
      <table>
      <thead><tr>{['Pos','Club','P','W','D','L','GF','GA','GD','Pts'].map(v => <th scope="col" key={v}>{tr(v)}</th>)}</tr></thead>
      <tbody>{rows.map((r,i) => <tr key={r.id}><td>{i+1}</td><th scope="row"><a href={tableUrl(season,r.id,venue)}>
        <img src={crestUrl(r.id)} alt=""/>{clubName(r.name)}</a></th>{[r.played,r.won,r.drawn,r.lost,r.gf,r.ga,r.gd,r.pts].map((v,j) => <td key={j}>{v}</td>)}</tr>)}</tbody>
    </table></div>
    <p className="club-dateline">{tr("Ranked by points, goal difference and goals scored.")}{season === '2023/24' && (venue === 'all'
      ? tr(' Points include deductions for Everton (8) and Nottingham Forest (4).')
      : tr(' Home and away points are calculated before league deductions.'))}</p>
  </section>;
}
