import { memo, useMemo, useState } from 'react'
import {
  clubs,
  completed,
  deliveryCount,
  equivalentScore,
  progress,
  recentTotals,
  teamOf,
  type Point,
} from './cricket'
import type { Match, Card, Ball } from './live'

const tabs = ['Over runs', 'Progression', 'Statistics'] as const
const summary = (p: Point) =>
  p.runs +
  (p.runs === 1 ? ' run' : ' runs') +
  (p.wickets ? ' · ' + p.wickets + 'W' : '') +
  (p.completed ? '' : ' · partial')
function MiniStats({ card, m }: { card: Card; m: Match }) {
  const stats = Object.values(card.bat)
  const fours = stats.reduce((n, v) => n + v.four, 0),
    sixes = stats.reduce((n, v) => n + v.six, 0)
  const balls = [...(m.groups?.get(card.number)?.values() || [])].flat()
  const dots =
    balls.length === deliveryCount(card)
      ? balls.filter((b) => b.legal && !b.wicket && !b.totalRuns).length
      : '—'
  const recent = recentTotals(card)
  return (
    <dl className="insight-stats">
      {Object.entries({
        Boundaries: fours + sixes,
        Fours: fours,
        Sixes: sixes,
        'Dots (excl. wickets)': dots,
        Extras: card.wd + card.nb + (card.byes ?? 0) + (card.legByes ?? 0),
        'Last five completed overs': recent.length ? recent.join(' · ') : '—',
      }).map(([name, value]) => (
        <div key={name}>
          <dt>{name}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  )
}

function line(points: Point[], height: (n: number) => number) {
  return '0,160 ' + points.map((p) => p.legal * 5 + ',' + height(p.total)).join(' ')
}

const Chart = memo(function Chart({
  card,
  other,
  otherOvers,
  cumulative,
}: {
  card: Card
  other?: Card
  otherOvers?: Map<number, Ball[]>
  cumulative: boolean
}) {
  const [over, choose] = useState<number>()
  const points = useMemo(() => progress(card), [card])
  const opponent = useMemo(() => (other ? progress(other) : []), [other])
  const max = cumulative
    ? Math.max(50, Math.ceil(Math.max(card.runs, other?.runs || 0) / 50) * 50)
    : Math.max(12, Math.ceil(Math.max(...card.overs) / 4) * 4)
  const y = (n: number) => 160 - (150 * n) / max
  const selected = points[(over ?? points.length) - 1] ?? points.at(-1)
  if (!selected) return <p className="muted mt-4">Figures will appear after the first delivery.</p>
  const equivalent = (p: Point) => equivalentScore(p, opponent, otherOvers)
  const team = clubs[teamOf(card)]
  const readout = (p: Point) =>
    cumulative
      ? team.short +
        ' ' +
        p.total +
        ' after ' +
        p.legal +
        (p.legal === 1 ? ' legal ball' : ' legal balls')
      : summary(p)
  return (
    <>
      <div className="chart-key">
        <span>
          <b>Over {selected.over}</b> · {readout(selected)}
        </span>
        {cumulative && other && (
          <span data-team={teamOf(other)}>
            {clubs[teamOf(other)].short} {equivalent(selected) ?? '· comparison unavailable'}
          </span>
        )}
        {!cumulative && <small>W = wicket · Runs per over</small>}
      </div>
      <div className="plot">
        <div aria-hidden="true" className="scale">
          {[max, max / 2, 0].map((v) => (
            <span key={v}>{v}</span>
          ))}
        </div>
        <svg viewBox="0 0 600 160" preserveAspectRatio="none" aria-hidden="true">
          {[0, max / 2, max].map((v) => (
            <path stroke="var(--line)" key={v} d={'M0 ' + y(v) + 'h600'} />
          ))}
          {cumulative ? (
            <>
              {other && (
                <polyline
                  data-team={teamOf(other)}
                  stroke="var(--team)"
                  strokeDasharray="5 4"
                  fill="none"
                  points={line(opponent, y)}
                  strokeWidth="2"
                  vectorEffect="non-scaling-stroke"
                />
              )}
              <polyline
                fill="none"
                stroke="var(--team)"
                points={line(points, y)}
                strokeWidth="2.5"
                vectorEffect="non-scaling-stroke"
              />
              <path
                d={'M' + selected.legal * 5 + ' ' + y(selected.total) + 'V160'}
                stroke="var(--team)"
                strokeDasharray="3 3"
              />
            </>
          ) : (
            points.map((p, i) => (
              <rect
                key={i}
                x={i * 30 + 5}
                width="20"
                rx="3"
                y={y(p.runs)}
                height={160 - y(p.runs)}
                fill="var(--team)"
                opacity={p === selected ? 1 : p.completed ? 0.55 : 0.8}
              />
            ))
          )}
        </svg>
        <div className={cumulative ? 'chart-controls progression' : 'chart-controls'}>
          {Array.from({ length: 20 }, (_, i) => {
            const p = points[i]
            const label = p
              ? 'Over ' + (i + 1) + ', ' + readout(p)
              : 'Over ' + (i + 1) + ' not played'
            return (
              <button
                key={i}
                disabled={!p}
                aria-label={
                  p && cumulative && other && equivalent(p) != null
                    ? label + ', ' + clubs[teamOf(other)].short + ' ' + equivalent(p)
                    : label
                }
                aria-pressed={selected === p}
                onFocus={() => choose(i + 1)}
                onMouseEnter={() => {
                  if (p) choose(i + 1)
                }}
                onClick={() => choose(i + 1)}
              >
                {!cumulative && p?.wickets ? (
                  <span className="marker" style={{ top: (y(p.runs) / 160) * 100 + '%' }}>
                    {p.wickets > 1 && <span>{p.wickets}</span>}W
                  </span>
                ) : null}
                <span className="x-label">{i + 1}</span>
              </button>
            )
          })}
        </div>
      </div>
      <details className="chart-table">
        <summary>View over figures</summary>
        <div className="scroll" tabIndex={0} role="region" aria-label="Over figures">
          <table>
            <thead>
              <tr>
                <th>Over</th>
                <th>Runs</th>
                <th>Wickets</th>
                <th>Total</th>
                {other && cumulative && <th>{clubs[teamOf(other)].short}</th>}
              </tr>
            </thead>
            <tbody>
              {points.map((p) => (
                <tr key={p.over}>
                  <th>
                    {p.over}
                    {!p.completed ? '*' : ''}
                  </th>
                  <td>{p.runs}</td>
                  <td>{p.wickets}</td>
                  <td>{p.total}</td>
                  {other && cumulative && <td>{equivalent(p) ?? '—'}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {completed(card) !== points.length && <small>* Partial over</small>}
      </details>
    </>
  )
})

export function Insights({ m, card }: { m: Match; card: Card }) {
  const [tab, set] = useState<(typeof tabs)[number]>(tabs[0])
  const other = m.cards.find((c) => c.number !== card.number)
  return (
    <section className="insights panel" aria-label="Match insights">
      <div role="group" aria-label="Chart type" className="filters">
        {tabs.map((t) => (
          <button key={t} aria-pressed={t === tab} onClick={() => set(t)}>
            {t}
          </button>
        ))}
      </div>
      {tab === 'Statistics' ? (
        <MiniStats card={card} m={m} />
      ) : (
        <Chart
          key={card.number}
          card={card}
          other={other}
          otherOvers={other ? m.groups?.get(other.number) : undefined}
          cumulative={tab === 'Progression'}
        />
      )}
    </section>
  )
}
