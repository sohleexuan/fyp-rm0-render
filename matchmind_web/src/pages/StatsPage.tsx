import { clubName, playerName } from '../footballNames';
import { language, tr, locale } from '../i18n';
import { useEffect, useState } from 'react';
import { crestUrl, shortClubName } from '../components/Club';
import { tableUrl } from '../tableUrl';
import type { Season } from './StandingsPage';
import './stats.css';

interface Player { name: string; club: string; position:string; stats: Record<string,number> }
interface Supplement { teams: Record<string, Record<string, number>>; players: Player[] }
interface PlayerSnapshot { through: string; players: Player[] }
interface Archives { season: string; latestPlayers: string; supplement?: Supplement; leaderboards?: SeasonLeaderboards; playerSnapshot?: PlayerSnapshot; xg:Record<string,Record<string,Record<string,number>>>; teams: Record<string, Season>; players: Record<string, Player[]> }
interface RankedRow { name: string; club: string; value: number; games: number; minutes?: number }
interface ClubStats { attendance: number; homeGames: number; squad_value: number }
interface SeasonLeaderboards {
  date: string;
  players: (Omit<RankedRow, 'value'> & {position: string; total: number; per90: number})[];
  clubs: Record<string, ClubStats>;
  statmuse?: Record<string, number>;
  fotmob?: {
    players: Record<string, (RankedRow & {position: string})[]>;
    teams: Record<string, Record<string, number>>;
  };
}
type MetricLabels = Record<string, string>;
type Categories = Record<string, {heading?: string; metrics: MetricLabels}[]>;
const category = (metrics: MetricLabels) => [{metrics}];
const attack = (finishing: MetricLabels, creation: MetricLabels) => [
  {heading:'Shooting & finishing', metrics:finishing},
  {heading:'Chance creation', metrics:creation},
];
const passing = {passes:'Accurate passes', long_balls:'Accurate long balls', crosses:'Accurate crosses'};
const defending = {tackles:'Tackles', interceptions:'Interceptions', clearances:'Clearances', blocks:'Blocked shots'};
const discipline = {yellow_cards:'Yellow cards', red_cards:'Red cards', fouls:'Fouls', fouled:'Fouls suffered'};
const positions = ['All','Forwards','Midfielders','Defenders','Keepers','Unknown'];
const playerMetrics: Categories = {
  'Top stats': category({goals:'Top scorers', assists:'Assists', combined:'Goals + assists'}),
  'Physical performance': category({minutes:'Minutes played', games:'Appearances', speed:'Top speed', distance:'Distance covered', sprints:'Sprints'}),
  Attack: attack({
    shots:'Shots', targeted:'Shots on target per 90', xg:'Expected goals', xgot:'Expected goals on target',
    frequency:'Minutes per goal', big_missed:'Big chances missed',
  }, {
    key_passes:'Chances created', big_created:'Big chances created', xa:'Expected assists', xgi:'xG + xA',
    dribbles:'Successful dribbles', box90:'Touches in opposition box per 90', penalties:'Penalties awarded',
  }),
  Passing: category({...passing, line_break90:'Line-breaking passes'}),
  Defence: category({...defending, actions90:'Defensive contributions per 90', recoveries90:'Recoveries per 90',
    final_third90:'Possession won in final third per 90', penalties_conceded:'Penalties conceded'}),
  Goalkeeping: category({saves:'Saves', keeper_clean:'Clean sheets', save_pct:'Save percentage', prevented:'Goals prevented',
    conceded90:'Goals conceded per 90', claims90:'High claims per 90', sweeps90:'Sweeper actions per 90', penalty_saves:'Penalty saves'}),
  Discipline: category(discipline),
};
const teamMetrics: Categories = {
  'Top stats': category({goals:'Goals scored', difference:'Goal difference',possession:'Average possession', points_rate:'Points per game'}),
  'Physical performance': category({team_distance:'Distance covered'}),
  Attack: attack({
    shots:'Shots', on_target:'Shots on target', xg:'Expected goals', xgd:'xG difference',
    set_piece:'Set piece goals', big_missed:'Big chances missed',
  }, {
    key_passes:'Chances created', big_created:'Big chances created', big:'Big chances', box:'Touches in opposition box',
    corners:'Corners', penalties:'Penalties awarded',
  }),
  Passing: category(passing),
  Defence: category({...defending, final_third:'Possession won in final third per game', set_conceded:'Set piece goals conceded',
    xga:'Expected goals against',pen_conceded:'Penalties conceded',conceded:'Goals conceded', clean_sheets:'Clean sheets'}),
  Goalkeeping: category({saves:'Saves'}),
  Discipline: category(discipline),
  Club: category({attendance:'Attendance', squad_value:'Squad value'}),
};
type Measure = 'per-game' | 'per90' | 'total';
const playerPerGame = ['shots','passes','long_balls','crosses','dribbles','saves','fouls','fouled',...Object.keys(defending)];
const teamPerGame = ['shots','on_target','corners','key_passes','saves','fouls','fouled','team_distance','attendance',
  ...Object.keys(passing),...Object.keys(defending)];
