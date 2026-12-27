import { useId, useLayoutEffect, useRef, useState } from 'react'
import { Check, ChevronDown } from 'lucide-react'
import { clubs, teamOf } from './cricket'
import { Emblem } from './Emblem'
import type { Card } from './live'

export function InningsPicker({ cards, current, live, onChange }: {
  cards: Card[]
  current: Card
  live: boolean
  onChange: (number: number) => void
}) {
  const id = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const team = teamOf(current)
  function dismiss() {
    setOpen(false)
    trigger.current?.focus({ preventScroll: true })
  }
  useLayoutEffect(() => {
    if (!open) return
    const button = trigger.current!
    const list = menu.current!
    function position() {
      const rect = button.getBoundingClientRect()
      const height = document.documentElement.clientHeight
      const below = height - rect.bottom - 16
      const above = rect.top - 16
      const down = below >= list.scrollHeight || below >= above
      list.style.maxHeight = Math.max(80, down ? below : above) + 'px'
      list.style.top = (down ? rect.bottom + 6 : rect.top - list.offsetHeight - 6) + 'px'
      list.style.left = Math.max(8, Math.min(rect.left,
        document.documentElement.clientWidth - list.offsetWidth - 8)) + 'px'
    }
    function outside(event: Event) {
      if (!button.parentElement?.contains(event.target as Node)) setOpen(false)
    }
    position()
    list.querySelector<HTMLButtonElement>('[aria-checked=true]')?.focus({ preventScroll: true })
    document.addEventListener('pointerdown', outside)
    window.addEventListener('resize', position)
    window.addEventListener('scroll', position)
    return () => {
      document.removeEventListener('pointerdown', outside)
      window.removeEventListener('resize', position)
      window.removeEventListener('scroll', position)
    }
  }, [open])
  return (
    <div className="innings-picker" onBlur={(event) => {
      if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
    }}>
      <button ref={trigger} className="innings-trigger" aria-haspopup="menu" aria-expanded={open}
        aria-controls={id} onClick={() => setOpen(!open)}
        onKeyDown={(event) => {
          if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault()
            setOpen(true)
          }
        }}>
        <span className="sr-only">History innings, </span>
        <Emblem team={team} />
        <span className="innings-name">{clubs[team].name}</span>
        <span className="innings-short">{clubs[team].short}</span>
        <span>Innings {current.number}</span>
        <ChevronDown size={15} />
      </button>
      <div ref={menu} className="innings-options" id={id} role="menu" inert={!open}
        aria-label="History innings" onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault()
            dismiss()
            return
          }
          const items = Array.from(event.currentTarget.querySelectorAll('button'))
          const i = items.indexOf(document.activeElement as HTMLButtonElement)
          const next = { Home: 0, End: items.length - 1, ArrowDown: i + 1, ArrowUp: i - 1 }
          if (Object.hasOwn(next, event.key)) {
            event.preventDefault()
            items[(next[event.key as keyof typeof next] + items.length) % items.length].focus()
          }
        }}>
        {cards.map((card) => {
          const selected = card.number === current.number
          const side = teamOf(card)
          return (
            <button key={card.number} type="button" role="menuitemradio" aria-checked={selected}
              tabIndex={-1} onClick={() => { onChange(card.number); dismiss() }}>
              <Emblem team={side} />
              <span>{clubs[side].name}
                <small>Innings {card.number} &middot; {card.ended ? 'Completed' : live ? 'Live' : 'Last update'}</small>
              </span>
              <b>{card.runs}/{card.wickets}</b>
              {selected && <Check size={16} />}
            </button>
          )
        })}
      </div>
    </div>
  )
}
