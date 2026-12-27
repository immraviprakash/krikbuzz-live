import type { Team } from './cricket'

export function Crest({ team }: { team: Team }) {
  return <svg viewBox="0 0 100 86" aria-hidden="true" fill="currentColor">
    {team === 'bolts' ? (
      <path fillRule="evenodd" d="M1 6Q10 29 32 18Q50 10 68 18Q90 29 99 6Q99 31 77 35L85 36L71 46L62 71L50 79L38 71L29 46L15 36L23 35Q1 31 1 6ZM26 34L43 45L38 44ZM74 34L57 45L62 44ZM40 59L47 63L46 67L42 65ZM60 59L53 63L54 67L58 65Z" />
    ) : team === 'waves' ? (
      <path d="M1 50C21 27 29 5 52 5C72 5 90 21 98 38C77 22 64 29 51 42C37 57 22 66 1 50ZM6 57C29 71 43 56 57 42C71 28 86 32 98 44C79 36 70 48 61 58C47 74 26 78 6 57ZM27 73C52 84 69 43 85 44Q93 44 98 49Q86 46 76 61C63 81 50 86 27 73Z" />
    ) : <path d="M18 41H82" stroke="currentColor" strokeWidth="5" />}
  </svg>
}
export function Emblem({ team }: { team: Team }) {
  return (
    <svg viewBox="0 0 36 36" className="emblem" aria-hidden="true" data-team={team}>
      <circle cx="18" cy="18" r="17" fill="var(--crest)" />
      <g color="white" transform="translate(3 3) scale(.833)"><Crest team={team} /></g>
    </svg>
  )
}
