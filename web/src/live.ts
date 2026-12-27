import { currentCard, deliveryCount, groupBalls, teamOf, type Groups } from './cricket'
import { useSyncExternalStore } from 'react'
export const base = '/api/matches/demo'
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message)
  }
}
export async function api<T>(
  path: string,
  body?: unknown,
  token?: string,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(path, {
    method: body === undefined ? 'GET' : 'POST',
    body: JSON.stringify(body),
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: 'Bearer ' + token } : {}),
    },
    signal: signal
      ? AbortSignal.any([signal, AbortSignal.timeout(12000)])
      : AbortSignal.timeout(12000),
  })
  const data = await response.json()
  if (!response.ok) {
    if (response.status === 401 && token)
      dispatchEvent(new CustomEvent('expired', { detail: token }))
    throw new ApiError(data.detail || 'Please retry', response.status)
  }
  return data
}
export type Bat = { r: number; b: number; four: number; six: number; out: string | null }
export type Toss = {
  cycle: number
  winner: string
  decision: 'bat' | 'bowl'
  order: string[]
  first: number
  startedAt: string
  firstBallAt: string
  teams: {name: string; xi: {
    id: string; name: string; role: string; hand: string; style: string | null
    captain: boolean; vice: boolean; keeper: boolean
  }[]}[]
  openers: string[]
  opener: string
}
export type Recap = {
  cycle: number; result: string; player?: string; ballsLeft?: number
  scores: {team: string; runs: number; wickets: number; legalBalls?: number}[]
}
type Dismissal = {batter: string; kind: string; over: number; fielders: string[]}
let offset = 0
export const serverNow = () => Date.now() + offset
export type Bowl = { m?: number; r: number; b: number; w: number }
type Score = { runs: number; wickets: number; legalBalls: number }
type Patch = {
  bat: Record<string, Bat>
  bowl: Record<string, Bowl>
  active: string[]
  partnership: number[]
  byes?: number
  legByes?: number
  wideBalls?: number
  wd: number
  nb: number
  freeHit: boolean
}
export type Card = Score &
  Patch & {
    number: number
    team?: string
    bowler?: string
    dismissals?: Dismissal[]
    falls: [string, number, number][]
    overs: number[]
    ended: boolean
  }
type Target = { innings: number; over: number } | null
type Shared = {
  toss?: Toss; upcoming?: Toss; previous?: Recap; recap?: Recap
  phase?: 'toss' | 'first' | 'break' | 'second' | 'complete'
  cycle: number; window: Target; result: string | null }
export type Ball = Shared & {
  seq: number
  committedAt?: string
  resumeAt?: string
  score: Score
  patch: Patch
  innings: number
  over: number
  overRuns: number
  ballInOver: number
  legal: boolean
  ended: boolean
  wicket: boolean
  decisions?: string[]
  dismissal?: Dismissal
  milestones?: string[]
  team?: string
  outcome: string
  striker: string
  bowler: string
  batterRuns: number
  extras: number
  extraRuns?: { wd: number; nb: number; byes: number; legByes: number }
  totalRuns: number
  comment?: string
  commentStatus?: 'deterministic' | 'pending' | 'ai' | 'cached' | 'unavailable'
}
export type Match = Shared & {
  serverTime?: string
  battingOrder?: string[]
  previousResult?: string
  cards: Card[]
  lastSeq: number
  balls: Ball[]
  groups?: Groups
}
export function apply(m: Match, b: Ball): Match {
  if (b.seq !== m.lastSeq + 1) return m
  const cards = m.cycle === b.cycle ? [...m.cards] : []
  const c: Card | undefined = cards[b.innings - 1]
  const overs = [...(c?.overs || [])]
  overs[b.over - 1] = b.overRuns
  const falls = [...(c?.falls || [])]
  const battingOrder = b.toss?.order ?? (m.cycle !== b.cycle && m.toss
    ? ['Mumbai Waves','Bengaluru Bulls'] : m.battingOrder)
  if (b.wicket) falls.push([b.dismissal?.batter ?? b.striker, b.score.runs, b.score.legalBalls])
  cards[b.innings - 1] = {
    ...b.score,
    ...b.patch,
    number: b.innings,
    dismissals: b.dismissal ? [...(c?.dismissals ?? []), b.dismissal] : c?.dismissals,
    team: b.team ?? battingOrder?.[b.innings - 1] ?? c?.team,
    ended: b.ended,
    bowler: b.bowler,
    overs,
    falls,
    bat: { ...c?.bat, ...b.patch.bat },
    bowl: { ...c?.bowl, ...b.patch.bowl },
  }
  return {
    cards,
    battingOrder,
    toss: b.toss ?? (m.cycle === b.cycle ? m.toss : undefined),
    // Preserve the completed over notation for the result while the next cycle plays.
    previous: b.previous && b.previous.cycle === m.cycle && m.result
      ? {...b.previous, scores:b.previous.scores.map((s,i)=>({...s,legalBalls:m.cards[i]?.legalBalls}))}
      : b.previous ?? (m.cycle === b.cycle ? m.previous : undefined),
    upcoming: b.upcoming,
    recap: b.recap,
    phase: b.phase,
    previousResult: m.cycle === b.cycle ? m.previousResult : (m.result ?? undefined),
    window: b.window,
    cycle: b.cycle,
    result: b.result,
    lastSeq: b.seq,
    groups: groupBalls(b.cycle, [b], m.cycle === b.cycle ? m.groups : undefined),
    balls: [...(m.cycle === b.cycle ? m.balls.slice(-35) : []), b],
  }
}

