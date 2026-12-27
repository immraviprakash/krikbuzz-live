import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { ChevronRight } from 'lucide-react'
import { clubs, currentCard, opposing, projection, resultText, teamOf } from './cricket'
import { Broadcast, LivePresentation, useScene } from './Broadcast'
import { chaseSide } from './matchScenes'
import { TossInfo, TossPoster } from './Toss'
import { useLive, type Match, type Card } from './live'
import { FloatingScore } from './FloatingScore'
import { Emblem } from './Emblem'
import { Feed, OverSequence } from './Deliveries'
import { OverHistory } from './OverHistory'

export const overs = (b: number) => Math.floor(b / 6) + '.' + (b % 6)
export const rate = (r: number, b: number, f = 6) => (b ? ((f * r) / b).toFixed(2) : '—')
const score = (c: Card) => c.runs + '/' + c.wickets

// Trigger a color cue on updates only. No element remount or width animation.
function LiveValue({ value }: { value: string }) {
  const ref = useRef<HTMLSpanElement>(null)
  const previous = useRef(value)
  useEffect(() => {
    const changed = previous.current !== value
    previous.current = value
    if (
      !changed ||
      document.documentElement.dataset.reduce === 'true' ||
      matchMedia('(prefers-reduced-motion: reduce)').matches
    )
      return
    ref.current?.animate([{ color: 'var(--ink)' }, { color: 'currentColor' }], {
      duration: 190,
      easing: 'ease-out',
    })
  }, [value])
  return <span ref={ref}>{value}</span>
}

// A preview is not a delivery or a change of active cycle. Predictions, history
// and chat continue to use the real match until its successor's first event.
function preview(m: Match): Card {
  const info=m.upcoming!
  return {number:1, team:info.order[0], runs:0, wickets:0, legalBalls:0, wd:0, nb:0,
    freeHit:false, ended:false, falls:[], overs:[], partnership:[0,0], bowl:{},
    bowler:info.opener, active:info.openers,
    bat:Object.fromEntries(info.openers.map(n => [n,{r:0,b:0,four:0,six:0,out:null}]))}
}

