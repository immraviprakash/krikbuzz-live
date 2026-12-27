import { currentCard, clubs, teamOf, resultText } from './cricket'
import { Voice } from './Voice'
import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react'
import { ChevronDown, MessagesSquare, SendHorizontal, Trash2, Maximize2, Minimize2, Clock3, ShieldCheck, Radio } from 'lucide-react'
import { api, ApiError, base, useLive, useStatus, useInnings } from './live'
import { useAccount, initials } from './Account'
import { Deliveries } from './Deliveries'

type Answer = {
  answer: string
  context?: string
  mode: 'deterministic' | 'ai' | 'unavailable'
  source: { cycle: number; innings: number; overs: string; seq: number }
}
// Only rephrase the two remaining-time templates using their original counts.
function remainingText(answer: string) {
  const match = /^(\d+) legal balls remaining\.$/.exec(answer)
    ?? /^\d+(?:\.\d+)? overs remaining \((\d+) legal balls\)\.$/.exec(answer)
  if (!match) return answer
  const balls = Number(match[1])
  if (balls < 6) return balls === 1 ? '1 legal ball remaining.' : balls + ' legal balls remaining.'
  const overs = Math.floor(balls / 6)
  const extra = balls % 6
  return [overs + (overs === 1 ? ' over' : ' overs'), extra && extra + (extra === 1 ? ' ball' : ' balls')]
    .filter(Boolean).join(' and ') + ' remaining (' + balls + ' legal balls).'
}

export function Ask({ cycle }: { cycle: number }) {
  const { session } = useAccount()
  const innings = useInnings()
  const context = useRef<string | undefined>(undefined)
  const [question, set] = useState(''),
    [busy, wait] = useState(false),
    [error, fail] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const answers = useRef<HTMLDivElement>(null)
  const [expanded, expand] = useState(false)
  const [history, save] = useState<(Answer & { q: string })[]>([])
  const status = useStatus()
  useLayoutEffect(() => {
    if (answers.current) answers.current.scrollTop = 0
    if (!history.length) expand(false)
  }, [history])
  const pending = useRef<AbortController | null>(null)
  const current = useRef({ cycle, innings })
  useLayoutEffect(() => {
    if (current.current.cycle !== cycle) {
      // Keep the editable draft, but invalidate old replies and player context.
      pending.current?.abort()
      if (pending.current) fail('A new match has started. Please ask again.')
      pending.current = null
      wait(false)
      save([])
    }
    current.current = { cycle, innings }
    context.current = undefined
  }, [cycle, innings])
  useEffect(() => () => pending.current?.abort(), [])
  function clear() {
    pending.current?.abort()
    pending.current = null
    context.current = undefined
    wait(false)
    fail('')
    save([])
    set('')
    input.current?.focus({ preventScroll: true })
  }
  async function ask(q: string) {
    if (!q.trim() || pending.current || busy || status !== 'Live simulation') return
    const controller = (pending.current = new AbortController())
    input.current?.focus({ preventScroll: true })
    wait(true)
    fail('')
    try {
      const response = await api<Answer>(
        base + '/ask',
        { question: q, context: context.current },
        session?.token,
        controller.signal,
      )
      if (controller.signal.aborted) return
      if (response.source.cycle !== cycle) {
        fail('A new match has started. Please ask again.')
        return
      }
      context.current =
        response.source.innings === current.current.innings ? response.context : undefined
      save((h) => [{ q, ...response }, ...h.slice(0, 9)])
      set((draft) => draft === q ? '' : draft)
    } catch (e) {
      if (!controller.signal.aborted)
        fail(e instanceof ApiError ? e.message : 'Unable to check the score. Try again.')
    } finally {
      if (pending.current === controller) {
        pending.current = null
        wait(false)
      }
    }
  }
  return (
    <section className="ask" aria-labelledby="ask-heading">
      <div className="ask-head">
        <h2 id="ask-heading">Ask the match</h2>
        {history.length > 0 && (
          <button type="button" aria-expanded={expanded} aria-controls="ask-history"
            aria-label={expanded ? 'Collapse conversation' : 'Expand conversation'}
            title={expanded ? 'Collapse conversation' : 'Expand conversation'}
            onClick={() => expand(!expanded)}>
            {expanded ? <Minimize2 size={17} /> : <Maximize2 size={17} />}
          </button>
        )}
        {(history.length > 0 || busy || error) && (
          <button type="button" aria-label="Clear conversation" title="Clear conversation" onClick={clear}>
            <Trash2 size={17} />
          </button>
        )}
      </div>
      <form
        className="field"
        onSubmit={(e) => {
          e.preventDefault()
          ask(question)
        }}
      >
        <input
          ref={input}
          aria-label="Ask the match"
          maxLength={240}
          readOnly={busy}
          value={question}
          placeholder="Ask about the match…"
          onChange={(e) => {
            fail('')
            set(e.target.value)
          }}
        />
        <Voice set={set} disabled={busy || status !== 'Live simulation'} />
        <button
          aria-label="Send question"
          title="Send question"
          className="accent"
          disabled={!question.trim() || busy || status !== 'Live simulation'}
        >
          <SendHorizontal size={19} />
        </button>
      </form>
      {busy && <p role="status">Checking scorecard…</p>}
      {error && <p role="alert">{error}</p>}
      {history.length > 0 && (
        <div ref={answers} id="ask-history" className="ask-history" data-expanded={expanded}
          tabIndex={0} aria-label="Conversation, newest first" role="region" aria-live="polite">
          {history.map(({ q, answer, source, mode }, i) => (
            <article key={history.length - i + '-' + source.seq}>
              <div className="asked">{q}</div>
              <div className="reply">
                <div className="snapshot">
                  <Clock3 size={14} aria-hidden />
                  Innings {source.innings} · As of {source.overs} overs
                </div>
                <p>{remainingText(answer)}</p>
                <small>
                  {source.innings !== innings ? 'Previous innings · ' : ''}
                  {mode === 'ai'
                    ? 'AI assisted'
                    : mode === 'unavailable'
                      ? 'Verified facts · AI unavailable'
                      : 'Verified facts'}
                </small>
              </div>
            </article>
          ))}
        </div>
      )}
      <Suggestions disabled={busy || status !== 'Live simulation'} ask={ask} />
    </section>
  )
}

