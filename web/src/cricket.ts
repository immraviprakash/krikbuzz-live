import type { Ball, Card, Match } from './live'

// Legacy cached cards may predate explicit batting order metadata.
export const clubs = {
  waves: {
    name: 'Mumbai Waves',
    short: 'Waves',
    players: [
      'S. Kale',
      'V. Anand',
      'D. Joshi',
      'P. Shah',
      'N. Dubey',
      'A. Deshmukh',
      'K. Patel',
      'R. Khan',
      'M. Ali',
      'S. Kulkarni',
      'T. Bose',
    ],
  },
  bolts: {
    name: 'Bengaluru Bulls',
    short: 'Bulls',
    players: [
      'N. Rao',
      'D. Singh',
      'V. Das',
      'S. Iyer',
      'A. Sharma',
      'R. Mehta',
      'S. Jain',
      'H. Reddy',
      'B. Kumar',
      'F. Ahmed',
      'G. Nair',
    ],
  },
  neutral: { name: 'Batting side', short: 'Batting side', players: [] },
}
export type Team = keyof typeof clubs
const roster = new Map<string, Team>()
for (const key of Object.keys(clubs) as Team[])
  for (const player of clubs[key].players) roster.set(player, key)

export function teamOf(c: Pick<Card,'team'> & Partial<Pick<Card,'bat'>>): Team {
  if (c.team === clubs.waves.name) return 'waves'
  if (c.team === clubs.bolts.name || c.team === 'Bengaluru Bolts') return 'bolts'
  if (c.team) return 'neutral'
  let team: Team | undefined
  for (const name of Object.keys(c.bat ?? {})) {
    const member = roster.get(name)
    if (!member || (team && team !== member)) return 'neutral'
    team = member
  }
  return team ?? 'neutral'
}
export const opposing = (team: Team): Team =>
  team === 'bolts' ? 'waves' : team === 'waves' ? 'bolts' : 'neutral'
export const otherName = (team: Team) =>
  team === 'neutral' ? 'Opposition' : clubs[opposing(team)].name
export const currentCard = (m: Match) => m.cards.reduce((a, b) => (a.number > b.number ? a : b))
export const projection = (c: Card) =>
  c.number === 1 && !c.ended && c.legalBalls > 0 ? Math.round((c.runs * 120) / c.legalBalls) : null
const wicketsIn = (c: Card, n: number) => c.dismissals
  ? c.dismissals.filter(d => d.over === n).length
  : c.falls.filter(([, , ball]) => Math.ceil(ball / 6) === n).length
export const deliveryCount = (c: Card) => c.legalBalls + c.nb + (c.wideBalls ?? c.wd)
export const completed = (c: Card) => Math.floor(c.legalBalls / 6)
export const recentTotals = (c: Card) => c.overs.slice(Math.max(0, completed(c) - 5), completed(c))
export const boundary = (b: Ball) => b.batterRuns === 4 || b.batterRuns === 6 || !!b.decisions?.includes("FOUR")

// A partial history cannot establish which bowler delivered a missing maiden.
export function maidens(card: Card, groups?: Map<number, Ball[]>) {
  if (card.wideBalls !== undefined) return new Map(Object.entries(card.bowl).map(([name, p]) => [name, p.m ?? 0]))
  const counts = new Map<string, number>()
  for (let n = 1; n <= completed(card); n++) {
    if (card.overs[n - 1] !== 0) continue
    const bowler = groups?.get(n)?.[0]?.bowler
    if (!bowler) return undefined
    counts.set(bowler, (counts.get(bowler) ?? 0) + 1)
  }
  return counts
}

export function partnerships(card: Card) {
  const ends = card.falls.map(([, runs, legal]) => ({ runs, legal }))
  const last = ends.at(-1)
  if (card.runs !== (last?.runs ?? 0) || card.legalBalls !== (last?.legal ?? 0))
    ends.push({ runs: card.runs, legal: card.legalBalls })
  return ends.map((end, i) => ({
    runs: end.runs - (ends[i - 1]?.runs ?? 0),
    balls: end.legal - (ends[i - 1]?.legal ?? 0),
  }))
}

export const resultText = (result: string) =>
  result.replace("Bengaluru Bolts","Bengaluru Bulls").replace(/(\d+) (wicket|run)\(s\)/, (_, n, unit) => n + ' ' + unit + (n === '1' ? '' : 's'))
export type Filter = 'All deliveries' | 'Boundaries' | 'Wickets'
export const matchesFilter = (b: Ball, f: Filter) =>
  f === 'All deliveries' || (f === 'Boundaries' ? boundary(b) : b.wicket)
export const deliveryNumber = (b: Ball) => b.over - 1 + '.' + b.ballInOver
export const extraCode = (b: Ball) => !b.legal ? (b.outcome.startsWith('wd') ? 'WD' : 'NB')
  : b.decisions?.includes('BYE') ? 'B' : b.decisions?.includes('LEG_BYE') ? 'LB' : ''
export function outcome(b: Ball) {
  const runs = b.totalRuns + (b.totalRuns === 1 ? ' run' : ' runs')
  if (!b.legal) {
    const kind = extraCode(b) === 'WD' ? 'Wide' : 'No-ball'
    const bat = b.batterRuns === 4 ? ' + four' : b.batterRuns === 6 ? ' + six' : ''
    return kind + bat + (b.totalRuns > 1 ? ' · ' + runs : '') + (b.wicket ? ' · Wicket' : '')
  }
  if (b.wicket) return b.totalRuns ? 'Wicket · ' + runs : 'Wicket'
  if (extraCode(b)) return (extraCode(b) === 'B' ? 'Byes' : 'Leg-byes') + ' · ' + runs
  if (b.decisions?.includes('NOT_OUT')) return 'Not out'
  return ({'0': 'Dot ball', '4': 'Four', '6': 'Six'})[b.outcome] || runs
}

