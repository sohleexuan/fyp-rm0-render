import { useEffect, useState } from 'react'
export type Person = { id: string; name: string; number: string | number | null; position: string | null }
export type Side = { formation: string | null; starters: Person[]; bench: Person[] | null }
export type Sheets = {
  state: 'pending' | 'predicted' | 'confirmed'
  source: string
  home?: Side
  away?: Side
}
export const seasonLabel = (y: number) => y + '/' + String(y + 1).slice(-2)
export function useLeague<T>(path: string | null) {
  const [entry, setEntry] = useState<{ path: string; value: T | null; error: boolean }>(),
    [rev, setRev] = useState(0)
  useEffect(() => {
    if (!path) return
    const ctrl = new AbortController()
    const base = import.meta.env.VITE_API_BASE_URL ?? ''
    void fetch(base + '/api/v1/premier-league/' + path, { credentials: 'omit', signal: ctrl.signal })
      .then(async (r) => {
        if (!r.ok) throw new Error()
        const value: T = await r.json()
        if (!ctrl.signal.aborted) setEntry({ path, value, error: false })
      })
      .catch(() => {
        if (!ctrl.signal.aborted) setEntry({ path, value: null, error: true })
      })
    return () => ctrl.abort()
  }, [path, rev])
  const current = entry?.path === path ? entry : null
  return {
    data: current?.value,
    error: current?.error,
    reload: () => {
      setEntry(undefined)
      setRev((n) => n + 1)
    },
  }
}
