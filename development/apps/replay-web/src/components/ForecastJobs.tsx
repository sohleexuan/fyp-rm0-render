import { useEffect, useState } from 'react'
type Report = {
  enabled: boolean
  checked: string | null
  issue: string | null
  items: { id: number; fixture: string; state: string; reason: string | null }[]
}
export function ForecastJobs() {
  const [report, setReport] = useState<Report | null>(null),
    [err, setErr] = useState(''),
    [version, bump] = useState(0)
  useEffect(() => {
    const ctl = new AbortController()
    const load = async () => {
      try {
        const r = await fetch('/api/v1/admin/forecast-jobs', { signal: ctl.signal, cache: 'no-store' })
        if (!r.ok) throw new Error()
        const value = await r.json()
        if (!Array.isArray(value.items)) throw new Error()
        if (!ctl.signal.aborted) {
          setReport(value)
          setErr('')
        }
      } catch {
        if (!ctl.signal.aborted) setErr('Could not read job status.')
      }
    }
    void load()
    const t = window.setInterval(() => void load(), 30000)
    return () => {
      ctl.abort()
      window.clearInterval(t)
    }
  }, [version])
  async function retry(id: number) {
    try {
      const r = await fetch('/api/v1/admin/forecast-jobs/' + id + '/retry', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-FYP-Admin': '1' },
        body: '{}',
      })
      if (!r.ok) throw new Error()
      bump((n) => n + 1)
    } catch {
      setErr('Could not retry this job.')
    }
  }
  return (
    <section>
      <h3>Scheduled forecasts</h3>
      {err && <p role="alert">{err}</p>}
      {report && (
        <>
          <p>
            {report.enabled
              ? 'Checking the next 72 hours'
              : 'Automatic generation is disabled in this runtime.'}{' '}
            {report.checked}
          </p>
          {report.issue && <p>{report.issue}</p>}
          <ul>
            {report.items.map((j) => (
              <li key={j.id}>
                {j.fixture} · {j.state} {j.reason}{' '}
                {report.enabled && ['review', 'failed', 'missing_inputs'].includes(j.state) && (
                  <button onClick={() => void retry(j.id)}>Retry</button>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}
