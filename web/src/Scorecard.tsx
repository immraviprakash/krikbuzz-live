import { Emblem } from './Emblem'
import { Summary } from './Summary'
import { useEffect, useState } from 'react'
import { Batting, Bowling, overs } from './Match'
import { teamOf, clubs, battingTeam, otherName, currentCard, maidens, partnerships, resultText } from './cricket'
import { useLive, fillHistory, type Match } from './live'

function MatchInfo({m}:{m:Match}) {
  const info = m.toss
  const last = m.recap ?? m.previous
  return <>
    <details className="panel match-info">
      <summary>Match info · Playing XI</summary>
      <p>Match {m.cycle} · T20 · Bengaluru</p>
      {info ? <>
        <p>{info.winner} won the toss and chose to {info.decision} first. {info.order[0]} bat first.</p>
        <small>(C) Captain · (VC) Vice-captain · (WK) Wicketkeeper</small>
        <div className="figures">
          {info.teams.map(t => <section key={t.name}>
            <h3>{t.name}</h3>
            <ol>{t.xi.map(p => <li key={p.id}>
              <b>{p.name}{p.captain && ' (C)'}{p.vice && ' (VC)'}{p.keeper && ' (WK)'}</b>
              <span>{p.role} · {p.hand}-hand bat{p.style && ' · '+p.style}</span>
            </li>)}</ol>
          </section>)}
        </div>
      </> : <small>Toss and team designations unavailable for this match.</small>}
    </details>
    {last && <section className="panel match-result">
      <h2>Match {last.cycle} · {resultText(last.result)}</h2>
      <p>{last.scores.map(s => s.team+' '+s.runs+'/'+s.wickets).join(' · ')}
        {last.ballsLeft != null && ' · '+last.ballsLeft+' balls left'}</p>
      {last.player && <b>Player of the Match · {last.player}</b>}
    </section>}
  </>
}

export function Scorecard() {
  const { match, status } = useLive()
  const m = match!
  const current = currentCard(m)
  const [tab, set] = useState<number>()
  const index = tab ?? current.number
  const c = m.cards.find((v) => v.number === index)
  const waiting = c && !c.ended ? clubs[teamOf(c)].players.filter((name) => !c.bat[name]) : []
  const counts = c && maidens(c, m.groups?.get(index))
  const needsHistory = !!c && !counts
  useEffect(() => {
    if (needsHistory && status === 'Live simulation') fillHistory().catch(() => {})
  }, [needsHistory, status, index, m.cycle])
  const name = (n: number) => clubs[battingTeam(m,n)].name
  return (
    <section className="stack scorecard" data-team={c ? teamOf(c) : 'neutral'}>
      <div className="row">
        <h1>Scorecard</h1>
        {!current.ended && (
          <small>
            {clubs[teamOf(current)].short} ·{' '}
            {status === 'Live simulation' ? 'Batting now' : 'Batting'}
          </small>
        )}
      </div>
      <MatchInfo m={m} />
      <div className="innings-tabs" role="group" aria-label="Innings">
        {[1, 2].map((k) => (
          <button key={k} aria-pressed={index === k} onClick={() => set(k)}>
            <Emblem team={battingTeam(m,k)} />{name(k)}
          </button>
        ))}
      </div>
      <Summary cycle={m.cycle} innings={c?.ended ? index : undefined} complete={!!m.result} />
      {c ? (
        <>
          <div className="panel">
            <h2>Batting · {name(index)}</h2>
            {Object.keys(c.bat).length ? <Batting c={c} full /> : <p>Waiting for the first ball</p>}
            <div className="row part">
              <span>
                Extras ({c.wd} wide runs, {c.nb}{' '}
                {c.nb === 1 ? 'no-ball' : 'no-balls'}, {c.byes ?? 0} byes, {c.legByes ?? 0} leg-byes)
              </span>
              <b>{c.wd + c.nb + (c.byes ?? 0) + (c.legByes ?? 0)}</b>
            </div>
            {!!waiting.length && (
              <p className="waiting">
                <b>Yet to bat</b> · {waiting.join(', ')}
              </p>
            )}
            <div className="row innings-total">
              <strong>Total</strong>
              <span>
                <b>
                  {c.runs}/{c.wickets}
                </b>{' '}
                ({overs(c.legalBalls)} overs)
              </span>
            </div>
          </div>
          <div className="figures">
            <div className="panel">
              <h2>Bowling · {otherName(teamOf(c))}</h2>
              <div className="scroll" tabIndex={0} role="region" aria-label="Bowling figures">
                {Object.keys(c.bowl).length ? (
                  <Bowling c={c} full maidens={counts} />
                ) : (
                  <p>No deliveries yet</p>
                )}
              </div>
              {needsHistory && <small>Maiden figures need earlier deliveries.</small>}
            </div>
            <div className="panel">
              <h2>Fall of wickets</h2>
              {!c.falls.length ? (
                'No wickets yet'
              ) : (
                <div className="scroll" tabIndex={0} role="region" aria-label="Fall of wickets">
                  <table className="falls">
                    <thead>
                      <tr>
                        <th>Wkt</th>
                        <th>Score</th>
                        <th>Batter</th>
                        <th>Overs</th>
                      </tr>
                    </thead>
                    <tbody>
                      {c.falls.map(([name, r, b], n) => (
                        <tr key={n}>
                          <th>{n + 1}</th>
                          <td>{r}</td>
                          <td>{name}</td>
                          <td>{overs(b)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
          {!!c.overs.length && (
            <details className="panel stands">
              <summary>Partnerships · {name(index)}</summary>
              <table>
                <thead>
                  <tr>
                    <th>Stand</th>
                    <th>Runs</th>
                    <th>Legal balls</th>
                  </tr>
                </thead>
                <tbody>
                  {partnerships(c).map(({ runs, balls }, i) => (
                    <tr key={i} className={!c.ended && i === c.wickets ? "at-crease" : undefined}>
                      <th>
                        {i + 1}
                        {!c.ended && i === c.wickets ? ' · Current' : ''}
                      </th>
                      <td>{runs}</td>
                      <td>{balls}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          )}
        </>
      ) : (
        <p>Yet to bat</p>
      )}
    </section>
  )
}