const playerMeasures: Record<string, readonly Measure[]> = {
  ...Object.fromEntries(playerPerGame.map(key => [key, ['per-game','per90','total'] as const])),
  goals:['total','per90'], assists:['total','per90'], combined:['total','per90'], key_passes:['total','per-game','per90'],
  xg:['total','per90'], xa:['total','per90'], xgi:['per90','total'], distance:['total','per90'], sprints:['total','per90'],
  line_break90:['per90','total'],
};
const teamMeasures: Record<string, readonly Measure[]> = {
  ...Object.fromEntries(teamPerGame.map(key => [key, ['per-game','total'] as const])),
  ...Object.fromEntries(['goals','conceded','big','big_created','big_missed','box','set_piece','set_conceded','penalties','pen_conceded']
    .map(key => [key, ['total','per-game'] as const])),
};
// Keep previously shared links on the corresponding metric and measure.
const legacyMetrics: Record<string, {metric: string; measure?: Measure}> = {
  total_shots:{metric:'shots', measure:'total'}, scoring:{metric:'goals', measure:'per-game'},
  against:{metric:'conceded', measure:'per-game'}, key_rate:{metric:'key_passes', measure:'per-game'},
  created:{metric:'key_passes', measure:'total'}, goals_per90:{metric:'goals', measure:'per90'},
  assists_per90:{metric:'assists', measure:'per90'}, xa_per90:{metric:'xa', measure:'per90'},
  xgi_per90:{metric:'xgi', measure:'per90'},
};
const units: Record<string,string> = {frequency:'Min / goal',xga:'xGA',xgd:'xGD',
  points_rate:'Pts / game',goals:'Goals',combined:'G + A',minutes:'Minutes', games:'Games', difference:'GD',
  xg:'xG',xa:'xA',yellow_cards:'Cards',red_cards:'Cards'};
const supplementSeason = '2025/26';
const playerSnapshotSeason = '2026/27';
const minimumRankingMinutes = 900;
const fixedPer90Metrics = new Set(['targeted','box90','actions90','recoveries90','final_third90','conceded90','claims90','sweeps90']);
const sofaScoreMetrics = new Set(['speed','distance','sprints','big_created','penalties','penalties_conceded','final_third90']);
const understatTeamMetrics = new Set(['set_piece','set_conceded','key_passes']);
const physicalUnits: Record<string,string> = {speed:'km/h',distance:'km',team_distance:'km',possession:'%',save_pct:'%'};
const fotmobPlayerStats: Record<string,string> = {save_pct:'_save_percentage', actions90:'defensive_contributions'};
const fotmobTeamStats: Record<string,string> = {
  final_third:'poss_won_att_3rd_team', penalties:'penalty_won_team', pen_conceded:'penalty_conceded_team',
  team_distance:'phys_tdc_team',
};
const clubAliases: Record<string,string> = { 'Newcastle United': 'newcastle', 'Wolverhampton Wanderers': 'wolves', 'West Bromwich Albion':'west_brom' };
const statsUrl = (season: string, group: string, metric: string) =>
  '/stats?' + new URLSearchParams({season, group, metric});

