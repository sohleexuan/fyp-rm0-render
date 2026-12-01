import { useState, useEffect } from 'react'
import { parsePublicPrediction, PUBLIC_TASKS, PUBLIC_TASK_NAMES } from '../api/public-predictions'
import type { PublicPrediction, PublicTaskName } from '../api/public-predictions'
import { PublicExplanationPanel } from '../pages/PublicPredictionsPage'
import { localKickoff } from '../api/upcoming'

const percent = (n: number) => (n * 100).toFixed(2) + '%'
const labels: Record<string, string> = {
  H: 'Home',
  D: 'Draw',
  A: 'Away',
  Over: 'Over 2.5',
  Under: 'Under 2.5',
  over: 'Over 2.5',
  under: 'Under 2.5',
}
export function MatchPrediction({
  mid,
  kickoff,
  season,
}: {
  mid: number
  kickoff: string | null
  season: string
}) {
  const key = mid + ' ' + kickoff + ' ' + season
  const [result, setResult] = useState<{ key: string; data: PublicPrediction | null; error?: boolean }>()
  const [retry, setRetry] = useState(0),
    [task, setTask] = useState<PublicTaskName>('wdl')
  useEffect(() => {
    const ctl = new AbortController()
    if (!kickoff) return
    async function load() {
      try {
        const base = import.meta.env.VITE_API_BASE_URL ?? ''
        const res = await fetch(
          base + '/api/v1/saved-predictions/by-fixture/' + mid + '?kickoff=' + encodeURIComponent(kickoff!),
          { signal: ctl.signal, credentials: 'omit', cache: 'no-store' },
        )
        if (!res.ok) throw new Error()
        const body = await res.json(),
          data = body === null ? null : parsePublicPrediction(body, body.record_id)
        if (
          data &&
          (data.fixture.provider_match_id !== mid ||
            data.fixture.season_label !== season ||
            Date.parse(data.fixture.kickoff_at_utc) !== Date.parse(kickoff!) ||
            Date.parse(data.saved_at_utc) >= Date.parse(kickoff!))
        )
          throw new Error()
        if (!ctl.signal.aborted) setResult({ key, data })
      } catch {
        if (!ctl.signal.aborted) setResult({ key, data: null, error: true })
      }
    }
    void load()
    return () => ctl.abort()
  }, [key, mid, kickoff, season, retry])
  const r = result?.key === key ? result : null,
    data = r?.data
  return (
    <section className="panel" aria-label="Match prediction">
      <h3>Match prediction</h3>
      {!kickoff ? (
        <p>Awaiting a confirmed kickoff.</p>
      ) : !r ? (
        <p role="status">Checking for a saved prediction…</p>
      ) : r.error ? (
        <p role="alert">
          The saved prediction could not be checked.{' '}
          <button
            onClick={() => {
              setResult(undefined)
              setRetry((n) => n + 1)
            }}
          >
            Try again
          </button>
        </p>
      ) : !data ? (
        <p role="status">No prediction is available for general viewing for this kickoff.</p>
      ) : (
        <>
          <p>
            <strong>Saved development preview</strong> · Generated{' '}
            <time dateTime={data.generated_at_utc}>{localKickoff(data.generated_at_utc)}</time>
          </p>
          <div className="market-grid">
            {PUBLIC_TASKS.map((t) => {
              const o = data.tasks[t].output
              return (
                <section key={t}>
                  <h4>
                    {
                      {
                        wdl: 'Match result',
                        ou: 'Total goals · 2.5',
                        goals: 'Expected goals and scorelines',
                      }[t]
                    }
                  </h4>
                  {!o ? (
                    <p>Unavailable</p>
                  ) : 'probabilities' in o ? (
                    <dl>
                      {o.labels.map((l, i) => (
                        <div key={l}>
                          <dt>{labels[l] ?? l}</dt>
                          <dd>{percent(o.probabilities[i])}</dd>
                        </div>
                      ))}
                    </dl>
                  ) : (
                    <>
                      <p>
                        {data.fixture.home_team.name} <b>{o.expected_home_goals.toFixed(2)}</b>
                        <br />
                        {data.fixture.away_team.name} <b>{o.expected_away_goals.toFixed(2)}</b>
                      </p>
                      <ol>
                        {o.top_scorelines.map((s) => (
                          <li key={s.home_goals + '-' + s.away_goals}>
                            {s.home_goals}–{s.away_goals} · {percent(s.probability)}
                          </li>
                        ))}
                      </ol>
                    </>
                  )}
                </section>
              )
            })}
          </div>
          <details>
            <summary>Saved SHAP explanations</summary>
            <label>
              Market{' '}
              <select value={task} onChange={(e) => setTask(e.target.value as PublicTaskName)}>
                {PUBLIC_TASKS.map((t) => (
                  <option key={t} value={t}>
                    {PUBLIC_TASK_NAMES[t]}
                  </option>
                ))}
              </select>
            </label>
            <PublicExplanationPanel key={data.record_id + task} record={data} task={task} />
          </details>
        </>
      )}
    </section>
  )
}
