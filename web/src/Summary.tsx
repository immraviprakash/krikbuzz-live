import { useEffect, useState } from 'react'
import { api, base, useStatus } from './live'

type Summaries = {
  cycle: number
  summaries: Record<number, string>
  modes: Record<number, string>
  latest?: { cycle: number; text: string; mode: string }
}
function label(mode: string) {
  return mode === 'ai'
    ? 'AI assisted'
    : mode === 'pending'
      ? 'Verified facts · AI pending'
      : 'Verified facts'
}
export function Summary({
  cycle,
  innings,
  complete,
}: {
  cycle: number
  innings?: number
  complete: boolean
}) {
  const [data, set] = useState<Summaries>()
  const [failed, fail] = useState(false)
  const [retry, refresh] = useState(0)
  const online = useStatus() === 'Live simulation'
  useEffect(() => {
    if (!online) return
    let ctrl: AbortController
    async function sync() {
      ctrl?.abort()
      ctrl = new AbortController()
      const { signal } = ctrl
      try {
        const res = await api<Summaries>(
          base + '/summaries',
          undefined,
          undefined,
          AbortSignal.any([signal, AbortSignal.timeout(8000)]),
        )
        if (!signal.aborted && res.cycle === cycle) {
          set(res)
          fail(false)
        }
      } catch {
        if (!signal.aborted) fail(true)
      }
    }
    const events = ['live:summary', 'live:match_summary', 'live:sync']
    sync()
    events.forEach((e) => addEventListener(e, sync))
    return () => {
      ctrl.abort()
      events.forEach((e) => removeEventListener(e, sync))
    }
  }, [cycle, innings, complete, retry, online])
  const last = data?.latest
  const line = innings && data?.summaries[innings]
  return (
    <>
      {!online ? null : failed ? (
        <button className="link" onClick={() => refresh(retry + 1)}>
          Retry summaries
        </button>
      ) : (
        !data && <small role="status">Checking summaries…</small>
      )}
      {line && data && innings && (
        <section className="panel recap">
          <div className="row">
            <h2>Innings {innings} summary</h2>
            <small>{label(data.modes[innings])}</small>
          </div>
          <p>{line}</p>
        </section>
      )}
      {last && (
        <details className="panel recap">
          <summary>
            {last.cycle === cycle ? 'Match summary' : 'Previous match summary'} · Match {last.cycle}
          </summary>
          <p>{last.text}</p>
          <small>{label(last.mode)}</small>
        </details>
      )}
    </>
  )
}
