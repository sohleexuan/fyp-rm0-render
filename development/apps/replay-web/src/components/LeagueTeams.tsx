import { useState } from 'react'
import { useLeague, seasonLabel } from '../api/league'
import type { Person, Sheets } from '../api/league'
function People({ players }: { players: Person[] }) {
  return (
    <ul className="squad-list">
      {players.map((p) => (
        <li key={p.id}>
          <span>{p.number ?? '—'}</span> <strong>{p.name}</strong> <small>{p.position ?? '—'}</small>
        </li>
      ))}
    </ul>
  )
}
export function TeamSquad({ club }: { club: number }) {
  const { data, error, reload } = useLeague<{
    club: string
    source: string
    season: number
    players: Person[]
  }>('teams/' + club + '/squad')
  return (
    <section className="panel">
      <h3>First-team squad</h3>
      {data ? (
        <>
          <p>
            {data.club} · {seasonLabel(data.season)} · {data.source}
          </p>
          <People players={data.players} />
        </>
      ) : error ? (
        <p>
          Squad unavailable. <button onClick={reload}>Try again</button>
        </p>
      ) : (
        <p>Loading squad…</p>
      )}
    </section>
  )
}
export function MatchLineups({
  year,
  home,
  away,
  kickoff,
}: {
  year: number
  home: number
  away: number
  kickoff: string | null
}) {
  const [open, setOpen] = useState(false)
  const path =
    open && kickoff
      ? year + '/lineups?home=' + home + '&away=' + away + '&kickoff=' + encodeURIComponent(kickoff)
      : null
  const { data, error, reload } = useLeague<Sheets>(path)
  return (
    <details className="panel" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Lineups</summary>
      {!kickoff ? (
        <p>首发尚未公布 · Awaiting kickoff confirmation.</p>
      ) : error ? (
        <p role="status">
          Lineup source unavailable. <button onClick={reload}>Try again</button>
        </p>
      ) : !data ? (
        <p>Checking team sheets…</p>
      ) : (
        <>
          {data.state === 'pending' ? (
            <p role="status">
              首发尚未公布 · Lineups have not been announced. <small>{data.source}</small>
            </p>
          ) : (
            <>
              <p>
                <b>
                  {data.state === 'confirmed' ? 'Confirmed lineups · 正式首发' : 'Predicted lineups · 预计'}
                </b>{' '}
                · {data.source}
              </p>
              <div className="lineup-grid">
                {(['home', 'away'] as const).map((s) => {
                  const side = data[s]
                  return (
                    side && (
                      <section key={s}>
                        <h4>
                          {s === 'home' ? 'Home' : 'Away'} · {side.formation ?? 'Formation unavailable'}
                        </h4>
                        <People players={side.starters} />
                        <h4>Substitutes</h4>
                        {side.bench ? <People players={side.bench} /> : <p>Bench not yet available.</p>}
                      </section>
                    )
                  )
                })}
              </div>
            </>
          )}
          <button onClick={reload}>Refresh lineups</button>
        </>
      )}
    </details>
  )
}
