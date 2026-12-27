import { expect, it } from 'vitest'
import type { Ball } from './live'
import { overSlots } from './over'

const delivery = (ballInOver: number, legal: boolean, outcome: string) =>
  ({ ballInOver, legal, outcome }) as Ball

it('keeps six positions before and after the first delivery', () => {
  expect(overSlots([])).toHaveLength(6)
  expect(overSlots([delivery(1, true, '0')]).filter((s) => !s.ball)).toHaveLength(5)
})
it('keeps repeated wides and no-balls in physical delivery order', () => {
  const slots = overSlots([
    delivery(1, true, '4'),
    delivery(2, false, 'wd'),
    delivery(2, false, 'nb4'),
    delivery(2, true, '6'),
    delivery(3, false, 'nb'),
  ])
  expect(slots.map((s) => s.ball?.outcome)).toEqual([
    '4',
    'wd', 'nb4', '6', 'nb',
    undefined,
    undefined,
    undefined,
    undefined,
  ])
  expect(slots.map((s) => s.position)).toEqual([1,2,2,2,3,3,4,5,6])
})
it('leaves the last position open on a wide until the legal delivery arrives', () => {
  const rows = [1, 2, 3, 4, 5].map((n) => delivery(n, true, '1'))
  rows.push(delivery(6, false, 'wd'))
  expect(overSlots(rows)[6].ball).toBeUndefined()
  rows.push(delivery(6, true, 'W'))
  expect(overSlots(rows)[6].ball?.outcome).toBe('W')
})
