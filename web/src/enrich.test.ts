import { expect, it } from 'vitest'
import { apply, enrich, type Ball, type Match } from './live'

it('reconciles historical commentary only within its source match and protects newer state', () => {
  const ball = {
    seq: 1,
    cycle: 1,
    innings: 1,
    over: 1,
    overRuns: 2,
    patch: { bat: {}, bowl: {} },
    score: { runs: 2 },
    comment: 'Two',
    commentStatus: 'pending',
  } as Ball
  const first = apply({ cycle: 1, lastSeq: 0, cards: [], balls: [] } as unknown as Match, ball)
  const second = apply(first, { ...ball, innings: 2, seq: 2 })
  const e = { ...ball, text: 'Two runs', commentStatus: 'ai' as const }
  const after = enrich(second, [e])
  expect(after.lastSeq).toBe(2)
  expect(after.cards).toBe(second.cards)
  expect(after.balls.map((b) => b.comment)).toEqual(['Two runs', 'Two'])
  expect(after.groups?.get(1)?.get(1)).toHaveLength(1)
  expect(enrich(after, [e])).toBe(after)
  expect(enrich(after, [{ ...e, commentStatus: 'unavailable' }])).toBe(after)
  expect(enrich(second, [{ ...e, innings: 2 }])).toBe(second)
  const cached = enrich(second, [{ ...e, commentStatus: 'cached' }])
  expect(cached.balls[0].commentStatus).toBe('cached')
  expect(enrich(cached, [{ ...e, commentStatus: 'unavailable' }])).toBe(cached)
  expect(enrich(second, [{ ...e, text: '', commentStatus: 'cached' }])).toBe(second)
  const next = apply(second, { ...ball, cycle: 2, seq: 3 })
  expect(enrich(next, [e])).toBe(next)
})
