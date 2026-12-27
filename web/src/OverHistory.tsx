import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { ChartNoAxesColumn, ChevronDown, ChevronLeft, ChevronRight, X } from 'lucide-react'
import {
  clubs,
  completed,
  currentCard,
  deliveryDetail,
  deliveryNumber,
  summarize,
  teamOf,
  type Over,
} from './cricket'
import { fillHistory, useStatus, type Match, type Card } from './live'
import { DeliveryIndicator, Provenance } from './Deliveries'
import { InningsPicker } from './InningsPicker'
import { Insights } from './Insights'

type Selection = { number: number; pinned: boolean; anchor: HTMLButtonElement; innings?: number }
function revealTile(tile: HTMLElement) {
  const strip = tile.parentElement!
  const left = tile.offsetLeft
  const right = left + tile.offsetWidth
  // Move just the timeline. scrollIntoView can also scroll the page behind the preview.
  if (left < strip.scrollLeft || right > strip.scrollLeft + strip.clientWidth) {
    strip.scrollLeft = left - (strip.clientWidth - tile.offsetWidth) / 2
  }
}

function OverTile({
  over: o,
  selected,
  pinned,
  onShow,
  onLeave,
}: {
  over: Over
  selected: boolean
  pinned: boolean
  onShow: (s: Selection) => void
  onLeave: () => void
}) {
  const future = o.runs === undefined
  const four = o.rows.filter((b) => b.batterRuns === 4).length
  const six = o.rows.filter((b) => b.batterRuns === 6).length
  const label =
    'Over ' +
    o.number +
    (future
      ? o.active
        ? ', next'
        : ', not played'
      : ', ' +
        o.runs +
        (o.runs === 1 ? ' run, ' : ' runs, ') +
        o.wickets +
        (o.wickets === 1 ? ' wicket' : ' wickets') +
        (four ? ', ' + four + (four === 1 ? ' four' : ' fours') : '') +
        (six ? ', ' + six + (six === 1 ? ' six' : ' sixes') : '') +
        (o.active ? ', in progress' : !o.complete ? ', incomplete' : ''))
  function show(anchor: HTMLButtonElement, pinned: boolean) {
    if (future) return
    if (pinned || anchor.matches(':focus-visible')) revealTile(anchor)
    onShow({ anchor, pinned, number: o.number })
  }
  return (
    <button
      className={
        'tile' +
        (o.active ? ' current' : '') +
        (o.runs !== undefined && o.runs >= 11 ? ' high' : '')
      }
      data-over={o.number}
      data-pinned={pinned || undefined}
      disabled={future}
      aria-label={label}
      aria-expanded={selected}
      aria-haspopup="dialog"
      onMouseEnter={(e) => {
        if (matchMedia('(hover:hover)').matches) show(e.currentTarget, false)
      }}
      onMouseLeave={onLeave}
      onFocus={(e) => {
        if (e.currentTarget.matches(':focus-visible')) show(e.currentTarget, false)
      }}
      onClick={(e) => show(e.currentTarget, true)}
      onKeyDown={(e) => {
        const tile = e.currentTarget
        const neighbor =
          e.key === 'ArrowLeft'
            ? tile.previousElementSibling
            : e.key === 'ArrowRight'
              ? tile.nextElementSibling
              : null
        if (neighbor instanceof HTMLButtonElement && !neighbor.disabled) {
          e.preventDefault()
          neighbor.focus()
        }
      }}
    >
      {(four > 0 || six > 0) && (
        <span className="boundary-marks" aria-hidden="true">
          {four > 0 && <span>4</span>}
          {six > 0 && <span className="six">6</span>}
        </span>
      )}
      <strong>{o.runs ?? '–'}</strong>
      <span>{o.number}</span>
      {!!o.wickets && <i aria-hidden="true">{o.wickets > 1 ? o.wickets : ''}W</i>}
    </button>
  )
}