function statsFilterUrl(changes: Record<string, string>) {
  const params = new URLSearchParams(location.search);
  for (const [key,value] of Object.entries(changes)) params.set(key,value);
  return '/stats?' + params;
}

function convertMeasure(value: number, from: Measure, to: Measure | undefined, games: number, minutes = 0, isCount = true) {
  if (!to || from === to) return value;
  const total = from === 'per-game' ? (isCount ? Math.round(value * games) : value * games) : value;
  if (to === 'per-game') return total / games;
  if (to === 'per90') return total * 90 / minutes;
  return total;
}

function playerStat({stats}: Player, metric: string) {
  if (metric === 'xgi') return stats.xg + stats.xa;
  return stats[metric === 'shots' ? 'total_shots' : metric];
}

function MetricMenu({categories,metric,season,group}:{categories:Categories;metric:string;season:string;group:string}) {
  const [collapsed,setCollapsed] = useState(() => new URLSearchParams(location.search).getAll('collapsed'));
  const [dropdown,setDropdown] = useState('');
  const [mobile,setMobile] = useState(() => matchMedia('(max-width:660px)').matches);
  useEffect(() => {
    const media = matchMedia('(max-width:660px)');
    const resize = () => {setMobile(media.matches);setDropdown('');};
    const dismiss = (e:Event) => {
      if (e.target instanceof Element && !e.target.closest('.metric-menu')) setDropdown('');
    };
    media.addEventListener('change',resize);
    document.addEventListener('pointerdown',dismiss);
    return () => {media.removeEventListener('change',resize);document.removeEventListener('pointerdown',dismiss);};
  },[]);
  function metricHref(key:string) {
    const params = new URLSearchParams({season, group, metric:key});
    const position = new URLSearchParams(location.search).get('position');
    if (group === 'players' && position && positions.includes(position)) params.set('position',position);
    if (!mobile) collapsed.forEach(name => params.append('collapsed', name));
    return '/stats?' + params;
  }
  return <nav className="metric-menu"  aria-label={tr("Ranking metric")} onKeyDown={e => {
    if (e.key === 'Escape' && dropdown) {
      e.currentTarget.querySelector<HTMLButtonElement>('button[aria-expanded=true]')?.focus();
      setDropdown('');
    }
  }}>
    {Object.entries(categories).map(([name,groups]) => {
      const open = mobile ? dropdown === name : !collapsed.includes(name);
      return <div key={name} className={groups.some(item => Object.hasOwn(item.metrics,metric)) ? 'current-category' : ''}>
        <button type="button" aria-expanded={open} onClick={() => {
          if (mobile) setDropdown(open ? '' : name);
          else setCollapsed(open ? [...collapsed,name] : collapsed.filter(c => c!==name));
        }}>{tr(name)}<span aria-hidden="true">{open ? '−' : '＋'}</span></button>
        {open && <div className="metric-options">{groups.map(({heading,metrics}) =>
          <div className="metric-group" key={heading ?? name}>
            {heading && <p className="metric-group-heading">{tr(heading)}</p>}
            {Object.entries(metrics).map(([key,label]) =>
              <a key={key} aria-current={key === metric ? 'page' : undefined} href={metricHref(key)}>{tr(label)}</a>)}
          </div>)}</div>}
      </div>;
    })}
  </nav>;
}

function StatsFilter({label, selected, options}: {
  label: string; selected: string | undefined;
  options: {value: string; label: string; href: string}[];
}) {
  return <div className="stats-filter-row" role="group" aria-label={tr(label)}>
    <span className="stats-filter-label">{tr(label)}</span>
    <div className={label === 'Measure' ? 'stats-filter-options stats-measure-options' : 'stats-filter-options'}>
      {options.map(option => <a key={option.value} href={option.href}
        aria-current={option.value === selected ? 'page' : undefined}>{tr(option.label)}</a>)}
    </div>
  </div>;
}

