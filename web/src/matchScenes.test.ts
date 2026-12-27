import {describe,expect,it} from 'vitest'
import {indicator, moment, outcomeOf, presentation, scene} from './matchScenes'
import type {Ball,Match} from './live'

describe('broadcast uses the official decision, never the runs total alone',()=>{
  const play=(totalRuns:number,decisions:string[],other:Partial<Ball>={})=>
    moment({totalRuns,decisions,legal:true,...other} as Ball)
  it('distinguishes penalties, runs, boundaries and free hits',()=>{
    expect(play(0,[]).kind).toBe('dot')
    expect(play(3,[]).kind).toBe('runs')
    expect(play(4,['WIDE'])).toMatchObject({symbol:'Wd',detail:'4 runs'})
    expect(play(4,['LEG_BYE']).kind).toBe('extra')
    expect(play(5,['FOUR','NO_BALL'])).toMatchObject({kind:'four',detail:'Nb · 5 runs'})
    expect(play(7,['NO_BALL','SIX','FREE_HIT'])).toMatchObject({kind:'six',detail:'Nb · 7 runs'})
    expect(play(4,['LEG_BYE','FOUR']).detail).toBe('Lb · 4 runs')
  })
  it('keeps the penalty separate from the boundary and marks only an awarded wicket',()=>{
    const noBall = {legal:false,outcome:'nb4',totalRuns:5,batterRuns:4,decisions:['NO_BALL','FOUR']} as Ball
    expect(indicator(noBall)).toMatchObject({value:'4',badge:'Nb'})
    const wicket = {...noBall, outcome:'nb:roS',totalRuns:1,batterRuns:0,decisions:['NO_BALL','OUT'],
      wicket:true,dismissal:{kind:'run out',batter:'A',over:1,fielders:[]}}
    expect(indicator(wicket)).toMatchObject({value:1,suffix:'Nb',badge:'W'})
    expect(indicator({...wicket, outcome:'wd:st', decisions:['WIDE','OUT']}))
      .toMatchObject({value:1,suffix:'Wd',badge:'W'})
    expect(indicator({...wicket,decisions:['NOT_OUT','NO_BALL']}).badge).toBeUndefined()
    expect(indicator({...noBall,outcome:'nblb4',batterRuns:0,decisions:['NO_BALL','FOUR','LEG_BYE']}))
      .toMatchObject({value:'4',suffix:'Lb',badge:'Nb'})
  })
  it('requires a valid dismissal before a wicket takes priority',()=>{
    expect(play(0,['NOT_OUT'],{wicket:true}).kind).toBe('dot')
    expect(play(1,['NO_BALL','OUT'],{wicket:true,dismissal:{kind:'run out',batter:'A',over:1,fielders:[]}}))
      .toMatchObject({kind:'wicket',detail:'Nb · 1 run'})
  })
})

const waves='Mumbai Waves', bulls='Bengaluru Bulls'
function game(runs:number,wickets:number,result:string){
  return {result, cards:[{team:waves,runs:100,ended:true},{team:bulls,runs,wickets,ended:true}]} as Match
}
it('cross-checks server margins and handles ties and inconsistent data',()=>{
  expect(outcomeOf(game(99,10,waves+' won by 1 run(s)')).label).toBe('Won by 1 run')
  expect(outcomeOf(game(101,9,bulls+' won by 1 wicket(s)')).label).toBe('Won by 1 wicket')
  expect(outcomeOf(game(104,8,bulls+' won by 2 wicket(s)')).label).toBe('Won by 2 wickets')
  expect(outcomeOf(game(99,10,waves+' won by 2 runs')).team).toBe('neutral')
  expect(outcomeOf(game(100,10,'Match tied'))).toEqual({team:'neutral',label:'Match tied'})
  expect(outcomeOf(game(110,1,'No result')).team).toBe('neutral')
})

it('seeks to the remaining period and never replays stale or foreign events',()=>{
  const m={cycle:8,lastSeq:110,cards:[{number:1,ended:true}],
    balls:[{cycle:8,seq:110,innings:1,ended:true,committedAt:new Date(0).toISOString()}]} as Match
  expect(scene(m,1050).poster?.kind).toBe('break')
  expect(scene(m,2200).chase).toBe(true)
  expect(scene(m,2650)).toEqual({chase:true})
  expect(scene({...m,cycle:9},250)).toEqual({})
  expect(scene({...m,lastSeq:111},250)).toEqual({})
  const final={...m,result:'Match tied',cards:[...m.cards,{number:2,ended:true}],
    balls:[{...m.balls[0],innings:2}],upcoming:{cycle:9,startedAt:new Date(0).toISOString(),
    firstBallAt:new Date(2400).toISOString()}} as Match
  expect(scene(final,540).poster?.kind).toBe('victory')
  expect(scene(final,1200).intro?.cycle).toBe(9)
  expect(scene(final,2400)).toEqual({intro:final.upcoming})
  const extended={...final,upcoming:{...final.upcoming!,startedAt:new Date(11500).toISOString(),
    firstBallAt:new Date(28500).toISOString()}}
  expect(scene(extended,11000).poster?.end).toBe(11500)
  expect(scene(extended,12000).until).toBe(28500)
  m.balls[0].resumeAt=new Date(11000).toISOString()
  expect(scene(m,9000).poster?.end).toBe(11000)
  expect(scene(m,11000).chase).toBe(true)
})

it('keeps one result, toss or break on the server clock across live updates',()=>{
  const toss={cycle:9,startedAt:new Date(0).toISOString(),firstBallAt:new Date(2500).toISOString()}
  const result={...game(99,10,waves+' won by 1 run(s)'),cycle:8,upcoming:toss} as Match
  const current={cycle:9,toss,cards:[{number:1}],balls:[],
    previous:{cycle:8,result:result.result,scores:result.cards}} as unknown as Match
  expect(presentation(result,1500)).toMatchObject({poster:{kind:'victory',start:0,end:11500}})
  expect(presentation(current,11000)).toMatchObject({poster:{start:0,end:11500}})
  expect(outcomeOf(current,current.previous).team).toBe('waves')
  expect(presentation(current,11500)).toMatchObject({intro:toss,start:11500,end:28500})
  expect(presentation({...current,lastSeq:999},28499)).toMatchObject({start:11500})
  expect(presentation(current,28500)).toBeUndefined()
  const chase={...current,cards:[{number:1,ended:true},{number:2}],
    balls:[{cycle:9,innings:1,ended:true,committedAt:new Date(300000).toISOString()},
      {cycle:9,innings:2,ended:false}]} as Match
  expect(presentation(chase,309999)).toMatchObject({poster:{kind:'break',end:311000}})
  expect(presentation(chase,311000)).toBeUndefined()
  chase.balls[0].resumeAt=new Date(311000).toISOString()
  expect(presentation(chase,300100)).toBeUndefined()
})
