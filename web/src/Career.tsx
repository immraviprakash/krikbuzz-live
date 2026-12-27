import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { ArrowRight, Check, ChevronDown, Crosshair, Flame, Medal, Minus, Trophy, X } from 'lucide-react'
import { useAccount } from './Account'
import { api, base, useStatus } from './live'
import { clubs, type Team } from './cricket'
import { Emblem } from './Emblem'

type Totals = { points: number; correct: number; total: number }
type Overview = Totals & { matches: number; bestStreak: number; recent: number[] }
type Prediction = {
  innings: number; over: number; bucket: string; status: string
  actual: number | null; points: number | null
}
type CompletedMatch = Totals & {
  number: number; completedAt: string | null; first: string; second: string; picks: Prediction[]
}
type HistoryPage = { matches: CompletedMatch[]; next: number | null }

const stamp = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric',
  hour: 'numeric', minute: '2-digit', hour12: true,
})
const accuracy = (r?: Totals) => r?.total ? Math.round(r.correct / r.total * 100) + '%' : '—'
const outcome = (points: number) => points === 10 ? 'Correct' : points === 3 ? 'Adjacent' : 'Incorrect'

function Form({ points }: { points: number[] }) {
  return <div className="recent-form">
    <span>Recent form</span>
    {!points.length ? <small>Awaiting your first result</small> :
      <ol aria-label="Latest results, newest first">
        {points.map((score, index) => {
          const Icon = score === 10 ? Check : score === 3 ? Minus : X
          const label = outcome(score) + ' · ' + score + ' points'
          return <li key={index}>
            <span className="form-result" tabIndex={0} role="img" aria-label={label} data-score={score}>
              <Icon aria-hidden size={16} strokeWidth={2.7} />
              <span className="form-tip" aria-hidden>{label}</span>
            </span>
          </li>
        })}
      </ol>}
  </div>
}

export function Career({ revision }: { revision: string }) {
  const token = useAccount().session!.token
  const [data, set] = useState<Overview>()
  const [failed, fail] = useState(false)
  const [retry, request] = useState(0)
  useEffect(() => {
    if (!revision) return
    const controller = new AbortController()
    const { signal } = controller
    api<Overview>(base + '/career', undefined, token, signal)
      .then(value => { if (!signal.aborted) { set(value); fail(false) } })
      .catch(() => { if (!signal.aborted) fail(true) })
    return () => controller.abort()
  }, [token, revision, retry])

  return <section className="panel career" aria-labelledby="career-title">
    <h2 id="career-title">Career overview</h2>
    {failed ? <p role="alert">Career statistics unavailable. <button className="link" onClick={() => request(n => n + 1)}>Retry</button></p> :
      !data ? <p role="status">Loading career…</p> : <>
        <dl className="career-grid">
          <div><dt><Trophy />Matches played</dt><dd>{data.matches}</dd></div>
          <div><dt><Medal />Total points</dt><dd>{data.points}</dd></div>
          <div><dt><Crosshair />Correct picks</dt><dd>{data.correct}<span>/{data.total}</span></dd></div>
          <div><dt><Flame />Best streak</dt><dd>{data.bestStreak}</dd></div>
        </dl>
        <div className="career-footer">
          <div className="career-accuracy">
            <span>Overall accuracy</span><b>{accuracy(data)}</b>
            {data.total ? <meter aria-label="Overall accuracy" value={data.correct} max={data.total} /> :
              <div className="empty-track" />}
          </div>
          <Form points={data.recent} />
        </div>
      </>}
  </section>
}

function PredictLink({ active = false }: { active?: boolean }) {
  return <Link className="link profile-predict" to="/predictions">
    {active ? 'My predictions' : 'Predict an over'} <ArrowRight size={16} aria-hidden />
  </Link>
}

export function LiveCard({ cycle, finished, teams, rank, picks, error }: {
  cycle: number; finished: boolean; teams: Team[]; rank?: Totals & { rank: number }
  picks?: Prediction[]; error: string
}) {
  const live = useStatus() === 'Live simulation'
  const eligible = picks?.filter(p => p.status === 'settled') ?? []
  const broken = eligible.findIndex(p => p.points !== 10)
  const pending = picks?.filter(p => p.status === 'pending').length ?? 0
  return <section className="panel personal-live" aria-labelledby="personal-live-title">
    <div className="personal-heading">
      <h2 id="personal-live-title">Current match</h2>
      <span className="profile-status" data-live={live && !finished}>
        {finished ? 'Completed' : live ? 'Live' : 'Reconnecting'}
      </span>
    </div>
    {finished ? <p className="muted">Match #{cycle} has finished. Waiting for the next match.</p> : <>
      <div className="profile-sides">
        <span><Emblem team={teams[0]} />{clubs[teams[0]].name}</span>
        <small>vs</small>
        <span><Emblem team={teams[1]} />{clubs[teams[1]].name}</span>
      </div>
      {error ? <p role="alert">{error}</p> : !picks ? <p role="status">Loading match stats…</p> :
        !picks.length ? <div className="profile-bottom"><span>No predictions this match yet.</span><PredictLink /></div> :
          <>
            <dl className="live-numbers" aria-live="polite">
              <div><dt>Points</dt><dd>{rank?.points ?? 0}</dd></div>
              <div><dt>Rank</dt><dd>{rank ? '#' + rank.rank : '—'}</dd></div>
              <div><dt>Correct</dt><dd>{rank?.correct ?? 0}/{rank?.total ?? 0}</dd></div>
              <div><dt>Accuracy</dt><dd>{accuracy(rank)}</dd></div>
            </dl>
            <div className="profile-bottom">
              <span>Correct streak <b>{!eligible.length ? '—' : broken < 0 ? eligible.length : broken}</b>
                {pending > 0 && ' · ' + pending + ' pending'}</span>
              <PredictLink active />
            </div>
          </>}
    </>}
  </section>
}

