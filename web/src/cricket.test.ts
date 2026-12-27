import { it, expect } from 'vitest'
import {
  battingTeam, ballsBeforeTarget, outcome, extraCode,
  projection,
  teamOf,
  progress,
  summarize,
  groupBalls,
  matchesFilter,
  recentTotals,
  equivalentScore,
  maidens,
  partnerships,
  resultText,
  deliveryDetail,
} from './cricket'
import type { Card, Ball, Match } from './live'

it('shows a single outcome next to the matchup and keeps milestones', () => {
  const ball = { bowler: 'H. Reddy', striker: 'S. Kale', outcome: '0' } as Ball
  expect(deliveryDetail({ striker: 'S. Kale', outcome: '1' } as Ball)).toBe('S. Kale')
  expect(deliveryDetail({ ...ball, comment: 'No run for S. Kale against H. Reddy.' })).toBe(
    'H. Reddy to S. Kale',
  )
  expect(
    deliveryDetail({
      ...ball,
      outcome: '1',
      comment: 'H. Reddy to S. Kale: one run. S. Kale moves to 50 runs.',
    }),
  ).toBe('H. Reddy to S. Kale. S. Kale moves to 50 runs.')
  expect(
    deliveryDetail({
      ...ball,
      outcome: 'nb4',
      comment: 'Four for S. Kale off a no-ball from H. Reddy. Free hit next.',
    }),
  ).toBe('H. Reddy to S. Kale. Free hit next.')
})

it('leaves dismissals and unfamiliar enriched commentary intact', () => {
  const b = { bowler: 'H. Reddy', striker: 'S. Kale', outcome: '4' } as Ball
  expect(deliveryDetail({ ...b, wicket: true, comment: 'H. Reddy bowls S. Kale.' })).toBe(
    'H. Reddy bowls S. Kale.',
  )
  const comment = 'Four for S. Kale off H. Reddy through cover.'
  expect(deliveryDetail({ ...b, comment, commentStatus: 'ai' })).toBe(comment)
  const generated = 'Four for S. Kale off H. Reddy.'
  expect(deliveryDetail({ ...b, comment: generated, commentStatus: 'ai' })).toBe(generated)
  expect(deliveryDetail({ ...b, comment: generated, commentStatus: 'cached' })).toBe(generated)
  expect(deliveryDetail({ ...b, comment: generated })).toBe('H. Reddy to S. Kale')
})

