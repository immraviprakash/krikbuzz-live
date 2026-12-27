import { createRoot } from 'react-dom/client'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { BrowserRouter, NavLink, Link, useLocation, Routes, Route } from 'react-router'
import {
  start,
  useStatus,
  useCycle,
  useTeam,
  api,
  refresh,
  useRecovered,
  dismissRecovery,
} from './live'
import { DeliveryIndicator } from './Deliveries'
import { Score, Home } from './Match'
import { Scorecard } from './Scorecard'
import { Account, Access, Avatar, LogoutDialog, Preferences, type Session } from './Account'
import { Competition, Predict, Predictions, Rankings, Profile } from './Picks'
import { Ask, Chat } from './Social'
import './style.css'
import './match.css'
import './experience.css'
import './social.css'
import './sports.css'
import './match-home.css'
import { Ground } from './Ground'
import './ground.css'
import './access.css'
import './mobile-nav.css'
import './career.css'
import './broadcast.css'
import { deliveryNumber, outcome } from './cricket'
import { MessageCircle, Table2, Target, Trophy, X } from 'lucide-react'

type InstallEvent = Event & { prompt(): Promise<unknown> }

function Recovery() {
  const rows = useRecovered()
  const dialog = useRef<HTMLDialogElement>(null)
  if (!rows?.length) return null
  const runs = rows.reduce((n, b) => n + b.totalRuns, 0)
  const wickets = rows.filter((b) => b.wicket).length
  return (
    <section className="recovery panel">
      <p role="status">
        Back online · Innings {rows[0].innings} · {rows.length === 120 ? 'Latest' : 'Recovered'}{' '}
        {rows.length} {rows.length === 1 ? 'delivery' : 'deliveries'} · {runs}{' '}
        {runs === 1 ? 'run' : 'runs'} · {wickets} {wickets === 1 ? 'wicket' : 'wickets'}
      </p>
      <button className="link" onClick={() => dialog.current?.showModal()}>
        View missed deliveries
      </button>
      <button title="Dismiss recovery" aria-label="Dismiss recovery" onClick={dismissRecovery}>
        <X size={18} />
      </button>
      <dialog ref={dialog} aria-label="Missed deliveries" className="panel stack">
        <div className="row">
          <h2>Missed deliveries</h2>
          <button title="Close" aria-label="Close" onClick={() => dialog.current?.close()}>
            <X />
          </button>
        </div>
        <p>
          Match {rows[0].cycle} · Innings {rows[0].innings}
        </p>
        <ol>
          {rows.map((b) => (
            <li className="row" key={b.seq}>
              <b>{deliveryNumber(b)}</b>
              <span>
                {!b.legal && <DeliveryIndicator ball={b} />}
                {b.striker} · {outcome(b)}
              </span>
              <b>
                {b.score.runs}/{b.score.wickets}
              </b>
            </li>
          ))}
        </ol>
      </dialog>
    </section>
  )
}
function Pending({ status }: { status: string }) {
  return (
    <section className="loading-match stack" role="status">
      <p>
        {status === 'Connecting'
          ? 'Connecting to the match…'
          : status.startsWith('Offline')
            ? 'Offline · No saved score available'
            : 'Score unavailable · Reconnecting…'}
      </p>
      {status === 'Reconnecting' && (
        <button className="link" onClick={() => refresh('retry')}>
          Retry now
        </button>
      )}
      <div aria-hidden="true" />
      <div aria-hidden="true" />
    </section>
  )
}

function BatIcon() {
  return <svg width="23" height="23" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d="m3 16 10-10 5 5L8 21zM15.5 8.5l6-6M11 9l4 4" />
    <circle cx="18.5" cy="18" r="2.6" />
  </svg>
}
const destinations = [
  ['/', 'Match', 'Match', BatIcon],
  ['/scorecard', 'Scorecard', 'Scorecard', Table2],
  ['/predictions', 'Predictions', 'Predict', Target],
  ['/rankings', 'Rankings', 'Ranks', Trophy],
  ['/chat', 'Fan Chat', 'Chat', MessageCircle],
] as const

function MatchNav() {
  return (
    <div className="match-nav">
      <nav aria-label="Match navigation">
        {destinations.map(([to, title, short, Icon]) => (
          <NavLink end to={to} key={to} aria-label={title}>
            <span className="nav-wide">{title}</span>
            <span className="nav-small" aria-hidden="true">
              <Icon size={22} strokeWidth={1.8} />{short}
            </span>
          </NavLink>
        ))}
      </nav>
    </div>
  )
}