function Breakdown({ match }: { match: CompletedMatch }) {
  return <div className="prediction-detail">
    {[match.first, match.second].map((side, index) => {
      const rows = match.picks.filter(p => p.innings === index + 1)
      if (!rows.length) return null
      return <table key={index}>
        <caption>Innings {index + 1} · {side}</caption>
        <thead><tr><th>Over</th><th>Pick</th><th>Actual</th><th>Result</th><th>Points</th></tr></thead>
        <tbody>{rows.map(p => {
          const score = p.status === 'settled' ? p.points : null
          const result = score !== null ? outcome(score) : p.status === 'void' ? 'Void' : 'Pending'
          return <tr key={p.over}>
            <th scope="row">{p.over}</th><td>{p.bucket.replace('-', '–')}</td>
            <td>{p.actual ?? '—'}</td>
            <td><span className="history-outcome" data-score={score}>{result}</span></td>
            <td>{score === null ? '—' : score ? '+' + score : '0'}</td>
          </tr>
        })}</tbody>
      </table>
    })}
  </div>
}

function HistoryRow({ match }: { match: CompletedMatch }) {
  return <details className="personal-game">
    <summary>
      <span className="game-name">
        <b>{match.first} vs {match.second}</b>
        <small>Match #{match.number}{match.completedAt &&
          <> · <time dateTime={match.completedAt}>{stamp.format(new Date(match.completedAt))} IST</time></>}
        </small>
      </span>
      <span className="game-totals">
        <span><b>{match.points}</b> Points</span>
        <span><b>{match.correct}/{match.total}</b> Correct</span>
        <span><b>{accuracy(match)}</b> Accuracy</span>
      </span>
      <ChevronDown size={18} aria-hidden />
    </summary>
    <Breakdown match={match} />
  </details>
}

export function MatchHistory({ through }: { through: number }) {
  const token = useAccount().session!.token
  const [page, set] = useState<HistoryPage>()
  const [failed, fail] = useState(false)
  const [loading, wait] = useState(true)
  const request = useRef<AbortController | null>(null)
  const lastCursor = useRef<number | undefined>(undefined)

  async function load(before?: number) {
    request.current?.abort()
    lastCursor.current = before
    const controller = request.current = new AbortController()
    wait(true)
    fail(false)
    try {
      const url = base + '/history' + (before ? '?before=' + before : '')
      const next = await api<HistoryPage>(url, undefined, token, controller.signal)
      if (controller.signal.aborted) return
      set(old => {
        if (!old) return next
        const items = before ? [...old.matches, ...next.matches] : [...next.matches, ...old.matches]
        // Preserve expanded rows on refresh. A long disconnect can skip a page.
        if (!before && next.next && !next.matches.some(m => m.number === old.matches[0]?.number)) return next
        return {
          matches: Array.from(new Map(items.map(m => [m.number, m])).values()),
          next: before || !old.matches.length ? next.next : old.next,
        }
      })
    } catch {
      if (!controller.signal.aborted) fail(true)
    } finally {
      if (!controller.signal.aborted) wait(false)
    }
  }
  useEffect(() => {
    void load()
    return () => request.current?.abort()
  }, [token, through])
  return <section className="panel personal-history" aria-labelledby="personal-history-title">
    <h2 id="personal-history-title">Match history</h2>
    {page?.matches.map(match => <HistoryRow key={match.number} match={match} />)}
    {failed ? <p role="alert">History unavailable. <button className="link" onClick={() => load(lastCursor.current)}>Retry</button></p> :
      loading ? <p role="status">Loading history…</p> :
      !page?.matches.length ? <div className="profile-bottom">
        <span>Your prediction history will appear here after your first completed match.</span><PredictLink />
      </div> : page.next !== null && <button className="load-games link" onClick={() => load(page.next!)}>
        Load more <ChevronDown size={16} aria-hidden />
      </button>}
  </section>
}