export function battingTeam(m: Match, innings: number): Team {
  const order = m.battingOrder?.[innings - 1]
  if (order === clubs.waves.name) return 'waves'
  if (order === clubs.bolts.name || order === 'Bengaluru Bolts') return 'bolts'
  const card = m.cards.find((c) => c.number === innings)
  return card ? teamOf(card) : opposing(teamOf(currentCard(m)))
}

// Zero means the next physical delivery locks the target, even if it is illegal.
export function ballsBeforeTarget(m: Match) {
  const w = m.window
  if (!w) return null
  const c = currentCard(m)
  if (w.innings !== c.number) return c.ended && w.over === 1 ? 0 : null
  const remaining = (w.over - 1) * 6 - c.legalBalls
  return remaining >= 0 && remaining <= 6 ? remaining : null
}
// Only collapse known score-only clauses next to the matching outcome label.
// Keep richer prose, dismissals and any following milestone intact.
export function deliveryDetail(b: Ball) {
  const { bowler, striker, comment } = b
  // Keep the model's actual verified sentence even if it matches a stock clause.
  if (comment && (b.commentStatus === 'ai' || b.commentStatus === 'cached')) return comment
  if (!bowler || !striker) return comment || striker || bowler || ''
  const matchup = bowler + ' to ' + striker
  if (!comment) return matchup
  if (b.wicket) return comment
  const phrases: Record<string, [string, string]> = {
    '0': ['dot ball', `No run for ${striker} against ${bowler}`],
    '1': ['one run', `${striker} takes a single off ${bowler}`],
    '2': ['two runs', `Two for ${striker} off ${bowler}`],
    '3': ['three runs', `${striker} takes three off ${bowler}`],
    '4': ['four', `Four for ${striker} off ${bowler}`],
    '6': ['six', `${striker} hits ${bowler} for six`],
    wd: ['wide', `${bowler} sends down a wide to ${striker}`],
    nb: ['no-ball', `No-ball from ${bowler} to ${striker}`],
    nb4: ['four off a no-ball', `Four for ${striker} off a no-ball from ${bowler}`],
  }
  const pair = phrases[b.outcome]
  if (!pair) return comment
  for (const clause of [matchup + ': ' + pair[0], pair[1]]) {
    if (comment === clause || comment === clause + '.') return matchup
    if (comment.startsWith(clause + '. ')) return matchup + comment.slice(clause.length)
  }
  return comment
}
export function treatment(b: Ball) {
  return b.wicket
    ? 'out'
    : !b.legal
      ? 'extra'
      : b.outcome === '6'
        ? 'six'
        : b.outcome === '4'
          ? 'four'
          : b.outcome === '0'
            ? 'maiden-ball'
            : ''
}
export type Over = {
  number: number
  runs: number | undefined
  rows: Ball[]
  wickets: number
  complete: boolean
  active: boolean
  known: boolean
}
export function summarize(c: Card, n: number, rows: Ball[]): Over {
  const complete = n <= completed(c)
  const started = n <= c.overs.length
  const legal = complete ? 6 : c.legalBalls % 6
  const wickets = wicketsIn(c, n)
  return {
    number: n,
    runs: c.overs[n - 1],
    rows,
    wickets,
    complete,
    active: !c.ended && !complete && n === completed(c) + 1,
    known:
      started &&
      rows.length > 0 &&
      rows.filter((b) => b.legal).length === legal &&
      rows.reduce((sum, b) => sum + b.totalRuns, 0) === c.overs[n - 1],
  }
}

// Index each delivery once. A new delivery replaces only the affected bucket.
export type Groups = Map<number, Map<number, Ball[]>>
export function groupBalls(cycle: number, balls: Ball[], prior: Groups = new Map()): Groups {
  const result = new Map(prior)
  for (const ball of balls) {
    if (ball.cycle !== cycle) continue
    if (!result.has(ball.innings) || result.get(ball.innings) === prior.get(ball.innings))
      result.set(ball.innings, new Map(prior.get(ball.innings)))
    const overs = result.get(ball.innings)!
    const bucket = overs.get(ball.over) || []
    const last = bucket.at(-1)
    const rows =
      !last || last.seq < ball.seq
        ? [...bucket, ball]
        : [...bucket.filter((b) => b.seq !== ball.seq), ball].sort((a, b) => a.seq - b.seq)
    overs.set(ball.over, rows)
  }
  return result
}

export type Point = {
  over: number
  legal: number
  total: number
  runs: number
  wickets: number
  completed: boolean
}
export function progress(c: Card): Point[] {
  let total = 0
  return c.overs.map((runs, i) => {
    total += runs
    return {
      over: i + 1,
      legal: Math.min(c.legalBalls, (i + 1) * 6),
      total,
      runs,
      wickets: wicketsIn(c, i + 1),
      completed: i < completed(c),
    }
  })
}

export function equivalentScore(p: Point, opponent: Point[], overs?: Map<number, Ball[]>) {
  const end = opponent[p.over - 1]
  if (p.completed) return end?.completed ? end.total : undefined
  if (p.legal % 6 === 0) {
    // An extra at the start of an over adds runs without moving the legal-ball axis.
    return p.legal === 0
      ? 0
      : opponent[p.over - 2]?.completed
        ? opponent[p.over - 2].total
        : undefined
  }
  return overs?.get(p.over)?.find((b) => b.legal && b.score.legalBalls === p.legal)?.score.runs
}