function Suggestions({ disabled, ask }: { disabled: boolean; ask: (q: string) => void }) {
  const m = useLive().match!
  const c = currentCard(m)
  const questions = [
    'Who is the top scorer?',
    c.number === 2 && !c.ended
      ? 'How many runs are required?'
      : c.legalBalls >= 12
        ? 'Last 2 overs'
        : 'How many boundaries?',
    c.wickets
      ? 'Who has taken the most wickets?'
      : !c.ended
        ? 'Current partnership?'
        : m.result
          ? 'Who won?'
          : 'What is the score?',
  ]
  return (
    <div className="suggestions">
      {questions.map((q) => (
        <button className="link" key={q} disabled={disabled} onClick={() => ask(q)}>
          {q}
        </button>
      ))}
    </div>
  )
}

type Message = { id: number; cycle: number; name: string; uid: number; created: string; text: string }
type ChatPage = { messages: Message[]; moderation: boolean; aiModeration?: boolean }
const pageSize = 40
const historyLimit = 200
const reviewUnavailable = "We couldn’t check this message right now. Your draft is still here. Please try again shortly."
const clock = new Intl.DateTimeFormat([], { hour: '2-digit', minute: '2-digit' })
export function Chat({ cycle }: { cycle: number }) {
  const { session, login } = useAccount(),
    status = useStatus()
  const [rows, save] = useState<Message[]>([]),
    [draft, set] = useState(''),
    [busy, wait] = useState(false)
  const [error, fail] = useState(''),
    [unread, notify] = useState(false),
    [more, older] = useState(false),
    [enabled, allow] = useState(false)
  const [loading, loadingChat] = useState(true)
  const [reading, readingPage] = useState(false)
  const newest = useRef(0)
  const sending = useRef(false)
  const [retry, setRetry] = useState(false)
  const [sent, acknowledge] = useState(false)
  const [assisted, setAssisted] = useState(false)
  const request = useRef<string | undefined>(undefined)
  const thread = useRef<HTMLDivElement>(null),
    bottom = useRef(true),
    height = useRef(0)
  // Some mobile browsers resize only the visual viewport above the keyboard.
  useEffect(() => {
    const view = window.visualViewport
    function revealComposer() {
      const input = document.activeElement
      if (!view || !input?.matches('.conversation form input') || innerWidth > 790) return
      const field = input.getBoundingClientRect()
      const bottom = field.bottom + 14 - (view.offsetTop + view.height)
      const top = field.top - Math.max(view.offsetTop, document.querySelector('header')!.offsetHeight) - 12
      if (bottom > 0 || top < 0) window.scrollBy(0, bottom > 0 ? bottom : top)
    }
    view?.addEventListener('resize', revealComposer)
    return () => view?.removeEventListener('resize', revealComposer)
  }, [])
  const prev = useRef(session?.user.id)
  useEffect(() => {
    if (prev.current && prev.current !== session?.user.id) {
      set('')
      request.current = undefined
      acknowledge(false)
      fail('')
    }
    prev.current = session?.user.id
  }, [session])
  function merge(messages: Message[], before = false) {
    messages = messages.filter(m => m.cycle === cycle)
    if (!messages.length) return
    if (!before && !bottom.current && messages.some((m) => m.id > newest.current)) notify(true)
    newest.current = Math.max(newest.current, ...messages.map((m) => m.id))
    save((current) => {
      const all = [...new Map([...current, ...messages].map((m) => [m.id, m])).values()].sort(
        (a, b) => a.id - b.id,
      )
      return all.slice(-historyLimit)
    })
  }
  const readCtrl = useRef<AbortController | null>(null)
  async function read(before?: number) {
    if (before && readCtrl.current) return
    readCtrl.current?.abort()
    const ctrl = (readCtrl.current = new AbortController())
    const { signal } = ctrl
    readingPage(true)
    try {
      const fetchPage = (cursor?: number) =>
        api<ChatPage>(
          base + '/chat' + (cursor ? '?before=' + cursor : ''),
          undefined,
          undefined,
          signal,
        )
      const previous = newest.current
      const data = await fetchPage(before)
      if (signal.aborted) return
      let messages = data.messages
      let hasMore = messages.length === pageSize
      // On reconnect the latest page may not overlap the saved thread. Bridge
      // the gap by message ID, staying inside the same bounded history window.
      while (
        !before &&
        previous &&
        hasMore &&
        messages[0].id > previous &&
        messages.length < historyLimit
      ) {
        const page = await fetchPage(messages[0].id)
        if (signal.aborted) return
        if (!page.messages.length || page.messages.at(-1)!.id >= messages[0].id) break
        messages = [...page.messages, ...messages]
        hasMore = page.messages.length === pageSize
      }
      if (before) {
        height.current = thread.current!.scrollHeight
        bottom.current = false
      }
      if (!before) {
        allow(data.moderation)
        fail(msg => msg.startsWith('Chat unavailable') ? '' : msg)
      }
      setAssisted(!!data.aiModeration)
      older(hasMore)
      merge(messages, !!before)
    } catch {
      if (!signal.aborted) {
        if (!before) allow(false)
        fail('Chat unavailable. Please retry.')
      }
    } finally {
      if (!signal.aborted) {
        readCtrl.current = null
        loadingChat(false)
        readingPage(false)
      }
    }
  }
  useEffect(() => {
    const sync = () => read()
    const receive = (e: Event) => merge([(e as CustomEvent).detail])
    sync()
    addEventListener('live:sync', sync)
    addEventListener('live:chat', receive)
    return () => {
      readCtrl.current?.abort()
      removeEventListener('live:sync', sync)
      removeEventListener('live:chat', receive)
    }
  }, [])
  function latest() {
    const t = thread.current!
    t.scrollTop = t.scrollHeight
    bottom.current = true
    notify(false)
  }
  useLayoutEffect(() => {
    const t = thread.current!
    if (height.current) {
      t.scrollTop += t.scrollHeight - height.current
      height.current = 0
    } else if (bottom.current) latest()
  }, [rows])
  async function send(e?: FormEvent) {
    e?.preventDefault()
    if (!enabled || status !== 'Live simulation' || sending.current) return
    if (!session) return login()
    if (!draft.trim()) return
    sending.current = true
    setRetry(false)
    acknowledge(false)
    wait(true)
    fail('')
    try {
      request.current ??= crypto.randomUUID()
      const msg = await api<Message>(
        base + '/chat',
        { text: draft, requestId: request.current, cycle },
        session.token,
      )
      if (prev.current !== session.user.id) return
      request.current = undefined
      acknowledge(true)
      bottom.current = true
      merge([msg])
      set('')
    } catch (e) {
      if (prev.current !== session.user.id) return
      if (e instanceof ApiError && e.status === 503 && /moderation|needs review/i.test(e.message)) {
        fail(assisted ? reviewUnavailable : 'This message needs further review. Your draft is still here. Try a simpler cricket comment or greeting.')
        setRetry(true)
      } else if (e instanceof ApiError && e.status === 429)
        fail('Five messages per 10 seconds. Wait a moment before trying again.')
      else if (e instanceof ApiError && e.status < 500)
        fail(e.message)
      else {
        fail('Connection interrupted. Your draft is still here. Retry to confirm delivery.')
        setRetry(true)
      }
    } finally {
      sending.current = false
      wait(false)
    }
  }
  return (
    <div className="split chat">
      <section className="panel conversation">
        <h1><MessagesSquare size={21} aria-hidden /> Fan Chat
          <span className="chat-status" data-live={status === 'Live simulation'} role="status">
            {status === 'Live simulation' ? 'Live' : status.startsWith('Offline') ? 'Offline' : 'Reconnecting…'}
          </span>
        </h1>
        <div
          className="thread"
          tabIndex={0}
          aria-label="Messages"
          ref={thread}
          onScroll={(e) => {
            const t = e.currentTarget
            bottom.current = t.scrollHeight - t.scrollTop - t.clientHeight < 28
            if (bottom.current) notify(false)
          }}
        >
          {more && rows.length < historyLimit && (
            <button className="link" disabled={reading} onClick={() => read(rows[0].id)}>
              Earlier messages
            </button>
          )}
          {loading && <p role="status">Loading messages…</p>}
          {!loading && !rows.length && (
            <div className="chat-intro">
              <MessagesSquare size={30} strokeWidth={1.6} aria-hidden="true" />
              <h2>
                {error.startsWith('Chat unavailable')
                  ? 'Messages unavailable'
                  : 'No fan messages yet'}
              </h2>
              {enabled && (
                <p className="muted">
                  {session
                    ? 'What stood out in the last over? Share your take.'
                    : 'Read along as messages arrive. Log in to post.'}
                </p>
              )}
            </div>
          )}
          {rows.map((r, i) => {
            const own = session?.user.id === r.uid
            const prior = rows[i - 1]
            const stamp = new Date(r.created)
            const grouped = prior?.uid === r.uid &&
              Math.floor(Date.parse(prior.created) / 60000) === Math.floor(stamp.getTime() / 60000)
            return (
              <article key={r.id} className="chat-message" data-own={own} data-grouped={grouped}>
                {!grouped && <span className="avatar" aria-hidden>{initials(r.name)}</span>}
                <div>
                  <div className={grouped ? 'sr-only' : 'sender'}>
                    <b>{r.name}{own && ' · You'}</b>
                    <time dateTime={r.created} title={stamp.toLocaleString()}>{clock.format(stamp)}</time>
                  </div>
                  <p><span>{r.text}</span></p>
                </div>
              </article>
            )
          })}
        </div>
        {!loading && (!enabled || error.startsWith('Chat unavailable')) && (
          <button
            type="button"
            className="link"
            disabled={reading || status !== 'Live simulation'}
            onClick={() => void read()}
          >
            Retry chat
          </button>
        )}
        {unread && (
          <button className="link" onClick={latest}>
            New messages ↓
          </button>
        )}
        {enabled && (
          <small role="status"><ShieldCheck size={16} aria-hidden />
            {busy
              ? 'Checking message…'
              : sent
                ? 'Message sent'
                : assisted
                  ? 'Local checks and AI review before posting'
                  : 'Local checks only. Messages needing further review won’t be posted.'}
          </small>
        )}
        {!enabled && !loading && !error && (
          <p className="readonly" role="status">
            Chat is read-only while moderation is offline
          </p>
        )}
        {error && <p role="alert">{error}
          {retry && enabled && <button type="button" className="link ml-2" disabled={busy || status !== 'Live simulation'} onClick={() => void send()}>Retry message</button>}
        </p>}
        <form className="field" onSubmit={send}>
          <input
            aria-label="Message"
            placeholder={enabled ? 'Message the match…' : 'Chat is read-only'}
            disabled={!enabled}
            value={draft}
            onChange={(e) => {
              request.current = undefined
              acknowledge(false)
              setRetry(false)
              fail('')
              set(e.target.value)
            }}
            readOnly={busy}
            maxLength={360}
          />
          {draft.length > 0 && session && (
            <small aria-label="Message length">{draft.length}/360</small>
          )}
          <button
            className="primary"
            disabled={
              !enabled || busy || status !== 'Live simulation' || (!!session && !draft.trim())
            }
            title={!enabled || session ? 'Send message' : 'Log in to chat'}
            aria-label={!enabled || session ? 'Send message' : 'Log in to chat'}
          >
            {!enabled || session ? (
              <SendHorizontal size={20} />
            ) : (
              <>
                Log in<span className="chat-action-label"> to chat</span>
              </>
            )}
          </button>
        </form>
      </section>
      <aside className="stack">
        <section className="panel">
          <h2>Latest deliveries</h2>
          <Latest />
          <MatchEvents />
        </section>
        <details className="guidelines">
          <summary>
            Community guidelines <ChevronDown size={16} />
          </summary>
          <ul className="list-disc pl-5 space-y-2">
            <li>Keep it respectful and cricket-focused.</li>
            <li>No abuse or personal attacks.</li>
            <li>Leave out spam and promotions.</li>
            <li>Cheer and debate together!</li>
          </ul>
        </details>
      </aside>
    </div>
  )
}
function Latest() {
  const { match } = useLive()
  return <Deliveries rows={match!.balls.slice(-2).reverse()} />
}
function MatchEvents() {
  const m = useLive().match!
  const c = currentCard(m)
  const team = clubs[teamOf(c)].short
  return (
    <section aria-label="Match events" className="events">
      <h3><Radio size={17} aria-hidden /> Match events</h3>
      <p>
        Innings {c.number} · {team} batting
      </p>
      {c.falls.slice(-2).map(([name, runs, legal], i) => (
        <p key={legal + '-' + name}>
          <b className="out">Wicket</b> · {name} out at {runs}/
          {c.wickets - Math.min(c.wickets, 2) + i + 1} after {Math.floor(legal / 6)}.{legal % 6}{' '}
          overs
        </p>
      ))}
      {m.result ? (
        <p>{resultText(m.result)}</p>
      ) : (
        c.ended && (
          <p>
            Innings closed at {c.runs}/{c.wickets}
          </p>
        )
      )}
    </section>
  )
}