function App() {
  const team = useTeam(),
    cycle = useCycle(),
    status = useStatus()
  const { pathname, key } = useLocation()
  const offsets = useRef(new Map<string, number>())
  useLayoutEffect(() => {
    const narrow = matchMedia('(max-width: 790px)')
    const original = history.scrollRestoration
    function sync() { history.scrollRestoration = narrow.matches ? 'manual' : original }
    sync()
    narrow.addEventListener('change', sync)
    return () => {
      narrow.removeEventListener('change', sync)
      history.scrollRestoration = original
    }
  }, [])
  useLayoutEffect(() => {
    // Keep recent mobile history entries independent, including repeated routes.
    const saved = offsets.current
    const narrow = matchMedia('(max-width: 790px)')
    window.scrollTo(0, narrow.matches ? saved.get(key) ?? 0 : 0)
    // Read while the outgoing content is still mounted. At unmount a shorter
    // incoming route can already have clamped window.scrollY.
    function remember() {
      if (!narrow.matches) return
      saved.set(key, window.scrollY)
      if (saved.size > 40) saved.delete(saved.keys().next().value!)
    }
    window.addEventListener('scroll', remember, { passive: true })
    return () => window.removeEventListener('scroll', remember)
  }, [pathname, key])
  const [install, offer] = useState<InstallEvent>()
  useEffect(() => {
    const ready = (e: Event) => {
      e.preventDefault()
      offer(e as InstallEvent)
    }
    const done = () => offer(undefined)
    addEventListener('beforeinstallprompt', ready)
    addEventListener('appinstalled', done)
    return () => {
      removeEventListener('beforeinstallprompt', ready)
      removeEventListener('appinstalled', done)
    }
  }, [])
  const [session, updateSession] = useState<Session | null>(null),
    [restoring, loading] = useState(true),
    [modal, show] = useState(false),
    [expired, notice] = useState(false)
  const [logoutTrigger, requestLogout] = useState<HTMLElement | null>(null)
  const [loggedOut, toast] = useState(false)
  useEffect(() => {
    if (!session) requestLogout(null)
    else toast(false)
  }, [session])
  useEffect(() => {
    if (!loggedOut) return
    const timer = window.setTimeout(() => toast(false), 3000)
    return () => clearTimeout(timer)
  }, [loggedOut])
  const revision = useRef(0)
  const save = (s: Session | null) => {
    revision.current++
    updateSession(s)
    loading(false)
  }
  const login = () => show(true)
  const personal = ['/settings', '/profile'].includes(pathname)
  useEffect(() => {
    let active = true
    async function restore() {
      const id = ++revision.current
      try {
        const s = await api<Session | null>('/api/auth/session', {})
        if (active && revision.current === id) updateSession(s)
      } catch {
        // A connection failure is not a logout.
      } finally {
        if (active && revision.current === id) loading(false)
      }
    }
    restore()
    addEventListener('online', restore)
    const timer = setInterval(restore, 20 * 60 * 1000)
    return () => {
      active = false
      removeEventListener('online', restore)
      clearInterval(timer)
    }
  }, [])
  useEffect(() => {
    function expire(e: Event) {
      if ((e as CustomEvent).detail === session?.token) {
        save(null)
        notice(true)
      }
    }
    addEventListener('expired', expire)
    return () => removeEventListener('expired', expire)
  }, [session])
  return (
    <Account.Provider value={{ session, save, login, requestLogout }}>
      <Ground stadium={['/', '/scorecard', '/predictions', '/rankings', '/chat'].includes(pathname)} />
      <header>
        <div className="wrap bar">
          <Link className="logo" to="/">
            <svg aria-hidden="true" width="29" height="23" viewBox="0 0 48 36">
              <path fill="var(--orange)" d="M22 2h15l-9 13H13zM12 17h15L16 34H1z" />
              <path fill="var(--brand)" d="M29 16h18L35 34H22l8-12h-5z" />
            </svg>
            Krikbuzz
          </Link>
          <MatchNav />
          <Avatar />
        </div>
      </header>
      <main className="wrap" data-match-home={pathname === '/' ? '' : undefined} data-team={personal ? 'neutral' : team}>
        {expired && !session && <p role="alert">Session expired. Please log in again.</p>}
        {personal && status !== 'Live simulation' && <p role="status">{status}</p>}
        {personal && restoring ? (
          <p role="status">Restoring account…</p>
        ) : personal && !session ? (
          <button className="primary mt-6" disabled={status !== 'Live simulation'} onClick={login}>
            Log in to view your account
          </button>
        ) : cycle ? (
          <>
            {!personal && <Score compact={pathname !== '/'} />}
            {!personal && <Recovery />}
            <Competition cycle={cycle}>
              <Routes>
                <Route
                  path="/"
                  element={
                    <Home>
                      <Predict key={cycle} />
                      <Ask key={session?.user.id ?? 'guest'} cycle={cycle} />
                    </Home>
                  }
                />
                <Route path="/scorecard" element={<Scorecard key={cycle} />} />
                <Route path="/chat" element={<Chat key={cycle} cycle={cycle} />} />
                <Route
                  path="/settings"
                  element={
                    <Preferences>
                      {install && (
                        <button
                          className="link"
                          onClick={() => {
                            offer(undefined)
                            void install.prompt().catch(() => offer(install))
                          }}
                        >
                          Install Krikbuzz
                        </button>
                      )}
                    </Preferences>
                  }
                />
                <Route path="/profile" element={<Profile />} />
                <Route path="/predictions" element={<Predictions />} />
                <Route path="/rankings" element={<Rankings />} />
                <Route
                  path="*"
                  element={
                    <p>
                      Unknown match or page.{' '}
                      <Link className="link" to="/">
                        View demo
                      </Link>
                    </p>
                  }
                />
              </Routes>
            </Competition>
          </>
        ) : (
          <Pending status={status} />
        )}
      </main>
      {logoutTrigger && session && <LogoutDialog trigger={logoutTrigger} dismiss={() => requestLogout(null)}
        success={() => { save(null); notice(false); toast(true) }} />}
      {loggedOut && !session && <div role="status" className="logout-toast">You’re logged out.</div>}
      {modal && (
        <Access
          close={() => {
            show(false)
            notice(false)
          }}
        />
      )}
    </Account.Provider>
  )
}
start()
createRoot(document.getElementById('root')!).render(
  <BrowserRouter>
    <App />
  </BrowserRouter>,
)