type Enrichment = {
  cycle: number
  innings: number
  seq: number
  text?: string
  commentStatus: Ball['commentStatus']
}
export function enrich(m: Match, events: Enrichment[]): Match {
  const eligible = new Map(
    events.filter((e) => e.cycle === m.cycle && e.seq <= m.lastSeq).map((e) => [e.seq, e]),
  )
  if (!eligible.size || !m.groups) return m
  const edits = new Map<number, Ball>()
  for (const overs of m.groups.values())
    for (const rows of overs.values())
      for (const b of rows) {
        const e = eligible.get(b.seq)
        if (!e || e.innings !== b.innings || b.commentStatus === 'ai' || b.commentStatus === 'cached') continue
        if ((e.commentStatus === 'ai' || e.commentStatus === 'cached') && !e.text) continue
        if (e.commentStatus === b.commentStatus && (!e.text || e.text === b.comment)) continue
        edits.set(b.seq, { ...b, comment: e.text || b.comment, commentStatus: e.commentStatus })
      }
  return edits.size
    ? {
        ...m,
        groups: groupBalls(m.cycle, [...edits.values()], m.groups),
        balls: m.balls.map((b) => edits.get(b.seq) ?? b),
      }
    : m
}
export function recoveredBalls(rows: Ball[], next: Match) {
  // Never combine separate innings or cycles. Limit long absences to the latest 120 events.
  return rows
    .filter((b) => b.cycle === next.cycle && b.innings === currentCard(next).number)
    .slice(-120)
}
type Live = { recovered?: Ball[]; match?: Match; status: string; stamp?: number }
const listeners = new Set<() => void>()
let live: Live = { status: 'Connecting' }
function update(change: Partial<Live>, persist = true) {
  live = { ...live, ...change }
  if (persist && change.match && change.stamp) {
    try {
      const m = change.match
      const snapshot = {
        cycle: m.cycle,
        lastSeq: m.lastSeq,
        window: m.window,
        cards: m.cards,
        battingOrder: m.battingOrder,
        previousResult: m.previousResult,
        previous: m.previous, recap: m.recap, toss: m.toss, phase: m.phase, upcoming: m.upcoming,
        result: m.result,
        balls: m.balls,
      }
      localStorage.setItem(
        'public-score-v1',
        JSON.stringify({ match: snapshot, stamp: change.stamp }),
      )
    } catch {
      /* Private mode or storage full. */
    }
  }
  listeners.forEach((f) => f())
}
function subscribe(f: () => void) {
  listeners.add(f)
  return () => {
    listeners.delete(f)
  }
}
export const useLive = () => useSyncExternalStore(subscribe, () => live)
// Keep account, route and form components independent of individual delivery updates.
export const useTeam = () =>
  useSyncExternalStore(subscribe, () => (live.match ? teamOf(currentCard(live.match)) : 'neutral'))
export const useCycle = () => useSyncExternalStore(subscribe, () => live.match?.cycle)
export const useStatus = () => useSyncExternalStore(subscribe, () => live.status)
export const useWindowKey = () =>
  useSyncExternalStore(subscribe, () =>
    [live.match?.cycle, live.match?.window?.innings, live.match?.window?.over].join('/'),
  )
