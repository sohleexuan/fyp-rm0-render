import { useState } from 'react'
import { useLeague, seasonLabel } from '../api/league'
import { localKickoff, utcLabel } from '../api/upcoming'
import { UpcomingPage } from './UpcomingPage'
import { TeamSquad, MatchLineups } from '../components/LeagueTeams'
import { MatchPrediction } from '../components/MatchPrediction'
import './league.css'
const tabs = ['Standings', 'Matches', 'Player statistics', 'Team stats'] as const
type Tab = (typeof tabs)[number]
type Metric = { name: string; key: string; seasons: number[] }
type Club = (id: number) => void
type Row = {
  id: number | string
  name: string
  clubs: number[]
  value: number | null
  rank: number | null
  covered: number
  games: number
  complete: boolean
}
type Match = {
  key: string
  id: number | null
  home: number
  away: number
  score: number[]
  week: number
  kickoff: string
}
function Status({ error, reload }: { error?: boolean; reload: () => void }) {
  return error ? (
    <p role="alert">
      Could not load these data. <button onClick={reload}>Try again</button>
    </p>
  ) : (
    <p role="status">Loading…</p>
  )
}
function Name({ id, name, open }: { id: number; name: string; open: Club }) {
  return (
    <button className="club-link" onClick={() => open(id)}>
      {name}
    </button>
  )
}
function Standings({ year, open }: { year: number; open: Club }) {
  type Standing = {
    id: number
    name: string
    rank: number
    games: number
    won: number
    draw: number
    lost: number
    gf: number
    ga: number
    points: number
  }
  const { data, ...state } = useLeague<{ rows: Standing[]; source: string; updated: string }>(
    year + '/standings',
  )
  if (!data) return <Status {...state} />
  return (
    <>
      <p className="source-note">
        {data.source} · Retrieved {utcLabel(data.updated)}
      </p>
      <div className="league-scroll">
        <table>
          <caption>Premier League standings · {seasonLabel(year)}</caption>
          <thead>
            <tr>
              {['Pos', 'Club', 'Played', 'W', 'D', 'L', 'GF', 'GA', 'GD', 'Pts'].map((v) => (
                <th key={v}>{v}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.rows.map((r) => (
              <tr key={r.id}>
                <td>{r.rank}</td>
                <th>
                  <Name id={r.id} name={r.name} open={open} />
                </th>
                {[r.games, r.won, r.draw, r.lost, r.gf, r.ga, r.gf - r.ga, r.points].map((v, i) => (
                  <td key={i}>{v}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
function Leaders({
  year,
  group,
  metrics,
  open,
}: {
  year: number
  group: 'players' | 'teams'
  metrics: Metric[]
  open: Club
}) {
  const [field, setField] = useState(group === 'players' ? 'assists' : 'goals')
  const { data, ...state } = useLeague<{
    rows: Row[]
    teams: Record<number, string>
    unit: string
    source: string
    updated: string
    finished: number
    total: boolean
  }>(year + '/rankings/' + group + '/' + field)
  return (
    <div className="league-columns">
      <aside className="metric-menu">
        <label className="mobile-metric">
          Metric
          <select aria-label="Metric" value={field} onChange={(e) => setField(e.target.value)}>
            {metrics.map((m) => (
              <option key={m.key} value={m.key} disabled={!m.seasons.includes(year)}>
                {m.name}
              </option>
            ))}
          </select>
        </label>
        <div className="desktop-metrics">
          {metrics.map((m) => (
            <button key={m.key} disabled={!m.seasons.includes(year)} aria-pressed={field === m.key} onClick={() => setField(m.key)}>
              {m.name}
            </button>
          ))}
        </div>
      </aside>
      <section aria-live="polite">
        <h3>{metrics.find((m) => m.key === field)?.name}</h3>
        {!data ? (
          <Status {...state} />
        ) : (
          <>
            <p className="source-note">
              {seasonLabel(year)} · {data.source} · Updated {utcLabel(data.updated)} · {data.finished}{' '}
              finished matches in archive
            </p>
            {!data.rows.length ? (
              <p>No verified values for this metric in this season.</p>
            ) : (
              <>
                {field === 'opponent_blocked_shots' && (
                  <p>Opponent shots recorded as blocked, counted for the defending team.</p>
                )}
                <p className="small">
                  {group === 'teams'
                    ? 'Per-game values use completed matches.'
                    : 'Per-game values use appearances.'}{' '}
                  Incomplete coverage is shown without a rank.
                </p>
                <div className="league-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>Rank</th>
                        <th>{group === 'teams' ? 'Club' : 'Player'}</th>
                        {group === 'players' && <th>Club</th>}
                        <th>{data.unit}</th>
                        <th>Coverage</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.rows.map((r) => (
                        <tr key={r.id}>
                          <td>{r.rank ?? '—'}</td>
                          <th>
                            {group === 'teams' ? (
                              <Name id={Number(r.id)} name={r.name} open={open} />
                            ) : (
                              r.name
                            )}
                          </th>
                          {group === 'players' && (
                            <td>
                              {r.clubs.map((c) => (
                                <Name key={c} id={c} name={data.teams[c]} open={open} />
                              ))}
                            </td>
                          )}
                          <td>{r.value === null ? '—' : Number(r.value.toFixed(2))}</td>
                          <td>
                            {data.total
                              ? 'Season total'
                              : r.covered + ' / ' + r.games + (r.complete ? '' : ' · partial')}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </>
        )}
      </section>
    </div>
  )
}
function Completed({ year, open }: { year: number; open: Club }) {
  const { data, ...state } = useLeague<{ matches: Match[]; teams: Record<number, string> }>(year + '/matches')
  const [key, setKey] = useState('')
  if (!data) return <Status {...state} />
  const m = data.matches.find((x) => x.key === key)
  return (
    <div className="completed">
      <label>
        Completed match{' '}
        <select aria-label="Completed match" value={key} onChange={(e) => setKey(e.target.value)}>
          <option value="">Select a match</option>
          {[...data.matches].reverse().map((x) => (
            <option key={x.key} value={x.key}>
              MW {x.week} · {data.teams[x.home]} {x.score.join('–')} {data.teams[x.away]}
            </option>
          ))}
        </select>
      </label>
      {m && (
        <section key={m.key}>
          <h3>
            <Name id={m.home} name={data.teams[m.home]} open={open} /> {m.score.join('–')}{' '}
            <Name id={m.away} name={data.teams[m.away]} open={open} />
          </h3>
          <p>Full time · {localKickoff(m.kickoff)}</p>
          {m.id ? (
            <MatchPrediction mid={m.id} kickoff={m.kickoff} season={seasonLabel(year)} />
          ) : (
            <p>No verified forecast fixture mapping is available.</p>
          )}
          <MatchLineups year={year} home={m.home} away={m.away} kickoff={m.kickoff} />
        </section>
      )}
    </div>
  )
}
function Matches({ year, current, open }: { year: number; current: boolean; open: Club }) {
  const [past, setPast] = useState(!current)
  return (
    <>
      {current && (
        <div className="league-tabs">
          <button aria-pressed={!past} onClick={() => setPast(false)}>
            Upcoming matches
          </button>
          <button aria-pressed={past} onClick={() => setPast(true)}>
            Completed matches
          </button>
        </div>
      )}
      {past ? <Completed year={year} open={open} /> : <UpcomingPage onClub={open} />}
    </>
  )
}
export function LeaguePage({ initial = 'Standings' }: { initial?: Tab }) {
  const { data, ...state } = useLeague<{
    seasons: number[]
    metrics: { players: Metric[]; teams: Metric[] }
  }>('seasons')
  const [tab, setTab] = useState<Tab>(initial),
    [chosen, setYear] = useState<number | null>(null),
    [club, setClub] = useState<number | null>(null)
  if (!data) return <Status {...state} />
  const year = chosen ?? data.seasons[0]
  return (
    <section className="league-panel">
      <div className="league-heading">
        <h2>Premier League</h2>
        <label>
          Season{' '}
          <select
            aria-label="Season"
            value={year}
            onChange={(e) => {
              setYear(Number(e.target.value))
              setClub(null)
            }}
          >
            {data.seasons.map((y) => (
              <option key={y} value={y}>
                {seasonLabel(y)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <nav className="league-tabs" aria-label="Premier League sections">
        {tabs.map((t) => (
          <button
            key={t}
            aria-pressed={t === tab}
            onClick={() => {
              setTab(t)
              setClub(null)
            }}
          >
            {t}
          </button>
        ))}
      </nav>
      {club !== null ? (
        <>
          <button className="club-link" onClick={() => setClub(null)}>
            ← Back to {tab}
          </button>
          <TeamSquad club={club} />
        </>
      ) : tab === 'Standings' ? (
        <Standings year={year} open={setClub} />
      ) : tab === 'Matches' ? (
        <Matches key={year} year={year} current={year === data.seasons[0]} open={setClub} />
      ) : (
        <Leaders
          key={tab}
          year={year}
          group={tab === 'Player statistics' ? 'players' : 'teams'}
          metrics={data.metrics[tab === 'Player statistics' ? 'players' : 'teams']}
          open={setClub}
        />
      )}
    </section>
  )
}
