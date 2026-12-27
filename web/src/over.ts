import type { Ball } from './live'

// An illegal delivery precedes the legal delivery with the same ballInOver.
export function overSlots(rows: Ball[]) {
  return Array.from({ length: 6 }, (_, i) => {
    const position = i + 1
    const deliveries = rows.filter((b) => b.ballInOver === position)
    const slots: {position: number; ball?: Ball}[] = deliveries.map((ball) => ({ position, ball }))
    if (!deliveries.some((b) => b.legal)) slots.push({ position, ball: undefined })
    return slots
  }).flat()
}
