import { Career, MatchHistory, LiveCard } from './Career'
import { Emblem } from './Emblem'
import { battingTeam, ballsBeforeTarget, currentCard, completed, recentTotals, clubs, teamOf, resultText } from './cricket'
import { OverSequence } from './Deliveries'
import { useRef, useState, useEffect, useContext, createContext, type ReactNode } from 'react'
import { Link } from 'react-router'
import { ArrowRight, CheckCircle2, LockKeyhole, Settings, Flame, Trophy, Target, Medal } from 'lucide-react'
import { api, base, refresh, useLive, useStatus, useWindowKey, ApiError } from './live'
import { useAccount, initials, RoleBadge } from './Account'

type Rank = {
  name: string
  id: number
  correct: number
  total: number
  points: number
  rank: number
}
type Pick = {
  innings: number
  over: number
  bucket: string
  actual: number | null
  points: number | null
  status: string
}
type Data = { owner?: number; cycle: number; picks?: Pick[]; leaderboard: Rank[] }
const Context = createContext<{
  data?: Data
  pick: string
  select: (p: string) => void
  error: string
  busy: boolean
  submit: (w: { innings: number; over: number }) => void
  issue: string
}>({ pick: '', select: () => {}, error: '', busy: false, submit: () => {}, issue: '' })
const choices = ['0-5', '6-10', '11+']
export function Competition({ cycle, children }: { cycle: number; children: ReactNode }) {
  const { session } = useAccount()
  const [data, save] = useState<Data>(),
    [error, fail] = useState(''),
    [choice, set] = useState(['', ''])
  const key = useWindowKey()
  const status = useStatus()
  const [issue, report] = useState('')
  const [busy, wait] = useState(false)
  const sending = useRef(false)
  const owner = session?.user.id
  const active = useRef(owner)
  active.current = owner
  const pick = choice[0] === key ? choice[1] : ''
  const token = session?.token
  useEffect(() => {
    if (!owner) {
      set(['', ''])
      report('')
    }
  }, [owner])
  // Keep an expiry notice for one window, including when login spans the lock.
  useEffect(() => report(''), [key])
  useEffect(() => {
    if (!choice[1]) return
    if (choice[0] !== key) {
      set(['', ''])
      const [, innings, over] = choice[0].split('/')
      if (!sending.current) report(`Innings ${innings}, over ${over} closed. Your selection was cleared.`)
    } else if (
      data?.owner === owner &&
      data?.picks?.some((p) => [data.cycle, p.innings, p.over].join('/') === key)
    ) {
      // A guest can choose a range before discovering a saved pick at login.
      set(['', ''])
    }
  }, [key, choice, data, owner])
  async function submit(w: { innings: number; over: number }) {
    if (!token || !pick || sending.current || status !== 'Live simulation') return
    sending.current = true
    wait(true)
    report('')
    try {
      await api(base + '/predictions', { ...w, cycle, bucket: pick }, token)
      if (active.current !== owner) return
      save((d) => {
        if (!d || d.owner !== owner || d.cycle !== cycle ||
          d.picks?.some((p) => p.innings === w.innings && p.over === w.over)) return d
        return {
          ...d,
          picks: [
            { ...w, bucket: pick, actual: null, points: null, status: 'pending' },
            ...(d.picks ?? []),
          ],
        }
      })
      set(['', ''])
    } catch (e) {
      if (active.current !== owner) return
      try {
        const d = await api<Data>(base + '/predictions', undefined, token)
        if (
          active.current === owner &&
          (d.cycle !== cycle || !d.picks?.some((p) => p.innings === w.innings && p.over === w.over))
        )
          report(e instanceof ApiError ? e.message : 'No pick saved. Try again.')
      } catch {
        if (active.current === owner)
          report('Could not verify the pick. Check history before retrying.')
      }
    } finally {
      refresh('rankings')
      wait(false)
      sending.current = false
    }
  }
  useEffect(() => {
    let abort: AbortController
    function read() {
      abort?.abort()
      abort = new AbortController()
      const { signal } = abort
      api<Data>(base + (token ? '/predictions' : '/leaderboard'), undefined, token, signal)
        .then((d) => {
          if (!signal.aborted) {
            save({ ...d, owner: session?.user.id })
            fail('')
          }
        })
        .catch(() => {
          if (!signal.aborted) fail('Standings unavailable')
        })
    }
    read()
    addEventListener('live:sync', read)
    addEventListener('live:rankings', read)
    return () => {
      abort.abort()
      removeEventListener('live:sync', read)
      removeEventListener('live:rankings', read)
    }
  }, [token, cycle])
  return (
    <Context.Provider
      value={{
        data: data?.cycle === cycle && data?.owner === session?.user.id ? data : undefined,
        pick,
        busy,
        submit,
        issue,
        select: (p) => {
          report('')
          set([key, p])
        },
        error,
      }}
    >
      {children}
    </Context.Provider>
  )
}
const label = (s: string) => s.replace('-', '–')
export function Predict() {
  const { match: m, status } = useLive(),
    { session, login } = useAccount()
  const { data, pick, select, busy, submit, issue, error } = useContext(Context)
  const w = m?.window
  const saved = data?.picks?.find((p) => p.innings === w?.innings && p.over === w.over)
  const team = m && w ? battingTeam(m, w.innings) : 'neutral'
  const left = m && ballsBeforeTarget(m)
  const live = status === 'Live simulation'
  return (
    <section className="predict" data-team={team}>
      <div className="row flex-wrap">
        <h2>{w ? 'Predict over ' + w.over : 'Predictions locked'}</h2>
        {w && <strong className="pick-state">{saved ? 'Submitted' : !live ? 'Paused' : 'Open'}</strong>}
      </div>
      {w ? (
        <>
          <div className="batting-target">
            <Emblem team={team} />{clubs[team].name} · Innings {w.innings}
          </div>
          {!saved && live && left != null && (
            <div className="pick-progress">
              <div aria-hidden="true">{Array.from({length:6}, (_, i) => <i key={i} className={i < left ? 'remaining' : ''} />)}</div>
              <small>{left ? left + (left === 1 ? ' legal ball left' : ' legal balls left') : 'Closes next delivery'}</small>
            </div>
          )}
          <div className="choices" role="group" aria-label={`Over runs for innings ${w.innings}, over ${w.over}`}>
            {choices.map((option) => (
              <button
                disabled={busy || !!saved || status !== 'Live simulation'}
                key={option}
                aria-pressed={(saved?.bucket || pick) === option}
                onClick={() => {
                  select(option)
                }}
              >
                {label(option)}
              </button>
            ))}
          </div>
          <small className="lock-note"><LockKeyhole size={14} />Locks on the first delivery, even a wide or no-ball.</small>
          {saved ? (
            <p role="status" className="accepted">
              <CheckCircle2 size={17} /> Accepted · {label(saved.bucket)} runs in innings{' '}
              {w.innings}, over {w.over}
            </p>
          ) : (
            <button
              disabled={
                busy || (!!session && (!pick || !data || !!error)) || status !== 'Live simulation'
              }
              className={session ? 'primary' : 'predict-login'}
              onClick={() => (session ? submit(w) : login())}
            >
              {busy ? 'Saving…' : !live ? 'Waiting for live play' : !session ? 'Log in to predict'
                : !pick ? 'Select a run range' : 'Predict ' + label(pick) + ' runs for Over ' + w.over}
              {!session && <ArrowRight size={16} aria-hidden="true" />}
            </button>
          )}
        </>
      ) : (
        <p>{m?.result ? resultText(m.result) : 'No over is open for predictions.'}</p>
      )}
      {issue && <p role="alert">{issue}</p>}
      {error && (
        <p role="alert">
          {error} ·{' '}
          <button className="link" onClick={() => refresh('rankings')}>
            Retry
          </button>
        </p>
      )}
    </section>
  )
}

