import { expect, it } from 'vitest'
import { apply, needsSnapshot, recoveredBalls, type Ball, type Match } from './live'
const old = { lastSeq: 4, cycle: 1, balls: [], cards: [] } as unknown as Match
it('replays a short interruption but refreshes an old or invalid offline cursor', () => {
  const state = { status: 'Reconnecting', match: old, stamp: 42 }
  expect(needsSnapshot(state, 1042)).toBe(false)
  expect(needsSnapshot(state, 300043)).toBe(true)
  expect(needsSnapshot(state, 41)).toBe(true)
  expect(needsSnapshot({ status: 'Connecting' }, 1042)).toBe(true)
})
const b = {
  seq: 5,
  innings: 1,
  cycle: 2,
  patch: { bat: {}, bowl: {} },
  score: { runs: 6 },
  over: 1,
  overRuns: 6,
} as Ball
it('rejects duplicates and holes', () => {
  expect(apply(old, { ...b, seq: 4 })).toBe(old)
  expect(apply(old, { ...b, seq: 6 })).toBe(old)
})
it('carries the sequence through a fresh cycle', () => {
  const m = apply(old, b)
  expect(m.lastSeq).toBe(5)
  expect(m.cards[0].overs).toEqual([6])
  expect(m.cycle).toBe(2)
  expect(apply(m, b)).toBe(m)
})
it('keeps the official batting order and separates missed innings and cycles', () => {
  const m = apply({ ...old, result: 'Tied', battingOrder: ['Mumbai Waves', 'Bengaluru Bolts'] }, b)
  expect(m.cards[0].team).toBe('Mumbai Waves')
  expect(m.previousResult).toBe('Tied')
  const next = { ...b, seq: 6, innings: 2 }
  const chase = apply(m, next)
  expect(chase.cards[1].team).toBe('Bengaluru Bolts')
  expect(recoveredBalls([{ ...next, cycle: 1 }, b, next], chase)).toEqual([next])
})
it('uses the committed toss and the actual run-out victim on a new cycle', () => {
  const order = ['Bengaluru Bulls', 'Mumbai Waves']
  const toss = { cycle:2, order } as NonNullable<Ball['toss']>
  const dismissal = { batter:'D. Singh', kind:'run out', over:1, fielders:['N. Dubey'] }
  const m = apply({...old, upcoming:toss, battingOrder:order.slice().reverse()}, {
    ...b, toss, dismissal, wicket:true, striker:'N. Rao', score:{runs:1, wickets:1, legalBalls:1},
  })
  expect(m.upcoming).toBeUndefined()
  expect(m.cards[0].falls).toEqual([['D. Singh',1,1]])
  expect(m.cards[0].team).toBe(order[0])
  expect(apply(m,{...b,seq:6,innings:2}).cards[1].team).toBe(order[1])
})