const card = {
  number: 1,
  legalBalls: 8,
  overs: [9, 3],
  runs: 12,
  falls: [['N. Rao', 5, 3]],
  ended: false,
} as Card
it('derives batting colors independently from innings and handles unexpected lineups', () => {
  const team = (...names: string[]) =>
    teamOf({ ...card, bat: Object.fromEntries(names.map((n) => [n, {}])) } as Card)
  expect(team('N. Rao', 'V. Das')).toBe('bolts')
  expect(team('T. Bose')).toBe('waves')
  expect(team()).toBe('neutral')
  expect(team('N. Rao', 'Unknown')).toBe('neutral')
  expect(team('N. Rao', 'T. Bose')).toBe('neutral')
})
it('projects at current rate only while a first innings is in progress', () => {
  expect(projection(card)).toBe(180)
  for (const patch of [{ legalBalls: 0 }, { ended: true }, { number: 2 }])
    expect(projection({ ...card, ...patch })).toBeNull()
})
it('distinguishes wickets, partial and upcoming overs, and totals at the same legal ball', () => {
  expect(progress(card).map((p) => [p.legal, p.total, p.wickets])).toEqual([
    [6, 9, 1],
    [8, 12, 0],
  ])
  expect(recentTotals(card)).toEqual([9])
  expect(summarize(card, 1, [])).toMatchObject({ complete: true, wickets: 1, known: false })
  expect(summarize(card, 2, [])).toMatchObject({ active: true, complete: false })
  expect(summarize({ ...card, ended: true }, 2, []).active).toBe(false)
  expect(summarize(card, 3, []).runs).toBeUndefined()
})
it('indexes extras in order, isolates cycles and preserves unaffected over buckets', () => {
  const b = (seq: number, innings = 1, cycle = 1) =>
    ({ seq, cycle, innings, over: 1, ballInOver: 1, legal: seq === 3 }) as Ball
  const a = groupBalls(1, [b(3), b(2), b(1), b(0, 1, 0)])
  const next = groupBalls(1, [b(4, 2)], a)
  expect(next.get(1)).toBe(a.get(1))
  expect(
    next
      .get(1)
      ?.get(1)
      ?.map((b) => b.seq),
  ).toEqual([1, 2, 3])
  expect(
    groupBalls(1, [b(4, 2)], next)
      .get(2)
      ?.get(1),
  ).toHaveLength(1)
})
it('counts boundaries off a no-ball but not extras alone', () => {
  expect(matchesFilter({ legal: false, batterRuns: 4 } as Ball, 'Boundaries')).toBe(true)
  expect(matchesFilter({ totalRuns: 4, batterRuns: 0 } as Ball, 'Boundaries')).toBe(false)
  expect(matchesFilter({ wicket: true } as Ball, 'Wickets')).toBe(true)
})
it('uses declared team metadata before the first ball and for unfamiliar lineups', () => {
  expect(teamOf({ ...card, bat: {}, team: 'Mumbai Waves' })).toBe('waves')
  expect(teamOf({ ...card, bat: {}, team: 'Bengaluru Bolts' })).toBe('bolts')
  expect(teamOf({ ...card, bat: {}, team: 'Unknown' })).toBe('neutral')
})
it('derives maiden counts from completed overs only, allowing for incomplete history', () => {
  const ma = { ...card, overs: [0, 0] }
  expect(maidens(ma)).toBeUndefined()
  const overs = new Map([[1, [{ bowler: 'N. Rao' } as Ball]]])
  expect(maidens(ma, overs)?.get('N. Rao')).toEqual(1)
  expect(maidens(card, overs)?.size).toBe(0)
})
it('keeps partnership totals consistent through extras and last-ball wickets', () => {
  expect(partnerships(card)).toEqual([
    { runs: 5, balls: 3 },
    { runs: 7, balls: 5 },
  ])
  expect(partnerships({ ...card, falls: [['N. Rao', 12, 8]] })).toEqual([{ runs: 12, balls: 8 }])
  expect(partnerships({ ...card, legalBalls: 0, runs: 1, falls: [] })).toEqual([
    { runs: 1, balls: 0 },
  ])
})
it('compares innings at equal legal progress including an extra opening an over', () => {
  const prior = progress(card)
  const [first, partial] = progress({ ...card, legalBalls: 6, overs: [8, 1] })
  expect(equivalentScore(first, prior)).toBe(9)
  expect(equivalentScore(partial, prior)).toBe(9)
  const next = progress({ ...card, legalBalls: 7 })[1]
  expect(equivalentScore(next, prior)).toBeUndefined()
  const rows = [{ legal: true, score: { legalBalls: 7, runs: 10 } } as Ball]
  expect(equivalentScore(next, prior, new Map([[2, rows]]))).toBe(10)
})
it('presents authoritative winning margins without changing a tie', () => {
  expect(resultText('Match tied')).toBe('Match tied')
  expect(resultText('Mumbai Waves won by 1 run(s)')).toBe('Mumbai Waves won by 1 run')
  expect(resultText('Bengaluru Bolts won by 10 wicket(s)')).toBe(
    'Bengaluru Bulls won by 10 wickets',
  )
})

it('labels physical extras, additional runs and wickets from the delivery', () => {
  const extra = { legal:false, outcome:'nb6', totalRuns:7, batterRuns:6 } as Ball
  expect(extraCode(extra)).toBe('NB')
  expect(outcome(extra)).toBe('No-ball + six · 7 runs')
  expect(outcome({...extra, outcome:'nb4', totalRuns:5, batterRuns:4})).toBe('No-ball + four · 5 runs')
  expect(outcome({...extra, outcome:'wd', totalRuns:2, batterRuns:0, wicket:true})).toBe('Wide · 2 runs · Wicket')
})
it('keeps the target tied to the server window, including opening extras and innings breaks', () => {
  const m = { cards:[{number:1,legalBalls:6}], window:{innings:1,over:2},
    battingOrder:['Bengaluru Bolts','Mumbai Waves'] } as Match
  expect(ballsBeforeTarget(m)).toBe(0)
  m.window = {innings:1,over:3}
  expect(ballsBeforeTarget(m)).toBe(6)
  m.cards[0].legalBalls = 11
  expect(ballsBeforeTarget(m)).toBe(1)
  m.cards[0].ended = true
  m.window = {innings:2,over:1}
  expect(battingTeam(m,2)).toBe('waves')
  expect(ballsBeforeTarget(m)).toBe(0)
  m.window = null
  expect(ballsBeforeTarget(m)).toBeNull()
})
