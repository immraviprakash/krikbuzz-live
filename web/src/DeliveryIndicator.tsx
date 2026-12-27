import { useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { deliveryNumber } from './cricket'
import { indicator, moment } from './matchScenes'
import type { Ball } from './live'

function describe(b: Ball) {
  const event = moment(b)
  const e = b.extraRuns
  const runs = (n: number) => n + (n === 1 ? ' run' : ' runs')
  const awarded = (n: number, name: string) => n ? n + ' ' + name + (n === 1 ? '' : 's') : ''
  const split = [
    b.batterRuns && b.batterRuns + ' off the bat',
    e ? awarded(e.wd,'wide') : !b.legal && b.outcome.startsWith('wd') && awarded(b.extras,'wide'),
    e ? awarded(e.nb,'no-ball') : !b.legal && b.outcome.startsWith('nb') && awarded(b.extras,'no-ball'),
    e && awarded(e.byes,'bye'),
    e && awarded(e.legByes,'leg bye'),
  ].filter(Boolean).join(' + ')
  const d = event.kind === 'wicket' && b.dismissal
  const position = b.legal ? deliveryNumber(b) : 'Before ' + deliveryNumber(b)
  const headline = [event.kind !== 'runs' && event.label, runs(b.totalRuns)]
  return [
    headline.filter(Boolean).join(' · '),
    position + ' · ' + b.bowler + ' to ' + b.striker,
    split,
    d && [d.batter + ' ' + d.kind, d.fielders.join(' & ')].filter(Boolean).join(' · '),
    [b.legal ? 'Legal ball' : 'Extra delivery', b.decisions?.includes('FREE_HIT') && 'Free hit',
      b.patch?.freeHit && !b.ended && (b.decisions?.includes('FREE_HIT') ? 'Carries over' : 'Free hit next')].filter(Boolean).join(' · '),
    'Score ' + b.score.runs + '/' + b.score.wickets + ' · Over ' + b.over + ' · ' + runs(b.overRuns),
  ].filter(Boolean) as string[]
}

function Played({ball}: { ball: Ball }) {
  const { value, badge, suffix, colour } = indicator(ball)
  const [open, setOpen] = useState(false)
  const anchor = useRef<HTMLButtonElement>(null)
  const tip = useRef<HTMLSpanElement>(null)
  const id = useId()
  const details = describe(ball)

  useLayoutEffect(() => {
    const button = anchor.current, panel = tip.current
    if (!open || !button || !panel) return
    function dismiss() { setOpen(false) }
    function outside(e: Event) {
      if (!button?.contains(e.target as Node) && !panel?.contains(e.target as Node)) dismiss()
    }
    function escape(e: KeyboardEvent) {
      if (e.key !== 'Escape') return
      e.stopPropagation()
      dismiss()
    }
    function position() {
      const a = button!.getBoundingClientRect(), t = panel!.getBoundingClientRect()
      const w = document.documentElement.clientWidth, h = document.documentElement.clientHeight
      const y = a.top - t.height - 9
      const below = a.bottom + t.height + 9 <= h - 8 && a.top < h / 2
      const x = a.left + (a.width - t.width) / 2
      panel!.style.left = Math.max(8, Math.min(w - t.width - 8, x)) + 'px'
      panel!.style.top = Math.max(8, !below && y >= 8 ? y : Math.min(h - t.height - 8, a.bottom + 9)) + 'px'
    }
    position()
    document.dispatchEvent(new Event('delivery:detail'))
    document.addEventListener('delivery:detail', dismiss)
    document.addEventListener('pointerdown', outside, true)
    document.addEventListener('keydown', escape, true)
    window.addEventListener('scroll', dismiss, true)
    window.addEventListener('resize', position)
    return () => {
      document.removeEventListener('delivery:detail', dismiss)
      document.removeEventListener('pointerdown', outside, true)
      document.removeEventListener('keydown', escape, true)
      window.removeEventListener('scroll', dismiss, true)
      window.removeEventListener('resize', position)
    }
  }, [open])

  return <>
    <button type="button" ref={anchor} className={'indicator ' + colour}
      aria-label={details[1] + ' · ' + details[0]} aria-describedby={open ? id : undefined}
      data-badge={badge} data-suffix={suffix}
      onPointerEnter={e => { if (e.pointerType === 'mouse') setOpen(true) }}
      onPointerLeave={e => { if (e.pointerType === 'mouse') setOpen(false) }}
      onFocus={e => { if (e.currentTarget.matches(':focus-visible')) setOpen(true) }}
      onBlur={() => setOpen(false)}
      onClick={e => setOpen(e.detail === 0 || matchMedia('(hover:hover)').matches || !open)}>
      <span>{value}{suffix && <span>{suffix}</span>}</span>
      {badge && <span className="ball-badge">{badge}</span>}
    </button>
    {open && createPortal(
      <span className="ball-detail" id={id} ref={tip} role="tooltip">
        <b aria-hidden="true">{details[0]}</b>
        {details.slice(1).map((line,i) => <span key={i} aria-hidden={i===0}>{line}</span>)}
      </span>, anchor.current?.closest('dialog') ?? document.body)}
  </>
}

export function DeliveryIndicator({ ball }: { ball?: Ball }) {
  return ball ? <Played ball={ball}/> : <span className="unplayed">–</span>
}