export const refresh = (type: string) => dispatchEvent(new Event('live:' + type))

// Only the current cycle is indexed. Older pages never modify the verified live cursor.
// One delivery in this simulator is a legal ball, a wide or a no-ball.
let historyTask: Promise<void> | undefined
export function fillHistory() {
  if (historyTask) return historyTask
  const snapshot = live.match
  if (!snapshot) return Promise.resolve()
  const { cycle } = snapshot
  const start = snapshot.lastSeq - snapshot.cards.reduce((sum, c) => sum + deliveryCount(c), 0) + 1
  let before = Math.min(
    ...[...(snapshot.groups?.values() || [])].flatMap((overs) =>
      [...overs.values()].map((rows) => rows[0].seq),
    ),
    snapshot.lastSeq + 1,
  )
  historyTask = (async () => {
    while (before > start && live.match?.cycle === cycle) {
      const page = await api<Ball[]>(base + '/recent?before=' + before)
      const rows = page.filter((b) => b.cycle === cycle && b.seq >= start && b.seq < before)
      if (!rows.length || live.match?.cycle !== cycle) break
      const m = live.match
      update({ match: { ...m, groups: groupBalls(cycle, rows, m.groups) } })
      before = rows.at(-1)!.seq
    }
  })().finally(() => {
    historyTask = undefined
  })
  return historyTask
}

