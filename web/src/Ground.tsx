import { memo, useEffect, useRef } from 'react'
import { attachBall } from './fieldBall'

function Floodlight({ right = false }: { right?: boolean }) {
  return (
    <div className={right ? 'tower right' : 'tower'}>
      <svg viewBox="0 0 64 170" fill="none" stroke="currentColor" strokeWidth="2">
        <path d="M28 39 24 168M36 39l4 129M27 51l10 14-10 15 11 16-12 16 13 17-14 19 15 19H24l15-19-14-19 13-17-12-16 11-16-10-15 10-14" />
        <g transform="rotate(15 32 25)">
          <rect x="5" y="5" width="54" height="40" rx="6" fill="currentColor" />
          {Array.from({ length: 12 }, (_, i) => (
            <circle key={i} cx={12.5 + (i % 4) * 13} cy={12 + Math.floor(i / 4) * 13}
              r="5.5" fill="var(--lamp)" stroke="none" />
          ))}
        </g>
      </svg>
    </div>
  )
}

function FieldBall() {
  const ball = useRef<HTMLImageElement>(null)
  useEffect(() => attachBall(ball.current!), [])
  return <img ref={ball} hidden className="field-ball" src="/cricket-ball.svg" alt="" draggable={false} />
}

function Pitch() {
  const pitch = useRef<SVGSVGElement>(null)
  useEffect(() => {
    function react() {
      const el = pitch.current
      if (!el || document.hidden || !el.clientWidth || document.querySelector('dialog.access[open]')) return
      if (matchMedia('(prefers-reduced-motion: reduce)').matches || document.documentElement.dataset.reduce === 'true') return
      if (el.classList.contains('wicket-fall')) {
        for (const animation of el.getAnimations({ subtree: true })) animation.currentTime = 0
      } else el.classList.add('wicket-fall')
    }
    const reset = () => pitch.current?.classList.remove('wicket-fall')
    window.addEventListener('live:new-wicket', react)
    document.addEventListener('visibilitychange', reset)
    const el = pitch.current!
    el.addEventListener('animationcancel', reset)
    return () => {
      window.removeEventListener('live:new-wicket', react)
      document.removeEventListener('visibilitychange', reset)
      el.removeEventListener('animationcancel', reset)
    }
  }, [])
  return (
    <svg ref={pitch} className="pitch" viewBox="0 0 56 245"
      onAnimationEnd={(e) => {
        if (e.animationName === 'stump-flash') e.currentTarget.classList.remove('wicket-fall')
      }}>
      <rect x="6" width="44" height="245" rx="5" fill="var(--sand)" />
      {[26, 219].map((y) => (
        <g key={y} transform={'translate(28 ' + y + ')'} strokeLinecap="round">
          <path d="M-27 0H27" stroke="#fff8d9" strokeWidth="1.5" />
          <g className="stumps" stroke="currentColor" strokeWidth="2">
            <path className="leg" d="M-6 6V-6" />
            <path d="M0 6V-6" />
            <path className="off" d="M6 6V-6" />
            <path className="bail-left" d="M-6 -6H0" />
            <path className="bail-right" d="M0 -6H6" />
          </g>
        </g>
      ))}
    </svg>
  )
}

export const Ground = memo(function Ground({ stadium }: { stadium: boolean }) {
  if (!stadium) return null
  return (
    <div className="ground" aria-hidden="true">
      <div className="oval" />
      <Floodlight />
      <Floodlight right />
      <Pitch />
      <FieldBall />
    </div>
  )
})