async function readArchive<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, {signal});
  if (!response.ok) throw Error('Archive unavailable');
  return response.json();
}

export function StatsPage() {
  const [archive, setArchive] = useState<Archives | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const query = new URLSearchParams(location.search);
    const showTeams = query.get('group') === 'teams';
    if (showTeams && query.get('metric') === 'wins') {
      const params = new URLSearchParams();
      const season = query.get('season');
      const venue = query.get('venue');
      if (season) params.set('season', season);
      if (venue === 'home' || venue === 'away') params.set('venue', venue);
      location.replace(params.size ? '/table?' + params : '/table');
      return;
    }
    const controller = new AbortController();
    Promise.all([
      readArchive<Archives['teams']>('/season-tables.json', controller.signal),
      readArchive<Archives['players']>('/player-leaders.json', controller.signal),
      readArchive<Archives['xg']>('/team-xg.json', controller.signal),
    ]).then(async ([teams, players, xg]) => {
      const seasons = Object.keys(teams).sort().reverse();
      const latestPlayers = seasons.find(key => key === playerSnapshotSeason || Object.hasOwn(players, key))!;
      const season = seasons.find(key => key === query.get('season')) ?? (showTeams ? seasons[0] : latestPlayers);
      const [supplement, leaderboards, playerSnapshot] = await Promise.all([
        season === supplementSeason ? readArchive<Supplement>('/stats-2025-26.json', controller.signal) : undefined,
        season === supplementSeason ? import('../stats-2025-26.json').then(module => module.default) : undefined,
        season === playerSnapshotSeason && !showTeams
          ? readArchive<PlayerSnapshot>('/player-stats-2026-27.json', controller.signal) : undefined,
      ]);
      if (!controller.signal.aborted) setArchive({season, latestPlayers, teams, players, xg, supplement, leaderboards, playerSnapshot});
    })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, []);
  if (!archive) return <p role="status">{failed ? tr('Season statistics could not be loaded.') : tr('Loading statistics…')}</p>;
  const query = new URLSearchParams(location.search);
  const teams = query.get('group') === 'teams';
  const group = teams ? 'teams' : 'players';
  const seasons = Object.keys(archive.teams).sort().reverse();
  const {season, latestPlayers, supplement, leaderboards, playerSnapshot} = archive;
  const data = archive.teams[season];
  const categories = teams ? teamMetrics : playerMetrics;
  const metrics = Object.values(categories).flatMap(groups => groups.flatMap(group => Object.entries(group.metrics)));
  const requestedMetric = query.get('metric') ?? '';
  const legacy = legacyMetrics[requestedMetric];
  const [metric, title] = metrics.find(([key]) => key === (legacy?.metric ?? requestedMetric)) ?? metrics[0];
  const keeperMetric = !teams && playerMetrics.Goalkeeping.some(group => Object.hasOwn(group.metrics, metric));
  const measures = (teams ? teamMeasures : playerMeasures)[metric];
  const basis = measures?.find(option => option === query.get('basis'))
    ?? measures?.find(option => option === legacy?.measure)
    ?? measures?.[0];
  const per90 = basis === 'per90';
  const showMinutes = !teams && (per90 || fixedPer90Metrics.has(metric));
  const position = positions.find(p => p === query.get('position')) ?? 'All';
  const seasonPlayers = playerSnapshot?.players ?? archive.players[season];
  const originalPlayers = seasonPlayers ?? [];
  const supplementalPlayers = !teams && !originalPlayers.some(p => Number.isFinite(playerStat(p,metric)))
    && supplement?.players.some(p => Number.isFinite(playerStat(p,metric)));
  const supplementMetric = teams && metric === 'key_passes' ? 'key_rate' : metric;
  const supplementalTeams = teams && Object.values(supplement?.teams ?? {}).some(stats => Number.isFinite(stats[supplementMetric]));
  const playerRows = supplementalPlayers && supplement ? supplement.players : originalPlayers;
  const sofaScore = supplementalPlayers && sofaScoreMetrics.has(metric);
  const understat = supplementalTeams && understatTeamMetrics.has(metric);
  const fotmob = leaderboards?.fotmob;
  const fotmobPlayers = teams ? undefined : fotmob?.players[metric];
  const fotmobTeamMetric = teams && fotmob && Object.values(fotmob.teams).some(stats => Number.isFinite(stats[metric]));
  const fotmobRoute = teams ? fotmobTeamStats[metric] : fotmobPlayerStats[metric];
  const bigChancesCreated = teams && metric === 'big_created' ? leaderboards?.statmuse : undefined;
  const teamXg = Object.fromEntries(Object.entries(archive.xg[season] ?? {}).map(([club, stats]) =>
    [clubAliases[club] ?? club.toLowerCase().replaceAll(' ','_'),stats]));
  const lineBreak = !teams && metric === 'line_break90';
  const attendance = teams && metric === 'attendance';
  const valuation = teams && metric === 'squad_value';
  const teamDistance = teams && metric === 'team_distance';
  const clubStats = leaderboards?.clubs ?? {};
  const continuousMetric = ['distance','team_distance','xg','xa','xgi'].includes(metric);
  const eligiblePosition = (player: {position: string}) =>
    keeperMetric ? player.position === 'Keepers' : position === 'All' || player.position === position;
  const playerCandidates = teams ? [] : playerRows.filter(eligiblePosition);
  const playerMinutes = (player: Player) => sofaScore ? player.stats.trackingMinutes : player.stats.minutes;
  const rows: RankedRow[] = teams ? Object.entries(data.clubs).flatMap(([id,c]) => {
    const games = c.won + c.drawn + c.lost;
    if (!games || (metric === 'shots' && c.shot_games !== games)) return [];
    const values: Record<string,number> = {...fotmob?.teams[id],...supplement?.teams[id],...c.extra,...teamXg[id],points_rate:(3*c.won+c.drawn)/games, clean_sheets:c.clean_sheets, goals:c.gf, conceded:c.ga, difference:c.gf-c.ga,
      shots:c.shots};
    if (bigChancesCreated) values.big_created = bigChancesCreated[id];
    const extra = clubStats[id];
    if (extra) {
      values.attendance = extra.attendance;
      values.squad_value = extra.squad_value;
    }
    const value = values[supplementMetric];
    if (!Number.isFinite(value)) return [];
    const appearances = attendance ? extra.homeGames : games;
    const from = teamPerGame.includes(metric) && metric !== 'shots' && !attendance ? 'per-game' : 'total';
    return [{name:c.name,club:id,games:appearances,value:convertMeasure(value,from,basis,appearances,0,!continuousMetric)}];
  }) : lineBreak ? (leaderboards?.players ?? [])
    .filter(eligiblePosition)
    .map(p => ({...p, value:basis === 'total' ? p.total : p.per90}))
    : fotmobPlayers ? fotmobPlayers.filter(eligiblePosition)
    : playerCandidates.flatMap(p => {
    const {games} = p.stats;
    const minutes = playerMinutes(p);
    const stat = playerStat(p,metric);
    if (!Number.isFinite(stat) || per90 && !(minutes >= minimumRankingMinutes)) return [];
    const from = playerPerGame.includes(metric) && metric !== 'shots' ? 'per-game' : 'total';
    const value = convertMeasure(stat,from,basis,games,minutes,!continuousMetric);
    return [{name:p.name, games, value, minutes, club:clubAliases[p.club] ?? p.club.toLowerCase().replaceAll(' ','_')}];
  });
  const ascending = ['frequency','xga','conceded90'].includes(metric);
  rows.sort((a,b) => (ascending ? a.value - b.value : b.value - a.value) || a.name.localeCompare(b.name));
  const ranked = teams ? rows : rows.filter((r,i) => i < 10 || r.value === rows[9].value);
  const unit = units[metric] ?? title;
  const valueLabel = attendance ? (basis === 'total' ? 'Total home attendance' : 'Average home attendance')
    : teamDistance ? (basis === 'total' ? 'Total distance' : 'Distance per match')
    : basis === 'per-game' ? unit + ' / game'
    : per90 ? unit + ' / 90' : unit;
  const appearancesLabel = attendance ? 'Home matches' : 'Matches played';
  const unitSuffix = physicalUnits[metric] ? ' (' + physicalUnits[metric] + ')' : '';
  const compactValueLabel = showMinutes ? 'Per 90'
    : basis === 'per-game' || metric === 'final_third' || metric === 'points_rate' ? 'Per match'
    : basis === 'total' ? 'Season total' : valueLabel;
  const missingSource = ['speed','distance','sprints','team_distance'].includes(metric) ? 'Player tracking data'
    : ['possession','passes','long_balls','crosses','key_passes'].includes(metric) ? 'Passing and possession data'
    : ['saves','blocks','interceptions','clearances','tackles'].includes(metric) ? 'Defensive event data'
    : 'Match event data';
  const fraction = per90 || basis === 'per-game' || continuousMetric || title.endsWith('per 90') ||
    ['frequency','points_rate','xga','xgd','final_third','speed','possession','prevented','xgot','save_pct'].includes(metric);
  const minutesBlocked = !rows.length && !lineBreak && !fotmobPlayers && (per90 || metric === 'frequency')
    && playerCandidates.some(player => {
      const minutes = playerMinutes(player);
      const hasSeasonData = metric === 'frequency' ? player.stats.goals > 0 : Number.isFinite(playerStat(player,metric));
      return hasSeasonData && minutes >= 0 && minutes < minimumRankingMinutes;
    });
  const allPositionsRecorded = !teams && !keeperMetric && position === 'Unknown' && originalPlayers.length > 0
    && originalPlayers.every(player => player.position !== 'Unknown');
  const hasPlayerMetric = (lineBreak && leaderboards) || fotmobPlayers
    || (!teams && playerRows.some(player => Number.isFinite(playerStat(player,metric))));
  const totalLink = minutesBlocked && (measures?.includes('total') || metric === 'frequency')
    ? statsFilterUrl({season, group, metric:metric === 'frequency' ? 'goals' : metric, basis:'total'})
    : undefined;
  const measureText: Record<Measure,string> = {
    'per-game': attendance ? 'Per home match' : teamDistance ? 'Per match' : 'Per game',
    per90: 'Per 90 minutes', total: 'Season total',
  };
  let rank = 0;
  return <section className="public-scorebook standings-page stats-page">
    <p className="league-label">{tr("Premier League")}</p><h1 className="scorebook-title">{tr("League statistics")}</h1>
    <div className="season-bar"><label>{tr("Season")} <select value={season} onChange={e => location.assign(statsFilterUrl({season:e.target.value}))}>
      {seasons.map(s => <option key={s}>{s}</option>)}</select></label>
      <nav aria-label={tr("Statistics category")}>{['players','teams'].map(g =>
        <a key={g} aria-current={group === g ? 'page' : undefined} href={statsUrl(season,g,'goals')}>{g === 'teams' ? tr('Teams') : tr('Players')}</a>)}</nav></div>
    <div className="stats-layout"><MetricMenu categories={categories} metric={metric} season={season} group={group}/>
    <section><h2>{tr(title)}</h2>
      {playerSnapshot && <p className="club-dateline">{tr('Player stats through')} <time dateTime={playerSnapshot.through}>
        {new Date(playerSnapshot.through+'T00:00:00Z').toLocaleDateString(locale(),{timeZone:'UTC',day:'numeric',month:'short',year:'numeric'})}
      </time> · <a href="https://github.com/olbauday/FPL-Core-Insights">FPL-Core-Insights</a></p>}
      {(measures || !teams && !keeperMetric) && <div className="stats-filters">
        {measures && <StatsFilter label="Measure" selected={basis} options={measures.map(value => ({
          value, label:measureText[value], href:statsFilterUrl({metric,basis:value}),
        }))}/>}
        {!teams && !keeperMetric && <StatsFilter label="Position" selected={position} options={positions.map(value => ({
          value, label:value, href:statsFilterUrl({position:value}),
        }))}/>}
      </div>}
      {ranked.length ? <>
      <div className="table-region"><table className={teams ? 'team-ranking' : showMinutes ? 'player-ranking player-ranking-per90' : 'player-ranking'} aria-label={tr(title)}>
      <thead><tr>
        <th scope="col">{tr("Rank")}</th>{!teams && <th scope="col">{tr("Player")}</th>}
        <th scope="col" className="club-column">{tr("Club")}</th>
        {showMinutes && <th scope="col" className="ranking-minutes" aria-label={tr('Minutes played')}>
          <span className="ranking-label-wide">{tr('Minutes played')}</span>
          <span className="ranking-label-compact">{tr('Minutes')}</span>
        </th>}
        <th scope="col" className={attendance && basis === 'total' ? 'ranking-value ranking-value-wide' : 'ranking-value'} aria-label={tr(valueLabel) + unitSuffix}>
          <span className="ranking-label-wide">{tr(valueLabel)}{unitSuffix}</span>
          <span className="ranking-label-compact">{tr(compactValueLabel)}{unitSuffix}</span>
        </th>
        {teams && !valuation && <th scope="col" className="ranking-appearances" aria-label={tr(appearancesLabel)} title={tr(appearancesLabel)}>
          <span className="ranking-label-wide">{tr(appearancesLabel)}</span>
          <span className="ranking-label-compact">{tr('P')}</span>
        </th>}
      </tr></thead>
      <tbody>{ranked.map((r,i) => {
        if (!i || r.value !== ranked[i-1].value) rank = i+1;
        const name = data.clubs[r.club].name;
        const clubLink = <a href={tableUrl(season,r.club)} aria-label={clubName(name)}>
          <img src={crestUrl(r.club)} alt=""/>
          <span className="ranking-label-wide">{clubName(name)}</span>
          <span className="ranking-label-compact">{shortClubName(r.club, name)}</span>
        </a>;
        return <tr key={r.name + r.club}><td>{rank}</td>{!teams && <th scope="row">{playerName(r.name)}<span className="mobile-club">{clubLink}</span></th>}
          <td className="club-column">{clubLink}</td>
          {showMinutes && <td className="ranking-minutes">{r.minutes?.toLocaleString(locale()) ?? '—'}</td>}
          <td className="ranking-value"><strong>{
            valuation ? new Intl.NumberFormat(locale(), {style:'currency', currency:'EUR', notation:'compact', maximumFractionDigits:2}).format(r.value)
            : attendance ? Math.round(r.value).toLocaleString(locale()) : fraction ? r.value.toFixed(2) : r.value}</strong></td>
          {teams && !valuation && <td className="ranking-appearances">{r.games}</td>}</tr>;
      })}</tbody></table></div>
      <p className="club-dateline">{lineBreak ? <a href="https://www.fotmob.com/leagues/47/stats/season/27110/players/lbp_total/premier-league">FotMob · {tr('Season leaderboard')}</a>
        : attendance ? <a href="https://github.com/dcaribou/transfermarkt-datasets">Transfermarkt · {tr(basis === 'total' ? 'Reported attendance across home matches' : 'Reported attendance per home match')}</a>
        : valuation && leaderboards ? <a href={'https://www.transfermarkt.com/premier-league/marktwerteverein/wettbewerb/GB1/stichtag/'+leaderboards.date+'/plus/1'}>Transfermarkt · {tr('Estimated squad value')} · {new Date(leaderboards.date+'T00:00:00Z').toLocaleDateString(locale(),{day:'numeric',month:'short',year:'numeric',timeZone:'UTC'})}</a>
        : bigChancesCreated ? <a href="https://www.statmuse.com/fc/ask/teams-with-the-most-big-chances-created-in-premier-league-2025-26">StatMuse · {tr('Season leaderboard')}</a>
        : fotmobRoute && (fotmobPlayers || fotmobTeamMetric)
          ? <a href={'https://www.fotmob.com/leagues/47/stats/season/27110/' + group + '/' + fotmobRoute + '/premier-league'}>FotMob · {tr('Season leaderboard')}</a>
        : supplementalPlayers || supplementalTeams ? <>
          {tr('2025/26 season data')} · {understat
            ? <a href="https://www.xgtables.io/understat-data/">Understat · xGTables</a>
            : sofaScore ? <a href="https://github.com/m-mahadi/top5-football-dataset">SofaScore · top5-football-dataset</a>
            : <a href="https://github.com/olbauday/FPL-Core-Insights">FPL-Core-Insights</a>}
          {' · '}{rows.length} {tr(teams ? 'Teams' : 'Players')} · {tr(sofaScore ? 'Players with matched season records' : 'Complete records only')}
          {understat && metric !== 'key_passes' && tr(' Includes corners and free kicks. Excludes penalties and own goals.')}
        </> : teams ? tr('Results through ') + new Date(data.through+'T00:00:00Z').toLocaleDateString(locale(),{timeZone:'UTC',day:'numeric',month:'short',year:'numeric'}) :
        playerSnapshot ? <>{tr('Top ten, including ties. Current club.')} · {rows.length} {tr('Players')} · {tr('Complete records only')}</> :
        <>{tr("Top ten, including ties. Club at last appearance.")} <a href="https://www.xgtables.io/understat-data/">{tr("Understat season data via xGTables")}</a></>}
        {metric === 'keeper_clean' && tr(' Uses the Fantasy Premier League clean sheet definition.')}
        {showMinutes && !lineBreak && !fotmobPlayers && tr(' Minimum 900 minutes played. Season total × 90 ÷ minutes played.')}
        {teamDistance && basis === 'total' && tr(' Estimated season total · Average distance per match × matches played.')}
        {metric === 'key_passes' && tr(' Counts passes leading directly to a teammate’s shot, including assists.')}
        {metric === 'frequency' && tr(' Minutes played divided by goals. Minimum 900 minutes and one goal.')}
        {metric === 'points_rate' && tr(' Points earned on the pitch per completed match (3 for a win, 1 for a draw), before deductions.')}
        {metric === 'clean_sheets' && tr(' Completed matches in which the team conceded no goals.')}
        {metric === 'shots' && basis === 'per-game' && (teams ? tr(' Total shots divided by matches played.') : tr(' Total shots divided by player appearances.'))}</p>
      </> : <div className="panel"><p>{!teams && !seasonPlayers ? tr('Player statistics are unavailable for this season.') :
          language !== 'en' ? tr('No ranking available for this selection.') : 'No ranking available for ' + title.toLowerCase() + ' with these filters.'}</p>
        {(teams || seasonPlayers) && <p>{allPositionsRecorded
          ? tr('All players in this season’s archive have a recorded position.')
          : minutesBlocked ? tr('Players need at least 900 minutes to qualify. None of the players with data for this selection reached that minimum.')
          : attendance || valuation ? tr('Club information for this metric is unavailable in this season archive.')
          : hasPlayerMetric ? tr('No players in this position meet the ranking criteria.')
          : language !== 'en' ? tr('This season has no data for this metric.') : missingSource + ' for this metric is not available in the selected season archive.'}</p>}
        {totalLink && <a className="button button-secondary stats-empty-action" href={totalLink}>
          {tr(metric === 'frequency' ? 'View season goal totals' : 'View season total')}
        </a>}
        {!teams && !seasonPlayers && <a href={statsUrl(latestPlayers,group,metric)}>{tr("View")} {latestPlayers} {tr("player rankings →")}</a>}</div>}</section></div>
  </section>;
}