function accuracy(r?: Rank) {
  return r?.total ? Math.round((r.correct * 100) / r.total) + '%' : '—'
}
function Stats() {
  const { session } = useAccount()
  const { data, error } = useContext(Context)
  const r = data?.leaderboard.find((x) => x.id === session?.user.id)
  const settled =
    data?.picks
      ?.filter((p) => p.status === 'settled')
      .sort((a, b) => b.innings - a.innings || b.over - a.over) ?? []
  let streak = 0
  for (const p of settled) {
    if (p.points !== 10) break
    streak++
  }
  if (!data) return <p className="muted">{error || 'Loading match stats…'}</p>
  return (
    <>
      <div className="stats">
        <div>
          <Medal /> <b>{r?.points ?? 0}</b>Points
        </div>
        <div>
          <Trophy /> <b>{r ? '#' + r.rank : '—'}</b>Rank
        </div>
        <div>
          <Target /><b>
            {r?.correct ?? 0}/{r?.total ?? 0}
          </b>
          Correct
        </div>
      </div>
      <p className="accuracy">
        <Flame size={16} aria-hidden="true" /> Accuracy <b>{accuracy(r)}</b> · Correct streak <b>{settled.length ? streak : '—'}</b>
      </p>
      {!!r?.total && <meter aria-label="Prediction accuracy" max={r.total} value={r.correct} />}
      <TeamTotals picks={data.picks ?? []} />
    </>
  )
}
function TeamTotals({ picks }: { picks: Pick[] }) {
  const { match } = useLive()
  if (!match || !picks.length) return null
  return (
    <div className="team-totals">
      <small>Your points by batting innings</small>
      {[1, 2].map((innings) => {
        const rows = picks.filter((p) => p.innings === innings)
        if (!rows.length) return null
        const team = battingTeam(match, innings)
        const pending = rows.filter((p) => p.status === 'pending').length
        const points = rows.reduce((sum, p) => sum + (p.status === 'settled' ? p.points ?? 0 : 0), 0)
        return <div key={innings}><Emblem team={team} />{clubs[team].name}
          {!!pending && <small>{pending} pending</small>}<b>{points} pts</b>
        </div>
      })}
    </div>
  )
}
function History() {
  const { data, error } = useContext(Context)
  const target = useWindowKey()
  const { match } = useLive()
  if (!data) return error ? <p role="alert">{error}</p> : null
  return (
    <section className="panel">
      <h2>My predictions</h2>
      {!data.picks?.length ? (
        <p className="muted">
          No predictions this match yet.
        </p>
      ) : (
        <div className="scroll" tabIndex={0} role="region" aria-label="Prediction history">
          <table className="pick-history">
            <thead>
              <tr>
                {['Batting', 'Over', 'Pick', 'Actual', 'Points'].map((h) => (
                  <th key={h}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.picks.map((p) => (
                <tr key={p.innings + '-' + p.over}>
                  <td>{match && <Emblem team={battingTeam(match,p.innings)} />}
                    {match ? clubs[battingTeam(match,p.innings)].short : 'Innings ' + p.innings}</td>
                  <td>{p.over}</td>
                  <td>{label(p.bucket)}</td>
                  <td>{p.actual ?? '—'}</td>
                  <td><span className="pick-result" data-points={p.points}>
                    {p.points === null
                      ? p.status === 'pending'
                        ? [data.cycle, p.innings, p.over].join('/') === target
                          ? 'Accepted'
                          : 'Locked'
                        : 'Void'
                      : p.points
                        ? '+' + p.points + (p.points === 10 ? ' · Correct' : ' · Adjacent')
                        : '0 · Incorrect'}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
function RecentScoring() {
  const m = useLive().match!
  const c = currentCard(m)
  const last = recentTotals(c)
  const max = Math.max(...last, 1)
  return (
    <section className="panel recent-scoring">
      <h2>{clubs[teamOf(c)].short} · Recent scoring</h2>
      <OverSequence c={c} rows={m.groups?.get(c.number)?.get(c.overs.length) ?? []} />
      <h3>Last five completed overs</h3>
      {last.length ? (
        <ol className="over-totals">
          {last.map((runs, i) => {
            const over = completed(c) - last.length + i + 1
            return (
              <li key={over} aria-label={'Over ' + over + ', ' + runs + ' runs'}>
                <b>{runs}</b>
                <i style={{ height: Math.max(2, (42 * runs) / max) }} />
                <small>Over {over}</small>
              </li>
            )
          })}
        </ol>
      ) : (
        <p className="muted">No completed overs yet.</p>
      )}
    </section>
  )
}
export function Predictions() {
  const { session } = useAccount()
  return (
    <div className="stack">
      <h1>Predictions</h1>
      <div className="split">
        <div className="stack">
          <div className="panel">
            <Predict />
          </div>
          <RecentScoring />
          {session && <History />}
        </div>
        <aside className="panel stack">
          {session && (
            <>
              <h2>Your performance</h2>
              <Stats />
            </>
          )}
          <h2>Scoring rules</h2>
          <dl className="rules">
            <div>
              <dt>Correct range</dt>
              <dd>+10 points</dd>
            </div>
            <div>
              <dt>Adjacent range</dt>
              <dd>+3 points</dd>
            </div>
            <div>
              <dt>Other range</dt>
              <dd>0 points</dd>
            </div>
          </dl>
          <p className="muted">
            Picks lock at the first delivery of the predicted over, including a wide or no-ball.
            Extras count toward the over total. Unfinished overs are void.
          </p>
        </aside>
      </div>
    </div>
  )
}

export function Profile() {
  const { session } = useAccount()
  const { name, role, username, id } = session!.user
  const { data, error } = useContext(Context)
  const match = useLive().match!
  const rank = data?.leaderboard.find(r => r.id === id)
  const finished = !!match.result
  const picks = data?.picks
  const settled = picks?.filter(p => p.status === 'settled').length
  const revision = !data && !error ? '' : [match.cycle, finished, picks?.length, settled].join(':')
  return (
    <div key={id} className="profile stack">
      <section className="profile-head">
        <span className="avatar large">{initials(name)}</span>
        <div>
          <h1>{name}</h1>
          <div className="profile-meta">
            {username && <span>@{username}</span>}
            <RoleBadge role={role} />
          </div>
        </div>
        <Link className="link profile-gear" aria-label="Settings" title="Settings" to="/settings">
          <Settings size={20} />
        </Link>
      </section>
      <Career revision={revision} />
      <LiveCard cycle={match.cycle} finished={finished} rank={rank} picks={picks} error={error}
        teams={[battingTeam(match,1),battingTeam(match,2)]} />
      <MatchHistory through={finished ? match.cycle : match.cycle - 1} />
    </div>
  )
}

function Podium() {
  return (
    <svg
      aria-hidden="true"
      width="60"
      height="54"
      viewBox="0 0 60 54"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinejoin="round"
    >
      <path d="M4 48V29h17m18 5h17v14H4" stroke="var(--muted)" />
      <path d="M21 48V19h18v29M27 27l3-2v12" stroke="var(--accent)" />
      <path d="m22 5 2 5m6-8v7m8-4-2 5" stroke="var(--orange)" />
    </svg>
  )
}
export function Rankings() {
  const { session } = useAccount(),
    { data, error } = useContext(Context)
  const pending = data?.picks?.find((p) => p.status === 'pending')
  const predict = (
    <Link className="link" to="/predictions">
      Predict an over
    </Link>
  )
  return (
    <div className="stack">
      <h1 className="ranking-title"><Trophy size={23} />Live rankings</h1>
      {error ? (
        <p role="alert">
          {error} ·{' '}
          <button className="link" onClick={() => refresh('rankings')}>
            Retry
          </button>
        </p>
      ) : !data ? (
        <p>Loading standings…</p>
      ) : !data.leaderboard.length ? (
        <section className="panel empty">
          <Podium />
          <h2>No rankings yet</h2>
          <p className="muted">
            Standings appear when the first over with a prediction is complete.
          </p>
          {pending ? <p>Over {pending.over} · Pick accepted, awaiting the result.</p> : predict}
        </section>
      ) : (
        <>
          {session && (
            <section className="panel">
              <h2>Your standing</h2>
              {pending && (
                <small>
                  Innings {pending.innings} · Over {pending.over} awaiting settlement
                </small>
              )}
              <Stats />
            </section>
          )}
          <div className="panel">
            <div className="row overall-title"><h2>Overall standings</h2><small>{data.leaderboard.length === 1 ? '1 ranked fan' : data.leaderboard.length + ' ranked fans'}</small></div>
            <div className="scroll" tabIndex={0} role="region" aria-label="Rankings">
              <table className="ranks">
                <thead>
                  <tr>
                    <th>Rank</th>
                    <th>Fan</th>
                    <th>Correct</th>
                    <th>Predictions</th>
                    <th>Accuracy</th>
                    <th>Points</th>
                  </tr>
                </thead>
                <tbody>
                  {data.leaderboard.map((r) => {
                    const mine = r.id === session?.user.id
                    return (
                      <tr className={mine ? 'hot' : ''} key={r.id}>
                        <td>
                          <b className="standing-change" key={r.rank} data-rank={r.rank}>
                            {r.rank}
                          </b>
                        </td>
                        <td>
                          <span className="avatar">{initials(r.name)}</span>
                          {r.name}
                          {mine && ' (You)'}
                        </td>
                        <td>{r.correct}</td>
                        <td>{r.total}</td>
                        <td>{accuracy(r)}<meter aria-label="Accuracy" max={r.total} value={r.correct} /></td>
                        <th>
                          <span className="standing-change" key={r.points}>
                            {r.points}
                          </span>
                        </th>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </div>
          {predict}
        </>
      )}
    </div>
  )
}
