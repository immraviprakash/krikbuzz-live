import { memo, useLayoutEffect, useRef, useState } from 'react'
import { ArrowUp, ChevronDown } from 'lucide-react'
import type { Ball, Card, Match } from './live'
import {
  clubs,
  teamOf,
  deliveryNumber,
  matchesFilter,
  outcome,
  deliveryDetail,
  treatment,
  type Filter,
} from './cricket'
import { DeliveryMoment } from './Broadcast'
import { DeliveryIndicator } from './DeliveryIndicator'
import { overSlots } from './over'

export { DeliveryIndicator }

export function OverSequence({ c, rows, broadcast=false }: { c: Card; rows: Ball[]; broadcast?:boolean }) {
  const [seq,show]=useState<number>()
  useLayoutEffect(()=>{
    if (!broadcast) return
    function receive(e:Event){ show((e as CustomEvent<number>).detail) }
    window.addEventListener('live:delivery',receive)
    return ()=>window.removeEventListener('live:delivery',receive)
  },[broadcast])
  const latest = rows.at(-1)
  const slots = overSlots(rows)
  const track = useRef<HTMLOListElement>(null)
  useLayoutEffect(()=>{
    // Even an exceptional run of extras must not move the cards below the score.
    if (broadcast && track.current && slots.length>12) track.current.scrollTop=track.current.scrollHeight
  },[broadcast,slots.length,latest?.seq])
  const runs = latest?.overRuns ?? c.overs.at(-1) ?? 0
  const complete = c.ended || (c.legalBalls > 0 && c.legalBalls === c.overs.length * 6)
  return (
    <div className="sequence">
      <div className="row">
        <h2>
          {complete ? 'Last over' : 'This over'} · {latest?.over ?? (c.overs.length || 1)}
        </h2>
        <span>
          {runs} {runs === 1 ? 'run' : 'runs'}
        </span>
      </div>
      <ol ref={track} className="balls" aria-label="Over deliveries" data-count={Math.min(8,slots.length)}>
        {slots.map(({ ball, position }) => {
          const description = ball ? outcome(ball) : 'Not bowled'
          return (
            <li
              data-latest={ball && ball===latest ? true:undefined}
              key={ball?.seq ?? 'slot-' + position}
              className={!complete && !ball && position === c.legalBalls % 6 + 1 ? 'next-slot' : ''}
              aria-label={(ball && !ball.legal ? 'Extra before ball ' : 'Ball ') + position + ', ' + description}
            >
              <DeliveryIndicator ball={ball} />
            </li>
          )
        })}
      </ol>
      {broadcast && latest && latest.seq===seq && !latest.ended && <DeliveryMoment key={seq} ball={latest}/>}
    </div>
  )
}
export function Provenance({ ball: b }: { ball: Ball }) {
  const label = b.commentStatus === 'cached' ? 'Cached AI wording' :
    b.commentStatus === 'ai'
      ? 'AI assisted'
      : b.commentStatus === 'pending'
        ? 'AI pending'
        : b.commentStatus === 'unavailable'
          ? 'AI unavailable · Verified facts'
          : 'Verified facts'
  return <small className="provenance">{label}</small>
}
export const Delivery = memo(function Delivery({
  ball: b,
  latest = false,
}: {
  ball: Ball
  latest?: boolean
}) {
  return (
    <div data-delivery={b.seq} className={'delivery' + (latest ? ' newest' : '')}>
      <span className="muted">{deliveryNumber(b)}</span>
      <span>
        {!b.legal && <DeliveryIndicator ball={b} />}
        <strong className={treatment(b)}>{outcome(b)}</strong>
        <span className="sep"> · </span>
        {deliveryDetail(b)}
        {b.decisions?.map(d => <small key={d} className="umpire">{d.replace('_',' ')}</small>)}
        {(latest || b.commentStatus === 'ai' || b.commentStatus === 'cached' || b.commentStatus === 'pending') && (
          <Provenance ball={b} />
        )}
      </span>
      {latest && <small>Latest</small>}
    </div>
  )
})
export function Deliveries({ rows }: { rows: Ball[] }) {
  return rows.map((b) => <Delivery key={b.seq} ball={b} />)
}

