import { useLayoutEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { Minimize2, Maximize2, RotateCcw } from 'lucide-react'
import { Emblem } from './Emblem'
import type { Team } from './cricket'
import './floating-score.css'

type Position = { x: number; y: number }
type Props = {
  visible: boolean
  score: string
  overs: string
  team: string
  emblem: Team
  summary: string
  status: string
}
const key = 'krikbuzz.score-position'
const origin = { x: 1, y: 1 }
const clamp = (v: number, max = 1) => Math.min(max, Math.max(0, v))

function preference() {
  try {
    const p = JSON.parse(localStorage.getItem(key) || 'null')
    if (Number.isFinite(p?.x) && Number.isFinite(p?.y)) return { x: clamp(p.x), y: clamp(p.y) }
  } catch { /* Position is optional in private browsing. */ }
  return { ...origin }
}

export function FloatingScore({ visible, score, overs, team, emblem, summary, status }: Props) {
  const widget = useRef<HTMLElement>(null)
  const [position] = useState(preference)
  const [mini, minimize] = useState(false)
  const drag = useRef<{ id: number; start: Position; offset: Position } | null>(null)
  const moved = useRef(false)
  const [tip, showTip] = useState<'return' | 'size' | 'reset' | null>(null)
  const lastTip = useRef(tip)
  useLayoutEffect(() => {
    if (tip) lastTip.current = tip
  }, [tip])
  const label = tip ?? lastTip.current
  const sizeLabel = mini ? 'Expand' : 'Minimise'

  function hint(name: NonNullable<typeof tip>) {
    return {
      onPointerEnter: (e: React.PointerEvent) => {
        if (e.pointerType === 'mouse' && !drag.current) showTip(name)
      },
      onPointerLeave: () => showTip(null),
      onFocus: (e: React.FocusEvent) => {
        if (e.currentTarget.matches(':focus-visible')) showTip(name)
      },
      onBlur: () => showTip(null),
    }
  }

  useLayoutEffect(() => {
    if (!tip) return
    const dismiss = (e: KeyboardEvent) => { if (e.key === 'Escape') showTip(null) }
    document.addEventListener('keydown', dismiss)
    return () => document.removeEventListener('keydown', dismiss)
  }, [tip])
  const place = useRef<(point?: Position, save?: boolean) => void>(() => {})

  useLayoutEffect(() => {
    if (!visible) return
    const el = widget.current!
    // Cancel native fling recognition only on the drag surface. A fast swipe
    // can otherwise consume the following tap on a control in Chromium.
    const link = el.querySelector('a')!
    const preventFling = (event: TouchEvent) => {
      if (event.cancelable && event.touches.length === 1) event.preventDefault()
    }
    link.addEventListener('touchmove', preventFling, { passive: false })
    const header = document.querySelector('header')!
    const viewport = window.visualViewport
    let frame = 0
    // Store fractions of the available travel, independent of zoom and widget size.
    function layout(point?: Position, save = false) {
      const safe = getComputedStyle(el)
      el.style.maxWidth = Math.max(0, (viewport?.width || innerWidth) - 24) + 'px'
      const left = (viewport?.offsetLeft || 0) + parseFloat(safe.marginLeft)
      const top = Math.max(header.getBoundingClientRect().bottom, viewport?.offsetTop || 0) + 8
      const w = el.offsetWidth, h = el.offsetHeight
      const dx = Math.max(0, (viewport?.width || innerWidth) - w - parseFloat(safe.marginRight) - parseFloat(safe.marginLeft))
      const dy = Math.max(0, (viewport?.height || innerHeight) + (viewport?.offsetTop || 0) - top - h - parseFloat(safe.marginBottom))
      let x = point ? clamp(point.x - left, dx) : position.x * dx
      let y = point ? clamp(point.y - top, dy) : position.y * dy
      if (save) {
        position.x = dx ? x / dx : position.x
        position.y = dy ? y / dy : position.y
        try { localStorage.setItem(key, JSON.stringify(position)) } catch { /* in-memory only */ }
      }
      if (!drag.current) {
        if (innerWidth <= 560) x = x < dx / 2 ? 0 : dx
        const controls = Array.from(document.querySelectorAll(
          '.predict .choices, .predict .primary, .predict-login, .field, .suggestions, .filters, .guidelines, .stands summary, .innings-tabs, .timeline-head, .over-strip'
        ), node => node.getBoundingClientRect())
        const free = (a: number, b: number) => !controls.some(r =>
          r.width && r.right > left+a && r.left < left+a+w && r.bottom > top+b && r.top < top+b+h)
        if (!free(x, y)) {
          const other = x < dx / 2 ? dx : 0
          const candidates = [[other,y],[x,0],[other,0],[x,dy],[other,dy]]
          for (const r of controls) {
            candidates.push([x,clamp(r.top-top-h-6,dy)], [x,clamp(r.bottom-top+6,dy)])
          }
          const distance = ([a,b]: number[]) => (a-x)**2 + (b-y)**2
          const fallback = candidates.filter(([a,b]) => free(a,b))
            .sort((a,b) => distance(a)-distance(b))[0]
          if (fallback) [x,y] = fallback
        }
      }
      if (!drag.current) el.dataset.tipBelow = String(y < 44)
      el.style.transform = 'translate3d(' + Math.round(left+x-parseFloat(safe.marginLeft)) + 'px,' + Math.round(top+y) + 'px,0)'
    }
    place.current = layout
    const refresh = () => {
      if (!frame) frame = requestAnimationFrame(() => {
        frame = 0
        if (!drag.current) layout()
      })
    }
    layout()
    const observer = new ResizeObserver(refresh)
    observer.observe(header)
    observer.observe(el)
    observer.observe(document.querySelector('main')!)
    window.addEventListener('scroll', refresh)
    window.addEventListener('resize', refresh)
    viewport?.addEventListener('resize', refresh)
    viewport?.addEventListener('scroll', refresh)
    return () => {
      drag.current = null
      delete el.dataset.dragging
      showTip(null)
      link.removeEventListener('touchmove', preventFling)
      cancelAnimationFrame(frame)
      observer.disconnect()
      window.removeEventListener('scroll', refresh)
      window.removeEventListener('resize', refresh)
      viewport?.removeEventListener('resize', refresh)
      viewport?.removeEventListener('scroll', refresh)
    }
  }, [visible, position, mini])

  function cancelDrag() {
    if (!drag.current) return
    drag.current = null
    delete widget.current!.dataset.dragging
    place.current()
  }

  return (
    <aside ref={widget} className="floating-score" aria-label="Floating score"
      inert={!visible} data-mini={mini} data-team={emblem}>
      <Link to="/" draggable={false} className="floating-link" {...hint('return')}
        aria-label={team + ' ' + score + ' (' + overs + ') ' + status + '. ' + summary + '. Return to match'}
        aria-description="Use arrow keys to move the scoreboard. Shift plus an arrow moves to the edge."
        onPointerDown={e => {
          if (!e.isPrimary || e.button !== 0 || drag.current) return
          showTip(null)
          moved.current = false
          const r = widget.current!.getBoundingClientRect()
          e.currentTarget.setPointerCapture(e.pointerId)
          drag.current = {
            id: e.pointerId, start: { x: e.clientX, y: e.clientY },
            offset: { x: e.clientX - r.left, y: e.clientY - r.top },
          }
        }}
        onPointerMove={e => {
          const d = drag.current
          if (d?.id !== e.pointerId) return
          if (!moved.current) {
            if (Math.hypot(e.clientX - d.start.x, e.clientY - d.start.y) < 6) return
            moved.current = true
            widget.current!.dataset.dragging = 'true'
          }
          place.current({ x: e.clientX - d.offset.x, y: e.clientY - d.offset.y })
        }}
        onPointerUp={e => {
          const d = drag.current
          if (d?.id !== e.pointerId) return
          drag.current = null
          delete widget.current!.dataset.dragging
          moved.current ||= Math.hypot(e.clientX - d.start.x, e.clientY - d.start.y) >= 6
          if (moved.current) place.current({ x: e.clientX - d.offset.x, y: e.clientY - d.offset.y }, true)
        }}
        onLostPointerCapture={cancelDrag}
        onPointerCancel={cancelDrag}
        onClick={e => {
          // Pointer capture sends the post-drag click back to this link, even outside it.
          if (moved.current && e.detail !== 0) e.preventDefault()
          else window.scrollTo(0, 0)
        }}
        onKeyDown={e => {
          const arrows: Record<string, number[]> = {
            ArrowLeft: [-1,0], ArrowRight: [1,0], ArrowUp: [0,-1], ArrowDown: [0,1],
          }
          const move = arrows[e.key]
          if (!move) return
          e.preventDefault()
          const r = widget.current!.getBoundingClientRect()
          const step = e.shiftKey || (innerWidth <= 560 && move[0]) ? Math.max(innerWidth, innerHeight) : 32
          place.current({x:r.left+step*move[0], y:r.top+step*move[1]}, true)
        }}>
        <span className="floating-name"><Emblem team={emblem} />{team}</span>
        <span className="floating-line">{mini && <Emblem team={emblem} />}<b>{score}</b> ({overs})
          <small><i className={status === 'Live' ? 'dot' : 'dot stale'} />{status}</small>
        </span>
        <span className="floating-summary">{summary}</span>
      </Link>
      <div>
        <button {...hint('size')} aria-label={sizeLabel + ' score'}
          onClick={() => minimize(!mini)}>{mini ? <Maximize2 size={16}/> : <Minimize2 size={16}/>}</button>
        <button {...hint('reset')} aria-label="Reset score position"
          onClick={() => { showTip(null); Object.assign(position, origin); place.current(); try { localStorage.removeItem(key) } catch {} }}>
          <RotateCcw size={14} />
        </button>
      </div>
      <span role="tooltip" className="score-tip" data-tip={label} aria-hidden={!tip}>
        {label === 'return' ? 'Return to match' : label === 'size' ? sizeLabel : 'Reset position'}
      </span>
    </aside>
  )
}