function OverDetails({
  selection: s,
  over: o,
  card,
  close,
  cancel,
  leave,
  panel,
}: {
  selection: Selection
  over: Over
  card: Card
  close: (restore?: boolean) => void
  cancel: () => void
  leave: () => void
  panel: RefObject<HTMLDivElement | null>
}) {
  const rows = o.rows,
    last = rows.at(-1)
  const extras = o.known ? rows.reduce((n, b) => n + b.extras, 0) : null
  const [mobile, setMobile] = useState(() => matchMedia('(max-width:720px)').matches)
  useLayoutEffect(() => {
    const el = panel.current!
    function position() {
      const small = matchMedia('(max-width:720px)').matches
      setMobile(small)
      el.style.removeProperty('max-height')
      if (small) {
        el.style.removeProperty('top')
        el.style.removeProperty('left')
        return
      }
      const rect = s.anchor.getBoundingClientRect()
      const viewportHeight = document.documentElement.clientHeight
      const header = document.querySelector('header')!
      const top = Math.min(header.getBoundingClientRect().bottom + 8, viewportHeight / 2)
      const x = Math.max(
        12,
        Math.min(
          document.documentElement.clientWidth - el.offsetWidth - 12,
          rect.left + rect.width / 2 - el.offsetWidth / 2,
        ),
      )
      const gap = 8
      const below = viewportHeight - rect.bottom - gap - 8
      const above = rect.top - top - gap
      const down = below >= el.offsetHeight || above < below
      const available = Math.min(viewportHeight - top - 8, Math.max(140, above, below))
      el.dataset.side = down ? 'below' : 'above'
      el.style.maxHeight = available + 'px'
      el.style.left = x + 'px'
      el.style.top =
        Math.max(
          top,
          Math.min(
            viewportHeight - el.offsetHeight - 8,
            down ? rect.bottom + gap : rect.top - el.offsetHeight - gap,
          ),
        ) + 'px'
    }
    position()
    const onResize = () => {
      if (s.pinned) revealTile(s.anchor)
      position()
    }
    s.anchor.parentElement?.addEventListener('scroll', position)
    window.addEventListener('resize', onResize)
    window.addEventListener('scroll', position)
    return () => {
      s.anchor.parentElement?.removeEventListener('scroll', position)
      window.removeEventListener('resize', onResize)
      window.removeEventListener('scroll', position)
    }
  }, [s.anchor, s.pinned, rows, panel])
  useEffect(() => {
    if (s.pinned) panel.current?.focus({ preventScroll: true })
  }, [s.pinned, mobile, panel])
  return (
    <>
      {mobile && s.pinned && <div className="sheet-scrim" aria-hidden="true" />}
      <div
        className={'over-preview' + (s.pinned ? ' pinned' : '')}
        ref={panel}
        role="dialog"
        tabIndex={-1}
        aria-label={'Over ' + o.number + ' details'}
        onMouseEnter={cancel}
        onMouseLeave={leave}
      >
        <div className="preview-summary">
          <div className="preview-title">
            <div>
              <h3>Over {o.number} · {o.runs} {o.runs === 1 ? 'run' : 'runs'}</h3>
              <small>{clubs[teamOf(card)].name} · Innings {card.number}</small>
            </div>
            {o.known && last && (
              <div className="preview-score">
                <b>{last.score.runs}/{last.score.wickets}</b>
                <small>{o.complete ? 'Score after over' : o.active ? 'Score so far' : 'Innings ended'}</small>
              </div>
            )}
            {mobile && <button aria-label="Close over" title="Close over" onClick={() => close(true)}>
              <X size={18} />
            </button>}
          </div>
        <div className="detail-meta">
          <b>{last?.bowler || 'Bowler unavailable'}</b>
          <span>
            {o.wickets} {o.wickets === 1 ? 'wicket' : 'wickets'} · {extras ?? '—'}{' '}
            {extras === 1 ? 'extra' : 'extras'}
          </span>
        </div>
        </div>
        {o.known && last ? (
            <ol>
              {rows.map((b) => (
                <li key={b.seq}>
                  <small>{deliveryNumber(b)}</small>
                  <DeliveryIndicator ball={b} />
                  <span>
                    {deliveryDetail(b)}
                    {(b.commentStatus === 'ai' || b.commentStatus === 'cached') && (
                      <>
                        {' '}
                        · <Provenance ball={b} />
                      </>
                    )}
                  </span>
                </li>
              ))}
            </ol>
        ) : (
          <p>Complete delivery details unavailable.</p>
        )}
      </div>
    </>
  )
}

