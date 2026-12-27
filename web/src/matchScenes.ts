import { clubs, currentCard, opposing, resultText, teamOf, type Team } from './cricket'
import type { Ball, Match, Toss, Recap } from './live'

export type Moment = {
  kind: 'dot' | 'runs' | 'four' | 'six' | 'wicket' | 'extra'
  symbol: string
  label: string
  detail?: string
}

// Exactly one headline per delivery. Never promote an extras total to a boundary.
export function moment(b: Ball): Moment {
  const has = (decision: string) => b.decisions?.includes(decision)
  const extra = has('NO_BALL') || (!b.legal && b.outcome.startsWith('nb')) ? 'Nb'
    : has('WIDE') || (!b.legal && b.outcome.startsWith('wd')) ? 'Wd'
    : has('LEG_BYE') ? 'Lb' : has('BYE') ? 'B' : ''
  const total = b.totalRuns + (b.totalRuns === 1 ? ' run' : ' runs')
  const detail = [extra, total].filter(Boolean).join(' · ')
  if (b.wicket && (!b.decisions || (has('OUT') && !!b.dismissal)))
    return {kind:'wicket',symbol:'W',label:'Wicket',detail:extra || b.totalRuns ? detail : undefined}
  const legacy = !b.decisions && ['4','6','nb4','nb6'].includes(b.outcome)
  if (has('SIX') || has('FOUR') || legacy) {
    const six = has('SIX') || (legacy && b.batterRuns === 6)
    return { kind:six ? 'six':'four',symbol:six ? '6':'4', label:six ? 'Six':'Four',
      detail: extra ? detail : undefined }
  }
  if (extra) return {kind:'extra',symbol:extra,label:({Nb:'No ball',Wd:'Wide',Lb:'Leg bye',B:'Bye'})[extra],detail:total}
  return b.totalRuns ? {kind:'runs',symbol:String(b.totalRuns),label:total}
    : {kind:'dot',symbol:'•',label:has('NOT_OUT')?'Not out':'Dot ball'}
}

// One physical delivery, one footprint. The caption and detail retain the full award.
export function indicator(ball: Ball) {
  const play = moment(ball)
  const has = (code: string) => ball.decisions?.includes(code)
  const extra = !ball.legal ? (has('WIDE') || ball.outcome.startsWith('wd') ? 'Wd' : 'Nb') : undefined
  const bye = has('LEG_BYE') ? 'Lb' : has('BYE') ? 'B' : undefined
  if (play.kind === 'wicket') {
    if (!extra && !bye && !ball.totalRuns) return {value:'W',colour:'out'}
    return {value:ball.totalRuns,suffix:extra ?? bye,badge:'W',colour:extra || bye ? 'extra' : 'runs'}
  }
  if (play.kind === 'four' || play.kind === 'six') {
    const badge = extra ?? bye
    return {value:play.symbol,suffix:extra && bye,badge,colour:play.kind + (badge ? ' extra' : '')}
  }
  if (extra && bye) return {value:ball.totalRuns - (ball.extraRuns?.nb ?? 1),suffix:bye,badge:extra,colour:'extra'}
  return {value:ball.totalRuns || '•',suffix:extra ?? bye,colour:extra || bye ? 'extra' : ball.totalRuns ? 'runs' : 'maiden-ball'}
}

export function outcomeOf(m:Match, previous?:Recap) {
  const result=resultText(previous?.result ?? m.result ?? '')
  for (const key of ['waves','bolts'] as const) {
    const prefix=clubs[key].name+' won by '
    if (!result.startsWith(prefix)) continue
    const margin=result.slice(prefix.length)
    const [a,b]=previous?.scores ?? m.cards
    if (!a || !b || (!previous && (!m.cards[0].ended || !m.cards[1].ended))) break
    const defended=teamOf(a)===key
    const amount=defended ? a.runs-b.runs : 10-b.wickets
    const unit=defended ? 'run' : 'wicket'
    if (amount>0 && (defended || (teamOf(b)===key && b.runs>a.runs)) &&
      margin===amount+' '+unit+(amount===1?'':'s')) return {team:key, label:'Won by '+margin}
  }
  return {team:'neutral' as Team, label:result==='Match tied' ? result : 'No result'}
}

export type Poster = { kind:'break'|'victory'; start:number; end:number; previous?:Recap }
export type Scene = { poster?:Poster; intro?:Toss; chase?:boolean; until?:number }

// Competition mode keeps the score, delivery controls and prediction window live.
// Seek directly into one presentation from server timestamps, never queue timers
// for past events or use a later ball as a fresh starting point.
export type Presentation = {poster:Poster} | {intro:Toss; start:number; end:number}
export function presentation(m:Match, now:number):Presentation | undefined {
  if (!m.result && m.cards[0].ended) {
    const final=m.balls.find(b=>b.cycle===m.cycle && b.innings===1 && b.ended)
    const start=Date.parse(final?.committedAt ?? '')
    if (final && !final.resumeAt && start<=now && now<start+11000)
      return {poster:{kind:'break',start,end:start+11000}}
    return
  }
  const intro=m.result ? m.upcoming : m.toss
  if (!intro || intro.cycle!==m.cycle+(m.result?1:0)) return
  const anchor=Date.parse(intro.startedAt)
  const span=Date.parse(intro.firstBallAt)-anchor
  if (!(anchor<=now && span>0 && span<=3000)) return
  const previous=m.result ? undefined : m.previous
  const result=!!m.result || previous?.cycle===intro.cycle-1
  const start=anchor+(result?11500:0)
  if (now<start) return {poster:{kind:'victory',start:anchor,end:start,previous}}
  if (now<start+17000) return {intro,start,end:start+17000}
}

// The original full-card clock remains available for the extended local simulator.
// No pending presentation survives the next physical delivery.
export function scene(m:Match, now:number):Scene {
  if (m.phase==='toss' && m.toss) return {intro:m.toss}
  const last=m.balls.at(-1)
  if (!last || last.seq!==m.lastSeq || last.cycle!==m.cycle || !last.ended ||
      last.innings!==currentCard(m).number) return {}
  const start=Date.parse(last.committedAt ?? m.upcoming?.startedAt ?? '')
  if (!Number.isFinite(start)) return {}
  if (m.result) {
    const due=m.upcoming ? Date.parse(m.upcoming.firstBallAt) : start+2500
    const tossStart = Date.parse(m.upcoming?.startedAt ?? '')
    const split = tossStart > start ? tossStart : m.upcoming ? start+Math.round((due-start)*.49) : due
    if (now>=split) {
      if (!m.upcoming) return {}
      // Keep the announced openers in view if the first ball reaches this client late.
      if (now>=due) return {intro:m.upcoming}
      return {intro:{...m.upcoming,startedAt:new Date(split).toISOString()},until:due}
    }
    return {poster:{kind:'victory',start,end:split},until:split}
  }
  // Normal 2.5s cadence can recover up to 100ms of scheduler lag.
  if (last.innings===1) {
    const end=last.resumeAt ? Date.parse(last.resumeAt) : start+2180
    if (now<end) return {poster:{kind:'break',start,end},until:end}
    return {chase:true}
  }
  return {}
}

export function chaseSide(m:Match) {
  return opposing(teamOf(m.cards[0]))
}
