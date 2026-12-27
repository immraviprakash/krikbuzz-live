import { useLayoutEffect, useReducer, useRef, useState, type CSSProperties } from 'react'
import { chaseSide, moment, outcomeOf, presentation, scene, type Poster, type Scene } from './matchScenes'
import { clubs, teamOf, type Team } from './cricket'
import { TossPoster } from './Toss'
import { Crest } from './Emblem'
import { serverNow, type Ball, type Match } from './live'

export function useScene(m:Match, enabled:boolean):Scene {
  const [,sync]=useReducer(n=>n+1,0)
  const active=enabled && (m.phase==='toss' || !!m.result || m.cards[0].ended && m.cards.length===1)
  const toss=m.upcoming ?? m.toss
  const extended = m.balls.at(-1)?.resumeAt || toss &&
    Date.parse(toss.firstBallAt)-Date.parse(toss.startedAt)>3000
  const current=active && extended && !document.hidden ? scene(m,serverNow()) : {}
  useLayoutEffect(()=>{
    if (!active) return
    const timer=current.until && window.setTimeout(sync,Math.max(1,current.until-serverNow()+1))
    document.addEventListener('visibilitychange',sync)
    return ()=>{
      clearTimeout(timer)
      document.removeEventListener('visibilitychange',sync)
    }
  },[active,current.until,m.lastSeq])
  return current
}

export function LivePresentation({m}:{m:Match}) {
  const [,sync]=useReducer(n=>n+1,0)
  const show=document.hidden ? undefined : presentation(m,serverNow())
  const until=show && ('poster' in show ? show.poster.end : show.end)
  useLayoutEffect(()=>{
    const timer=until && window.setTimeout(sync,Math.max(1,until-serverNow()+1))
    document.addEventListener('visibilitychange',sync)
    return ()=>{
      clearTimeout(timer)
      document.removeEventListener('visibilitychange',sync)
    }
  },[until])
  if (!show) return null
  return <div className="live-presentation" aria-hidden="true">
    {'poster' in show
      ? <Broadcast key={show.poster.start} m={m} poster={show.poster}/>
      : <TossPoster key={show.start} info={show.intro} start={show.start} end={show.end}/>}
  </div>
}

const notation=(balls:number)=>Math.floor(balls/6)+'.'+balls%6
const rate=(runs:number, balls:number)=>balls ? (6*runs/balls).toFixed(2) : '—'
function Sparks({side}:{side?:string}) {
  return <svg viewBox="-50 -50 100 100" className={'cast-sparks '+(side??'')} aria-hidden="true">
    {Array.from({length:18},(_,i)=><path key={i} transform={'rotate('+i*20+')'}
      d={i%3===0?'M0-18l3-13 M2-36l1-3':i%3===1?'M0-26l-1-9':'M0-32l2-11'}
      stroke={i%4?'currentColor':'white'} strokeWidth={i%2 ? 1.4:2} fill="none"/>)}
  </svg>
}

function Cup(){
  return <svg className="cast-cup" viewBox="0 0 120 110" aria-hidden="true">
    <defs>
      <linearGradient id="cup-gold">
        <stop stopColor="#824009"/><stop offset=".22" stopColor="#e59426"/>
        <stop offset=".43" stopColor="#fff3ab"/><stop offset=".61" stopColor="#ffcf60"/>
        <stop offset=".8" stopColor="#a9550c"/><stop offset="1" stopColor="#ffe38a"/>
      </linearGradient>
    </defs>
    <path d="M32 24H9Q11 55 43 58 M88 24H111Q109 55 77 58" stroke="url(#cup-gold)" strokeWidth="7" fill="none"/>
    <path fill="url(#cup-gold)" d="M26 11H94C93 46 85 62 69 68Q65 69 65 81Q65 88 83 89V94H37V89Q55 88 55 81Q55 69 51 68C35 62 27 46 26 11Z"/>
    <rect fill="#ffeea5" x="22" y="7" width="76" height="7" rx="3"/>
    <path fill="#804210" d="M60 24L64 34L75 34L66 41L69 52L60 45L51 52L54 41L45 34L56 34Z"/>
    <path fill="#1b1e27" d="M34 94H86L90 103H30Z"/>
    <rect fill="url(#cup-gold)" x="29" y="101" width="62" height="5" rx="2"/>
    <path className="cup-shine" fill="white" d="M83 0L85 9L94 11L85 13L83 22L81 13L72 11L81 9Z"/>
  </svg>
}

function Texture({team,second=false}:{team:Team;second?:boolean}) {
  return <div className={'cast-field '+(second?'cast-change':'')} data-side={team}><i/><i/></div>
}