export function OverHistory({ m }: { m: Match }) {
  const active = currentCard(m)
  const [tab, change] = useState<number>()
  const [selection, select] = useState<Selection>()
  const innings = selection?.pinned ? selection.innings : tab
  const card = m.cards.find((c) => c.number === innings) ?? active
  const [insights, expand] = useState(false)
  const [mounted, mount] = useState(false)
  const [problem, fail] = useState(false)
  const status = useStatus()
  const strip = useRef<HTMLDivElement>(null),
    panel = useRef<HTMLDivElement>(null)
  const timeout = useRef<number>(0)
  const ignore = useRef(false)
  const [arrows, setArrows] = useState([false, false])
  const buckets = m.groups?.get(card.number)
  const overs = Array.from({ length: 20 }, (_, i) =>
    summarize(card, i + 1, buckets?.get(i + 1) ?? []),
  )
  const selected = selection && overs[selection.number - 1]
  const cancel = () => clearTimeout(timeout.current)
  function leave() {
    cancel()
    timeout.current = window.setTimeout(
      () => select((prev) => (prev?.pinned ? prev : undefined)),
      180,
    )
  }
  function close(restore = false) {
    cancel()
    if (restore && selection) {
      ignore.current = true
      selection.anchor.focus({ preventScroll: true })
      ignore.current = false
    }
    select(undefined)
  }
  function show(s: Selection) {
    if (ignore.current) return
    if (s.pinned && selection?.pinned && selection.anchor === s.anchor) {
      close(true)
      return
    }
    cancel()
    select((prev) => (prev?.pinned && !s.pinned ? prev : { ...s, innings: card.number }))
  }
  useEffect(() => {
    if (status !== 'Live simulation') return
    let stale = false
    fillHistory()
      .then(() => {
        if (!stale) fail(false)
      })
      .catch(() => {
        if (!stale) fail(true)
      })
    return () => {
      stale = true
    }
  }, [status, m.cycle])
  useLayoutEffect(() => {
    cancel()
    select(undefined)
  }, [card.number])
  useEffect(() => {
    if (!selection) return
    function outside(e: Event) {
      const target = e.target as Node
      if (panel.current?.contains(target) || selection?.anchor.contains(target)) return
      if (e.type === 'pointerdown' && strip.current?.contains(target)) return
      close()
    }
    function key(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        e.preventDefault()
        close(true)
      }
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('focusin', outside)
    document.addEventListener('keydown', key)
    return () => {
      cancel()
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('focusin', outside)
      document.removeEventListener('keydown', key)
    }
  }, [selection])
  function updateArrows() {
    const el = strip.current
    if (!el) return
    const left = el.scrollLeft > 1
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 1
    setArrows((old) => (old[0] === left && old[1] === right ? old : [left, right]))
  }
  const currentIndex = card.ended
    ? Math.max(0, card.overs.length - 1)
    : Math.min(19, completed(card))
  useLayoutEffect(() => {
    const el = strip.current!
    function revealCurrent() {
      if (!el.contains(document.activeElement) && !panel.current) {
        const tile = el.children[currentIndex] as HTMLElement
        el.scrollLeft = tile.offsetLeft - el.clientWidth * 0.65
      }
      updateArrows()
    }
    revealCurrent()
    const observer = new ResizeObserver(revealCurrent)
    observer.observe(el)
    return () => observer.disconnect()
  }, [card.number, currentIndex])
  function shift(dir: number) {
    close()
    strip.current?.scrollBy({ left: dir * strip.current.clientWidth * 0.8 })
  }
  return (
    <section className="over-history" data-team={teamOf(card)} aria-label="Over history">
      <div className="timeline-head">
        <h2>Over history</h2>
        {m.cards.length > 1 && (
          <InningsPicker cards={m.cards} current={card} live={status === 'Live simulation'}
            onChange={change} />
        )}
        <button
          className="insights-button"
          aria-expanded={insights}
          aria-controls="match-insights"
          onClick={() => {
            const reduced = document.documentElement.dataset.reduce === 'true' ||
              matchMedia('(prefers-reduced-motion: reduce)').matches
            mount(!insights || !reduced)
            expand(!insights)
          }}
        >
          <ChartNoAxesColumn size={16} />
          Match insights
          <ChevronDown size={14} />
        </button>
        {arrows.some(Boolean) && (
          <div className="strip-arrows">
            <button title="Earlier overs" disabled={!arrows[0]} aria-label="Earlier overs" onClick={() => shift(-1)}>
              <ChevronLeft size={17} />
            </button>
            <button title="Later overs" disabled={!arrows[1]} aria-label="Later overs" onClick={() => shift(1)}>
              <ChevronRight size={17} />
            </button>
          </div>
        )}
      </div>
      <div className="over-strip" ref={strip} onScroll={updateArrows}>
        {overs.map((o) => (
          <OverTile
            key={o.number}
            over={o}
            selected={selection?.number === o.number}
            pinned={!!selection?.pinned && selection.number === o.number}
            onShow={show}
            onLeave={leave}
          />
        ))}
      </div>
      {problem && (
        <small>
          Some delivery details are unavailable.{' '}
          <button
            className="link"
            onClick={() =>
              fillHistory()
                .then(() => fail(false))
                .catch(() => fail(true))
            }
          >
            Retry
          </button>
        </small>
      )}
      {selection && selected && (
        <OverDetails
          selection={selection}
          over={selected}
          close={close}
          card={card}
          panel={panel}
          cancel={cancel}
          leave={leave}
        />
      )}
      <div id="match-insights" className="insights-reveal" inert={!insights}
        onTransitionEnd={(e) => {
          if (!insights && e.target === e.currentTarget && e.propertyName === 'grid-template-rows') mount(false)
        }}>
        <div>{mounted && <Insights card={card} m={m} />}</div>
      </div>
    </section>
  )
}
