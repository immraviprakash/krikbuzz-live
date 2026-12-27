import { useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { serverNow, type Toss } from './live'
import { clubs } from './cricket'
import { Crest } from './Emblem'
import './toss.css'

// The independent presentation clock never changes the official first-ball deadline.
export function TossPoster({info,start=Date.parse(info.startedAt),end=Date.parse(info.firstBallAt)}:
  {info:Toss;start?:number;end?:number}) {
  const root = useRef<HTMLDivElement>(null)
  const [anchor, setAnchor] = useState(serverNow)
  useLayoutEffect(() => {
    const sync = () => setAnchor(serverNow())
    const timer = window.setTimeout(sync, Math.max(0, end - serverNow()) + 1)
    document.addEventListener('visibilitychange', sync)
    return () => {
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', sync)
    }
  }, [end])
  useLayoutEffect(() => {
    const card = root.current?.parentElement
    if (!card || end <= anchor) return
    card.style.setProperty('--flip-duration',end - start + 'ms')
    card.style.setProperty('--flip-offset',Math.min(0,start-anchor)+'ms')
    return () => {
      card.style.removeProperty('--flip-duration')
      card.style.removeProperty('--flip-offset')
    }
  }, [start, end, anchor])
  if (!(end > start && end > anchor)) return null
  const waves = info.winner === clubs.waves.name
  const city = info.winner.split(' ')[0]
  return <div ref={root} key={anchor} className="toss" data-extended={end-start>3000} aria-hidden="true" data-winner={waves ? 'waves' : 'bulls'}
    style={{'--duration': end - start + 'ms', '--elapsed': Math.min(0, start - anchor) + 'ms'} as CSSProperties}>
    <div className="poster">
      <div className="wing west" /><div className="wing east" />
      <div className="wash" />
      <div className="bill">
        <Crest team="waves" />
        <div>Mumbai<strong>Waves</strong></div>
        <div>Bengaluru<strong>Bulls</strong></div>
        <Crest team="bolts" />
      </div>
      <span className="caption call">The toss</span>
      <span className="caption spin">Coin in the air</span>
      <div className="coin-shadow" />
      <div className="coin-path">
        <div className="coin">
          <div className="face blue"><Crest team="waves" /></div>
          <div className="edge" />
          <div className="face orange"><Crest team="bolts" /></div>
        </div>
      </div>
      <div className="winner">
        <div><em>{info.winner}</em> won the toss</div>
        <p>{city} chose to {info.decision} first.</p>
      </div>
      <div className="begin">Let the <em>game</em> begin</div>
    </div>
  </div>
}

export function TossInfo({ info }: {info:Toss}) {
  return <p className="part" role="status">{info.winner} won the toss and chose to {info.decision} first.
    {' '}{info.order[0]} open with {info.openers.join(' and ')} against {info.opener}.</p>
}