function Innings({m}:{m:Match}){
  const first=m.cards[0], defending=teamOf(first), chasing=chaseSide(m)
  const target=first.runs+1
  return <>
    <Texture team={defending}/><Texture team={chasing} second/>
    {[defending,chasing].map((team,i)=>
      <div key={i} className={'cast-side '+(i?'cast-chase':'cast-first')} data-side={team}>
        <Crest team={team}/>
        <div className="cast-copy">
          <small>{i?'The chase':'Innings break'}</small>
          <strong>{clubs[team].name}</strong>
          <span>{i?'120 balls':notation(first.legalBalls)+' overs'} &nbsp;·&nbsp; {i?'Required rate '+rate(target,120):'Run rate '+rate(first.runs,first.legalBalls)}</span>
        </div>
        <div className="cast-stat">
          <small>{i?'To win':'First innings'}</small>
          <strong>{i?target:first.runs+'/'+first.wickets}</strong>
        </div>
      </div>)}
  </>
}

function Victory({m,previous}:{m:Match;previous?:Poster['previous']}) {
  const {team,label}=outcomeOf(m,previous)
  const winner=team!=='neutral'
  return <>
    <Texture team={team}/>
    {winner && <>
      <div className="cast-complete"><span>Match</span><span>Complete</span></div>
      <Cup/><Sparks side="left"/><Sparks side="right"/>
    </>}
    <div className={'cast-result'+(winner?'':' neutral')}>
      {winner && <Crest team={team}/>}
      <div className="cast-copy">
        <small>{winner?'Match winner':'Match complete'}</small>
        <strong>{winner?clubs[team].name:label}</strong>
        {winner && <span>{label}</span>}
      </div>
      <div className="cast-totals">
        {(previous?.scores ?? m.cards).map((c,i)=><div key={i} data-side={teamOf(c)} data-won={teamOf(c)===team && winner}>
          <Crest team={teamOf(c)}/>{clubs[teamOf(c)].short}
          <b>{c.runs}/{c.wickets}</b>{c.legalBalls!==undefined && <span>({notation(c.legalBalls)})</span>}
        </div>)}
      </div>
    </div>
  </>
}

export function Broadcast({m,poster}:{m:Match;poster:Poster}){
  const [now]=useState(serverNow)
  return <div className={'cast '+poster.kind} data-extended={poster.end-poster.start>3000} aria-hidden="true"
    style={{'--span':poster.end-poster.start+'ms','--seek':Math.min(0,poster.start-now)+'ms'} as CSSProperties}>
    <div className="cast-face">{poster.kind==='break'?<Innings m={m}/>:<Victory m={m} previous={poster.previous}/>}</div>
  </div>
}

export function DeliveryMoment({ball}:{ball:Ball}) {
  const ref=useRef<HTMLDivElement>(null)
  const [age]=useState(()=>Math.max(0,serverNow()-Date.parse(ball.committedAt!)))
  const [done,finish]=useState(false)
  const play=moment(ball)
  const major=play.kind!=='dot' && play.kind!=='runs'
  const duration=major?2330:580
  const visible=!done && age<duration && !document.hidden
  useLayoutEffect(()=>{
    const layer=ref.current
    const token=layer?.parentElement?.querySelector<HTMLElement>('[data-latest]')
    if(!visible || !token || !layer) return
    // Resolve the starting position once, after legal slots and extras have laid out.
    const box=layer.getBoundingClientRect(), origin=token.getBoundingClientRect()
    layer.style.setProperty('--x', origin.left+origin.width/2-box.left+'px')
    layer.style.setProperty('--y', origin.top+origin.height/2-box.top+'px')
    layer.style.setProperty('--dy', box.height*.45-(origin.top+origin.height/2-box.top)+'px')
    const end=()=>finish(true)
    const timer=window.setTimeout(end,duration-age)
    document.addEventListener('visibilitychange',end)
    return ()=>{
      clearTimeout(timer)
      document.removeEventListener('visibilitychange',end)
    }
  },[age,duration,visible])
  if(!visible) return null
  const burst=play.kind==='six'||play.kind==='four'
  return <div ref={ref} className="moment" data-play={play.kind} aria-hidden="true"
    style={{'--seek':-age+'ms'} as CSSProperties}>
    <i className="moment-pulse"/>
    {major && <>
      <div className="moment-light"/>
      <div className="moment-flight"><i/></div>
      <div className="moment-call">
        {burst && <Sparks/>}
        <strong>{play.symbol}</strong>
        <b>{play.label}</b>
        {play.detail && <small>{play.detail}</small>}
      </div>
    </>}
  </div>
}