export function Score({ compact = false }: { compact?: boolean }) {
  const { match, status, stamp } = useLive()
  const m = match!
  const live = status === 'Live simulation'
  const {intro,poster,chase} = useScene(m,live && !compact)
  const next = !!intro && !!m.upcoming
  const c:Card = next ? preview(m) : chase ? {
    ...currentCard(m), number:2, team:clubs[chaseSide(m)].name, runs:0,wickets:0,
    legalBalls:0,overs:[],ended:false,freeHit:false
  } : currentCard(m),
    team = teamOf(c),
    side = clubs[team],
    projected = projection(c)
  const other = next ? undefined : m.cards.find((v) => v.number !== c.number)
  const waiting = other ? teamOf(other) : opposing(team)
  const rival = waiting === 'neutral' ? 'Opposition' : clubs[waiting].name
  const left = 120 - c.legalBalls,
    goal = (other?.runs ?? c.runs) + 1,
    need = goal - c.runs
  const summary =
    (intro && intro.order[0] + " bat first") ||
    (m.result && resultText(m.result)) ||
    (c.ended
      ? 'Innings break · ' +
        (waiting === 'neutral' ? 'Opposition' : clubs[waiting].short) +
        ' need ' +
        goal
      : other
        ? side.short + ' need ' + need + ' from ' + left + (left === 1 ? ' ball' : ' balls')
        : left + (left === 1 ? ' ball' : ' balls') + ' left in the innings')
  const [sticky, set] = useState(false)
  const block = useRef<HTMLElement>(null)
  useEffect(() => {
    const header = document.querySelector('header')!
    let observer: IntersectionObserver
    const resize = new ResizeObserver(() => {
      observer?.disconnect()
      const edge = header.offsetHeight
      block.current?.parentElement?.style.setProperty('--header-height', edge + 'px')
      observer = new IntersectionObserver(
        ([entry]) => set(entry.boundingClientRect.bottom <= edge),
        {
          rootMargin: '-' + edge + 'px 0px 0px 0px',
        },
      )
      if (block.current) observer.observe(block.current)
    })
    resize.observe(header)
    return () => {
      resize.disconnect()
      observer?.disconnect()
    }
  }, [compact])
  const finished = live && !!m.result && !next
  const label = (
    <div className="status" role="status">
      <span className={live && !finished ? 'dot' : 'dot stale'} />
      <b className={live && !finished ? 'live-tag' : undefined}
        title={live ? 'Simulated T20 match' : undefined}>
        {intro ? 'Toss' : finished ? 'Completed' : live ? (
          <>Live<span className="sr-only"> simulation</span></>
        ) : status}
      </b>
      {!compact && <span>· &nbsp; T20 &nbsp; · &nbsp; Bengaluru</span>}
      {!live && stamp && <span> · Last updated {new Date(stamp).toLocaleTimeString()}</span>}
      {!compact && !intro && !c.ended && <span>· {c.legalBalls < 36 ? 'Powerplay' : c.legalBalls < 90 ? 'Middle overs' : 'Death overs'}</span>}
      {!compact && !intro && m.previousResult && c.number === 1 && c.legalBalls < 6 && (
        <span className="previous-score">Previous match · {resultText(m.previousResult)}</span>
      )}
    </div>
  )
  const line = (
    <div className="score-line">
      <Emblem team={team} />
      <b>{side.name}</b>
      <strong>
        <LiveValue value={score(c)} />
      </strong>{' '}
      <span>({overs(c.legalBalls)})</span>
    </div>
  )
  return (
    <>
      <section
        ref={block}
        className={compact ? 'context-row' : 'scoreboard'}
        aria-label="Live score"
        data-seq={m.lastSeq}
        data-team={team}
      >
        {poster && <Broadcast key={m.cycle+'-'+m.lastSeq} m={m} poster={poster}/>}
        {intro && <TossPoster key={intro.cycle} info={intro} />}
        {label}
        {compact ? (
          <>
            {line}
            <span className="context-equation" role={m.result ? 'status' : undefined}>
              {summary}
            </span>
          </>
        ) : (
          <div className="score-grid">
            <div className="team-block">
              <h1>
                <Emblem team={team} />
                {side.name}
              </h1>
              <div className="total">
                <strong className={score(c).length > 5 ? 'long-score' : ''}>
                  <LiveValue value={score(c)} />
                </strong>
                <span>({overs(c.legalBalls)})</span>
              </div>
              <div className="opponent">
                <Emblem team={waiting} />
                {rival}{' '}
                <span>
                  {other ? score(other) + ' (' + overs(other.legalBalls) + ')' : 'Yet to bat'}
                </span>
              </div>
            </div>
            <div className="equation">
              <p role={m.result ? 'status' : undefined}>{summary}</p>
              <div className="rates">
                <span title="Current run rate">
                  CRR <b>{rate(c.runs, c.legalBalls)}</b>
                </span>
                {other && !c.ended ? (
                  <span title="Required run rate">
                    RRR <b>{rate(need, left)}</b>
                  </span>
                ) : (
                  !c.ended && (
                    <span>
                      Projected <b>{projected ?? '—'}</b>
                    </span>
                  )
                )}
              </div>
              {c.ended && !m.result && <small className="target">120 balls · Required rate {rate(goal,120)}</small>}
              {other && !c.ended && <small className="target">Target {goal}{c.freeHit && <b className="free-next"> · Free hit next</b>}</small>}
              {!other && !c.ended && (
                <small className="projected">
                  {c.freeHit ? <b className="free-next">Free hit next</b> : projected === null
                    ? 'Projection starts after a legal ball'
                    : 'Estimated total at the current run rate'}
                </small>
              )}
            </div>
            <OverSequence broadcast c={c} rows={next || chase ? [] : m.groups?.get(c.number)?.get(c.overs.length) ?? []} />
          </div>
        )}
      </section>
      {live && !compact && <LivePresentation m={m}/>}
      <FloatingScore visible={sticky} summary={summary} team={side.name} emblem={team}
        score={score(c)} overs={overs(c.legalBalls)}
        status={intro ? 'Toss' : finished ? 'Completed' : live ? 'Live' : status} />
    </>
  )
}
export function Batting({ c, full = false }: { c: Card; full?: boolean }) {
  const players:string[]=clubs[teamOf(c)].players
  return (
    <div className="scroll" tabIndex={0} role="region" aria-label="Batting figures">
      <table className={full ? 'batting full' : 'batting'}>
        <thead>
          <tr>
            <th>Batter</th>
            {full && <th>Dismissal</th>}
            <th>R</th>
            <th>B</th>
            <th>4s</th>
            <th>6s</th>
            <th>SR</th>
          </tr>
        </thead>
        <tbody>
          {(full ? Object.keys(c.bat).sort((a,b) => players.indexOf(a)-players.indexOf(b)) : c.active || []).map((name) => {
            const p = c.bat[name]
            return (
              <tr key={name} className={p.out ? 'dismissed' : c.active?.includes(name) ? 'at-crease' : undefined}>
                <th>
                  {name}
                  {full && p.out && <span className="out-label"> (Out)</span>}
                  {!c.ended && !p.out && name === c.active?.[0] && (
                    <span className="strike" title="On strike">
                      <svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true" fill="currentColor">
                        <path d="m2 16 10-10 6 6L8 22a2 2 0 0 1-3 0l-3-3a2 2 0 0 1 0-3Z"/>
                        <path d="m16 8 6-6" stroke="currentColor" strokeWidth="3" strokeLinecap="round"/>
                      </svg>
                      <span className="sr-only"> on strike</span>
                    </span>
                  )}
                  {full && <small className={'mobile-dismissal' + (p.out ? '' : ' unbeaten')}>{p.out || 'not out'}</small>}
                </th>
                {full && <td>{p.out || <span className="unbeaten">not out</span>}</td>}
                <td>{p.r}</td>
                <td>{p.b}</td>
                <td>{p.four}</td>
                <td>{p.six}</td>
                <td>{rate(p.r, p.b, 100)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
export function Bowling({
  c,
  full = false,
  maidens,
}: {
  c: Card
  full?: boolean
  maidens?: Map<string, number>
}) {
  return (
    <table className="bowling">
      <thead>
        <tr>
          <th>Bowler</th>
          <th>O</th>
          {full && (
            <th title="Maidens" aria-label="Maidens">
              M
            </th>
          )}
          <th>R</th>
          <th>W</th>
          <th>Econ</th>
        </tr>
      </thead>
      <tbody>
        {(full ? Object.keys(c.bowl) : c.bowler ? [c.bowler] : []).map((n) => {
          const p = c.bowl[n] ?? { b: 0, r: 0, w: 0 }
          return (
            <tr key={n}>
              <th>
                {n}
                {!full && (
                  <svg className="bowler-mark" viewBox="0 0 20 20" aria-hidden="true">
                    <circle cx="10" cy="10" r="9" fill="currentColor" />
                    <path d="M3 15Q12 13 15 3M5 17Q14 15 17 5" fill="none"
                      stroke="var(--paper)" strokeWidth="1.35" strokeDasharray="2 1" />
                  </svg>
                )}
              </th>
              <td>{overs(p.b)}</td>
              {full && <td>{maidens ? (maidens.get(n) ?? 0) : '—'}</td>}
              <td>{p.r}</td>
              <td>{p.w}</td>
              <td>{rate(p.r, p.b)}</td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}
export function Home({ children }: { children: ReactNode }) {
  const {match, status} = useLive()
  const m = match!
  const {intro} = useScene(m,status === 'Live simulation')
  const c = intro && m.upcoming ? preview(m) : currentCard(m)
  return (
    <>
      {intro ? <section className="panel pre-match">
        <h2>Match {intro.cycle} · Awaiting the first ball</h2>
        <TossInfo info={intro}/>
        {m.result && <Link className="link" to="/scorecard">Match {m.cycle} · {resultText(m.result)}
          {m.recap?.player && ' · Player of the Match: ' + m.recap.player}</Link>}
      </section> : <OverHistory key={m.cycle} m={m} />}
      <div className="home">
        <div className="sheet">
          <section className="players">
            <div className="row">
              <h2>{c.ended ? 'Innings complete' : 'At the crease'}</h2>
              <Link className="link" to="/scorecard">
                Full scorecard <ChevronRight size={15} />
              </Link>
            </div>
            {c.ended ? (
              <p>
                {clubs[teamOf(c)].short} finish on {score(c)} in {overs(c.legalBalls)} overs
              </p>
            ) : !c.active?.length ? (
              <p>Waiting for the first ball</p>
            ) : (
              <>
                <Batting c={c} />
                <p className="part">
                  Partnership <b>{c.partnership[0]}</b> ({c.partnership[1]}{' '}
                  {c.partnership[1] === 1 ? 'ball' : 'balls'}) {c.freeHit && ' · Free hit'}
                </p>
                <Bowling c={c} />
              </>
            )}
          </section>
          {!intro && <Feed key={m.cycle} m={m} c={c} />}
        </div>
        <aside className="sheet">{children}</aside>
      </div>
    </>
  )
}