const OverRows = memo(function OverRows({
  rows,
  filter,
  latest,
}: {
  rows: Ball[]
  filter: Filter
  latest?: number
}) {
  const visible = (
    filter === 'All deliveries' ? rows.slice() : rows.filter((b) => matchesFilter(b, filter))
  ).reverse()
  const last = rows.at(-1)!
  if (!visible.length) return null
  return (
    <>
      {visible.map((b) => (
        <Delivery key={b.seq} ball={b} latest={latest === b.seq} />
      ))}
      {last.legal && last.ballInOver === 6 && (
        <p className="over-note">
          End of over {last.over} · {last.overRuns} {last.overRuns === 1 ? 'run' : 'runs'} ·{' '}
          {last.score.runs}/{last.score.wickets}
        </p>
      )}
    </>
  )
})

function InningsFeed({
  m,
  card,
  filter,
  active,
}: {
  m: Match
  card: Card
  filter: Filter
  active: boolean
}) {
  const buckets = m.groups?.get(card.number)
  const numbers = Array.from({ length: card.overs.length }, (_, i) => card.overs.length - i)
  const rows = numbers.flatMap((n) => {
    const values = buckets?.get(n)
    return values?.length &&
      (filter === 'All deliveries' || values.some((b) => matchesFilter(b, filter)))
      ? [
          <OverRows
            key={n}
            rows={values}
            filter={filter}
            latest={active && n === card.overs.length ? m.lastSeq : undefined}
          />,
        ]
      : []
  })
  return rows.length ? (
    <>{rows}</>
  ) : (
    <p className="muted py-3">
      {!card.overs.length
        ? 'Waiting for the first ball'
        : filter === 'All deliveries'
          ? 'No deliveries available.'
          : 'No ' + filter.toLowerCase() + ' in the available deliveries.'}
    </p>
  )
}
export function Feed({ m, c }: { m: Match; c: Card }) {
  const [filter, choose] = useState<Filter>('All deliveries')
  const view = useRef<HTMLDivElement>(null)
  const [reading, setReading] = useState(false)
  const previous = useRef<HTMLDetailsElement>(null)
  const lastCard = useRef(c.number)
  const anchor = useRef<{ seq: string; offset: number } | null>(null)
  function remember() {
    const el = view.current!
    setReading(el.scrollTop > 32)
    const top = el.getBoundingClientRect().top
    const first =
      el.scrollTop > 32 &&
      Array.from(el.querySelectorAll<HTMLElement>('[data-delivery]')).find(
        (n) => n.getBoundingClientRect().bottom > top,
      )
    anchor.current = first
      ? { seq: first.dataset.delivery!, offset: first.getBoundingClientRect().top - top }
      : null
  }
  function jump() {
    anchor.current = null
    view.current!.scrollTop = 0
    setReading(false)
  }
  useLayoutEffect(() => {
    const a = anchor.current,
      el = view.current!
    if (lastCard.current !== c.number) {
      lastCard.current = c.number
      if (a && previous.current) previous.current.open = true
    }
    if (!a) return
    const row = el.querySelector<HTMLElement>('[data-delivery="' + a.seq + '"]')
    if (row)
      el.scrollTop += row.getBoundingClientRect().top - el.getBoundingClientRect().top - a.offset
  }, [m.groups, c.number])
  return (
    <section className="feed">
      <div className="row feed-head">
        <h2>Live commentary</h2>
        {reading && (
          <button className="link" onClick={jump}>
            <ArrowUp size={14} />
            Jump to latest
          </button>
        )}
      </div>
      <div className="filters" aria-label="Commentary filter" role="group">
        {(['All deliveries', 'Boundaries', 'Wickets'] as const).map((f) => (
          <button
            key={f}
            aria-pressed={f === filter}
            onClick={() => {
              jump()
              choose(f)
            }}
          >
            {f}
          </button>
        ))}
      </div>
      <div
        tabIndex={0}
        ref={view}
        className="feed-list"
        aria-label="Delivery history"
        role="region"
        onScroll={remember}
      >
        <InningsFeed m={m} card={c} filter={filter} active />
        {m.cards
          .filter((card) => card.number !== c.number)
          .map((card) => (
            <details key={card.number} ref={previous} onToggle={remember}>
              <summary>
                {clubs[teamOf(card)].name} · Previous innings <ChevronDown size={16} />
              </summary>
              <InningsFeed m={m} card={card} filter={filter} active={false} />
            </details>
          ))}
      </div>
    </section>
  )
}