export const dismissRecovery = () => update({ recovered: undefined })
export const useRecovered = () => useSyncExternalStore(subscribe, () => live.recovered)
export const useInnings = () => useSyncExternalStore(subscribe, () => live.match?.cards.length)
// A short reconnect replays each missed delivery. After extended sleep or an
// offline reload use the same authoritative snapshot as a first visit.
export function needsSnapshot(state: Live, now: number) {
  return !state.match || !state.stamp || state.stamp > now || now - state.stamp > 300_000
}
export function start() {
  if ('serviceWorker' in navigator && import.meta.env.PROD)
    navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' }).catch(() => {})
  function restore() {
    try {
      const cache = JSON.parse(localStorage.getItem('public-score-v1') || 'null')
      if (cache?.match?.lastSeq !== undefined) {
        cache.match.groups = groupBalls(cache.match.cycle, cache.match.balls)
        update({ ...cache, status: 'Offline · saved score' })
      }
    } catch {}
  }
  if (!navigator.onLine) restore()
  let socket: WebSocket | undefined,
    attempt = 0,
    timer = 0,
    generation = 0
  const retry = () => {
    generation++
    socket?.close()
    clearTimeout(timer)
    if (!live.match) restore()
    update({
      recovered: undefined,
      status: navigator.onLine ? 'Reconnecting' : live.match ? 'Offline · saved score' : 'Offline',
    })
    if (navigator.onLine)
      timer = window.setTimeout(
        connect,
        Math.min(15000, 400 * 2 ** attempt++) * (0.75 + Math.random() / 2),
      )
  }
  async function connect() {
    clearTimeout(timer)
    const id = ++generation
    socket?.close()
    try {
      if (needsSnapshot(live, Date.now())) {
        const sent = Date.now()
        const m = await api<Match>(base + '/snapshot')
        if (id !== generation) return
        if (m.serverTime) offset = Date.parse(m.serverTime) - (sent + Date.now()) / 2
        m.previousResult = m.previous?.result ??
          m.balls.find((b) => b.cycle === m.cycle - 1 && b.result)?.result ?? undefined
        for (const card of m.cards) card.team = m.battingOrder?.[card.number - 1] ?? card.team
        m.balls = m.balls.filter((b) => b.cycle === m.cycle)
        m.groups = groupBalls(m.cycle, m.balls)
        update({ match: m, stamp: Date.now(), recovered: undefined })
      }
      function reconcile(rows: Enrichment[]) {
        if (id !== generation || !live.match) return
        const next = enrich(live.match, rows)
        if (next !== live.match) update({ match: next, stamp: live.stamp })
      }
      const syncComments = () => {
        const m = live.match!
        api<Enrichment[]>(base + '/enrichments?cycle=' + m.cycle + '&through=' + m.lastSeq)
          .then(reconcile)
          .catch(() => {})
      }
      const pending = new Map<number, Ball>()
      let synchronized = false
      let repairing = false
      let replay: Ball[] | undefined = live.status === 'Connecting' ? undefined : []
      function accept(ball: Ball) {
        if (ball.seq <= live.match!.lastSeq) return
        if (pending.size > 128) {
          retry()
          return
        }
        pending.set(ball.seq, ball)
        let m = live.match!
        while (pending.has(m.lastSeq + 1)) {
          const event = pending.get(m.lastSeq + 1)!
          m = apply(m, event)
          if (replay) {
            replay.push(event)
            if (replay.length > 120) replay.shift()
          }
          pending.delete(m.lastSeq)
        }
        if (m !== live.match)
          update(
            {
              match: m,
              stamp: Date.now(),
              recovered: m.cycle === live.match?.cycle ? live.recovered : undefined,
            },
            !replay,
          )
        if (pending.size && !repairing) {
          repairing = true
          api<{ balls: Ball[] }>(base + '/balls?since=' + m.lastSeq)
            .then(({ balls }) => {
              if (id !== generation) return
              balls.forEach(accept)
              repairing = false
              if (pending.size) retry()
            })
            .catch(() => {
              if (id === generation) retry()
            })
        }
      }
      const ws = (socket = new WebSocket(
        location.origin.replace(/^http/, 'ws') +
          '/ws?matchId=demo&ready=1&since=' +
          live.match!.lastSeq,
      ))
      const handshake = window.setTimeout(() => {
        if (id === generation) retry()
      }, 20000)
      ws.onmessage = (e) => {
        if (id !== generation) return
        const data = JSON.parse(e.data)
        if (data.matchId && data.matchId !== 'demo') return
        if (data.type === 'ready') {
          clearTimeout(handshake)
          if (data.lastSeq !== undefined && data.lastSeq !== live.match!.lastSeq) {
            retry()
            return
          }
          synchronized = true
          attempt = 0
          const recovered = replay && recoveredBalls(replay, live.match!)
          replay = undefined
          // Store the public score once per replay, not once per missed ball.
          update({ status: 'Live simulation', recovered, match: live.match, stamp: Date.now() })
          refresh('sync')
          syncComments()
        } else if (data.type === 'ball') {
          if (data.seq <= live.match!.lastSeq || pending.has(data.seq)) return
          // Only a contiguous push on an already synchronized connection is live.
          const fresh = synchronized && live.status === 'Live simulation' && !repairing &&
            !replay && pending.size === 0 && data.seq === live.match!.lastSeq + 1
          const wicket = fresh && data.wicket && data.cycle === live.match?.cycle
          accept(data)
          if (fresh && live.match?.lastSeq === data.seq && !document.hidden)
            dispatchEvent(new CustomEvent('live:delivery', { detail: data.seq }))
          if (wicket && live.match?.lastSeq === data.seq) refresh('new-wicket')
        } else if (data.type === 'commentary') {
          reconcile([data])
        } else if (data.type === 'chat')
          dispatchEvent(new CustomEvent('live:chat', { detail: data.message }))
        else if (data.type === 'comments') {
          syncComments()
          refresh('summary')
        } else {
          if (data.type === 'sync') syncComments()
          refresh(data.type)
        }
      }
      ws.onclose = (e) => {
        clearTimeout(handshake)
        if (id === generation) {
          if (e.code === 1008) {
            try {
              localStorage.removeItem('public-score-v1')
            } catch {}
            update({ match: undefined })
          }
          retry()
        }
      }
    } catch {
      if (id === generation) retry()
    }
  }
  addEventListener('live:retry', connect)
  addEventListener('online', connect)
  addEventListener('offline', retry)
  if (navigator.onLine) connect()
  else if (!live.match) update({ status: 'Offline · no saved score' })
  setInterval(() => {
    if (live.status !== 'Live simulation' || !live.stamp || Date.now() - live.stamp <= 11000) return
    // A server-scheduled presentation can outlast the ordinary idle watchdog.
    // Still recover a quiet connection if the announced delivery fails to arrive.
    const m = live.match
    const resume = m?.phase === 'toss' ? m.toss?.firstBallAt
      : m?.upcoming?.firstBallAt ?? m?.balls.at(-1)?.resumeAt
    if (resume && serverNow() < Date.parse(resume) + 2500) return
    retry()
  }, 4000)
}
