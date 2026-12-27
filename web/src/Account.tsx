import { Alerts } from './Alerts'
import {
  useRef,
  useEffect,
  useState,
  createContext,
  useContext,
  type FormEvent,
  type ReactNode,
} from 'react'
import { Link, useNavigate, useLocation } from 'react-router'
import { ArrowLeft, LogOut, Monitor, Moon, Sun, Eye, EyeOff, Settings, User } from 'lucide-react'
import { api, ApiError, base, useStatus } from './live'

export type Session = { token: string; user: { name: string; id: number; role: string; username?: string | null; verified?: boolean; provisional?: boolean } }
export const Account = createContext<{
  session: Session | null
  login: () => void
  requestLogout: (trigger: HTMLElement) => void
  save: (s: Session | null) => void
}>({ session: null, login: () => {}, requestLogout: () => {}, save: () => {} })
export const useAccount = () => useContext(Account)
export const initials = (name: string) =>
  name
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => w.charAt(0))
    .join('')
    .toUpperCase()

function BattingPoster({ signup }: { signup: boolean }) {
  const lighting = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const layer = lighting.current!
    const syncMotion = () => {
      layer.style.animationPlayState = document.hidden ? 'paused' : 'running'
    }
    syncMotion()
    document.addEventListener('visibilitychange', syncMotion)
    return () => document.removeEventListener('visibilitychange', syncMotion)
  }, [])

  return (
    <div className="batting-poster" aria-hidden="true">
      <div className="poster-boundary" />
      <div className="poster-turf" />
      <div className="poster-lighting" ref={lighting} />
      {/* Both poses use the same baseline. The oversized layer fades into the sky. */}
      {['batting-stance', 'batting-drive'].map((pose, index) => (
        <div className="poster-player" key={pose} data-active={signup === (index === 1)}>
          <img alt="" className="poster-ghost" src={'/' + pose + '.svg'} />
          <div className="poster-batter">
            <svg className="poster-wicket" viewBox="0 0 58 162" fill="currentColor">
              <path d="M3 10h9v152H3zm21 0h9v152h-9zm21 0h9v152h-9z" />
              <path d="M3 4h8m4 0h6m4 0h7m4 0h7m4 0h7" stroke="currentColor" strokeWidth="6" strokeLinecap="round" />
              <path d="M6 3h44v2H6z" />
            </svg>
            <img alt="" src={'/' + pose + '.svg'} />
          </div>
        </div>
      ))}
    </div>
  )
}

function SecretField({
  confirm = false, signup, busy, invalid, visible, onToggle,
}: {
  confirm?: boolean
  signup: boolean
  busy: boolean
  invalid: boolean
  visible: boolean
  onToggle: () => void
}) {
  const field = confirm ? 'repeat' : 'password'
  const action = (visible ? 'Hide' : 'Show') + (signup ? ' both passwords' : ' password')
  return (
    <div className="auth-control">
      <label htmlFor={'access-' + field}>{confirm ? 'Confirm password' : 'Password'}</label>
      <div className="auth-input">
        <input
          id={'access-' + field}
          name={field}
          type={visible ? 'text' : 'password'}
          autoComplete={signup ? 'new-password' : 'current-password'}
          minLength={8}
          maxLength={128}
          required
          readOnly={busy}
          aria-invalid={invalid}
          aria-describedby={invalid ? 'auth-error' : signup && !confirm ? 'password-help' : undefined}
        />
        <button type="button" aria-label={action} disabled={busy} onClick={onToggle}
          aria-controls={signup ? 'access-password access-repeat' : 'access-password'}>
          {visible ? <EyeOff size={20} /> : <Eye size={20} />}
        </button>
      </div>
    </div>
  )
}

const handlePattern = /^[A-Za-z0-9_]{3,20}$/
const handleHint = 'Use 3–20 letters, numbers or underscores.'
type Step = 'login' | 'signup' | 'verify' | 'forgot' | 'recover' | 'new'
type Challenge = {
  attempt: string; destination: string; retryAfter: number; expiresAt: string; serverTime: string
}

function CodeField({ busy, invalid, seconds }: { busy: boolean; invalid: boolean; seconds: number }) {
  const [digits, setDigits] = useState('')
  const [cursor, move] = useState(0)
  const [malformed, warn] = useState(false)
  const display = [Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, '0')).join(':')
  return (
    <div className="auth-control">
      <label htmlFor="access-code">Verification code</label>
      <div className="code-slots" data-invalid={invalid || malformed}>
        <input id="access-code" name="code" type="text" autoComplete="one-time-code"
          inputMode="numeric" pattern="[0-9]{6}" required readOnly={busy || !seconds} value={digits}
          onSelect={e => move(e.currentTarget.selectionStart ?? 0)}
          onClick={e => {
            if (!e.detail) return
            const input = e.currentTarget
            const rect = input.getBoundingClientRect()
            const pos = Math.min(digits.length, Math.max(0, Math.floor(6 * (e.clientX - rect.left) / rect.width)))
            input.setSelectionRange(pos, pos + 1)
            move(pos)
          }}
          onChange={e => {
            const value = e.target.value
            const valid = /^[0-9]{0,6}$/.test(value)
            warn(!valid)
            if (valid) {
              setDigits(value)
              move(e.target.selectionStart ?? value.length)
            }
          }}
          onPaste={e => {
            const text = e.clipboardData.getData('text')
            if (/^[0-9]{6}$/.test(text)) e.currentTarget.select()
          }}
          aria-invalid={invalid || malformed}
          aria-describedby={'code-hint' + (invalid ? ' auth-error' : '')} />
        {Array.from({ length: 6 }, (_, i) =>
          <span key={i} aria-hidden="true" data-active={i === Math.min(5, cursor)}>{digits[i]}</span>)}
      </div>
      <small id="code-hint" className="muted">
        {seconds ? <span role="timer">Code expires in {display}</span> :
          <span role="status">Code expired. Start again to request a new code.</span>}
      </small>
      {malformed && <p className="form-error" role="alert">Use six digits only.</p>}
    </div>
  )
}

export function Access({ close }: { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { save } = useAccount()
  const { pathname } = useLocation()
  const offline = useStatus() !== 'Live simulation'
  const [step, setStep] = useState<Step>('login')
  const [visible, setVisible] = useState(false)
  const visibility = { visible, onToggle: () => setVisible(value => !value) }
  const [busy, wait] = useState(false)
  const [invalid, mark] = useState('')
  const [error, set] = useState('')
  const [notice, notify] = useState('')
  const [address, setAddress] = useState('')
  const [details, remember] = useState({ name: '', username: '' })
  const [challenge, setChallenge] = useState<Challenge>()
  const [grant, authorize] = useState('')
  const [remaining, countdown] = useState(0)
  const [expiresIn, setExpiry] = useState(0)
  const submitting = useRef(false)
  const signup = step === 'signup'
  const login = step === 'login'
  const codeStep = step === 'verify' || step === 'recover'
  const reset = step === 'new'
  const purpose = step === 'verify' ? 'signup' : 'reset'
  const submitText = {
    login: 'Log in', signup: 'Create account', verify: 'Verify email',
    forgot: 'Send reset code', recover: 'Verify code', new: 'Update password',
  }[step]

  function change(next: Step, message = '') {
    setVisible(false)
    mark('')
    set('')
    notify(message)
    setStep(next)
    if (next !== 'new') authorize('')
    if (next !== 'verify' && next !== 'recover') setChallenge(undefined)
  }
  function validation(field: string) {
    return {
      'aria-invalid': invalid === field,
      'aria-describedby': invalid === field ? 'auth-error' : undefined,
    }
  }
  useEffect(() => {
    if (!challenge) return
    const now = Date.now()
    const cooldown = now + 1000 * challenge.retryAfter
    // Anchor both clocks to the response so an incorrect device date does not extend a code.
    const ttl = Date.parse(challenge.expiresAt) - Date.parse(challenge.serverTime)
    const deadline = now + (Number.isFinite(ttl) ? ttl : 0)
    function tick() {
      countdown(Math.max(0, Math.ceil((cooldown - Date.now()) / 1000)))
      setExpiry(Math.max(0, Math.ceil((deadline - Date.now()) / 1000)))
      if (Date.now() >= Math.max(deadline, cooldown)) window.clearInterval(timer)
    }
    const timer = window.setInterval(tick, 1000)
    tick()
    document.addEventListener('visibilitychange', tick)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [challenge])
  useEffect(() => {
    const box = dialog.current!
    const trigger = document.activeElement
    box.showModal()
    return () => {
      box.close()
      if (trigger instanceof HTMLElement && trigger.isConnected)
        trigger.focus({ preventScroll: true })
      else
        document.querySelector<HTMLButtonElement>('header button')?.focus({ preventScroll: true })
    }
  }, [])
  useEffect(() => {
    const box = dialog.current!
    if (matchMedia('(pointer: fine)').matches) box.querySelector('input')?.focus({ preventScroll: true })
    else box.querySelector<HTMLButtonElement>('.auth-back')?.focus({ preventScroll: true })
    box.scrollTop = 0
  }, [step, challenge])
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (submitting.current || offline) return
    const form = e.currentTarget
    const fields = new FormData(form)
    const get = (name: string) => String(fields.get(name) ?? '')
    const password = get('password')
    const email = get('email').trim()
    const username = get('username')
    const name = get('name').trim()
    function reject(field: string, message: string) {
      mark(field)
      set(message)
      form.querySelector<HTMLInputElement>('[name="' + field + '"]')?.focus()
    }
    const resend = (e.nativeEvent as SubmitEvent).submitter?.id === 'resend'
    if (signup && !name) return reject('name', 'Enter your full name.')
    if (signup && !handlePattern.test(username)) return reject('username', handleHint)
    if (login && !email) return reject('email', 'Enter your email or username.')
    if ((signup || step === 'forgot') && (!email || !form.querySelector<HTMLInputElement>('[name=email]')!.validity.valid))
      return reject('email', 'Enter a valid email address.')
    if ((signup || login || reset) && password.length < 8)
      return reject('password', 'Use at least 8 characters for your password.')
    if ((signup || reset) && password !== get('repeat')) return reject('repeat', 'Passwords must match.')
    if (codeStep && (resend ? remaining > 0 : !expiresIn)) return
    if (codeStep && !resend && get('code').length !== 6) return reject('code', 'Enter the six-digit code.')
    submitting.current = true
    wait(true)
    mark('')
    set('')
    notify('')
    try {
      if (login) {
        save(await api<Session>('/api/auth/login', { email, password }))
        close()
      } else if (signup || step === 'forgot') {
        if (signup) remember({ name, username })
        setAddress(email)
        const sent = await api<Challenge>(signup ? '/api/auth/signup' : '/api/auth/reset',
          signup ? { name, username, email, password } : { email })
        setChallenge(sent)
        change(signup ? 'verify' : 'recover')
      } else if (reset) {
        await api('/api/auth/reset/complete', { attempt: grant, password })
        change('login', 'Password updated. Log in with your new password.')
      } else if (challenge) {
        const path = '/api/auth/' + purpose
        const attempt = challenge.attempt
        if (resend) {
          setChallenge(await api<Challenge>(path + '/resend', { attempt }))
          notify('New code requested. Use only the latest code.')
        } else if (step === 'verify') {
          save(await api<Session>(path + '/verify', { attempt, code: get('code') }))
          close()
        } else {
          const proof = await api<{ attempt: string }>(path + '/verify', { attempt, code: get('code') })
          authorize(proof.attempt)
          change('new', 'Email verified.')
        }
      }
    } catch (e) {
      if (signup && e instanceof ApiError && (e.status === 409 || e.message.includes('username')))
        reject('username', 'Choose another username. This one is reserved or taken.')
      else if (e instanceof ApiError && e.status === 429)
        set('Too many requests. Wait before trying again.')
      else if (codeStep && e instanceof ApiError && e.status === 400)
        reject('code', resend ? 'Code expired. Choose Change email and start again.' : e.message)
      else if (e instanceof ApiError && e.status < 500) set(e.message)
      else set('Service unavailable. Please try again later.')
    } finally {
      submitting.current = false
      wait(false)
    }
  }
  return (
    <dialog
      ref={dialog}
      aria-labelledby="access"
      aria-describedby="access-description"
      onKeyDown={(e) => {
        if (e.key !== 'Tab') return
        const controls = e.currentTarget.querySelectorAll<HTMLElement>(
          'button:enabled, input:enabled',
        )
        const first = controls[0],
          last = controls[controls.length - 1]
        if (e.shiftKey ? document.activeElement === first : document.activeElement === last) {
          e.preventDefault()
          const next = e.shiftKey ? last : first
          next?.focus()
        }
      }}
      onCancel={(e) => {
        if (busy) e.preventDefault()
        else close()
      }}
      className="access"
      data-signup={signup || reset}
    >
      <BattingPoster signup={signup || step === 'verify'} />
      <div className="auth-brand" aria-label="Krikbuzz">
        <svg aria-hidden="true" width="36" height="27" viewBox="0 0 48 36">
          <path fill="#ff781f" d="M22 2h15l-9 13H13zM12 17h15L16 34H1z" />
          <path fill="currentColor" d="M29 16h18L35 34H22l8-12h-5z" />
        </svg>
        Krikbuzz
      </div>
      <button className="auth-back" disabled={busy} onClick={close}>
        <ArrowLeft size={18} />{pathname === '/' ? 'Back to match' : 'Go back'}
      </button>
      <div className="auth-side">
        <div className="auth-content">
          <div className="auth-intro" key={step}>
            <h1 id="access">{login || signup
              ? <>{signup ? 'Join' : 'Welcome back to'} <span>Krikbuzz</span></>
              : codeStep ? 'Verify your email' : reset ? 'Set a new password' : 'Forgot password?'}</h1>
            <p id="access-description">{login ? 'Catch up on the match and your predictions.'
              : signup ? 'Predict the next over and climb the rankings.'
              : step === 'forgot' ? 'Enter your account email to request a reset code.'
              : reset ? 'Choose a new password within five minutes.'
              : <>If {step === 'verify' ? 'you can register with' : 'an account exists for'} <strong>{challenge?.destination}</strong>,
                  you’ll receive a six-digit code. Enter it below.</>}</p>
          </div>
          <form noValidate aria-busy={busy} onSubmit={submit}
            onInput={() => { mark(''); set('') }}
            onBlur={e => {
              const input = e.target
              if (!(input instanceof HTMLInputElement) || !input.value) return
              if (signup && input.name === 'username' && !handlePattern.test(input.value)) {
                mark('username')
                set(handleHint)
              }
              if (input.name === 'repeat' && input.value !== input.form?.querySelector<HTMLInputElement>('[name=password]')?.value) {
                mark('repeat')
                set('Passwords must match.')
              }
            }}>
            {signup && <>
              <div className="auth-control">
                <label htmlFor="access-name">Full name</label>
                <div className="auth-input">
                  <input id="access-name" required name="name" maxLength={48}
                    autoComplete="name" defaultValue={details.name} readOnly={busy} {...validation('name')} />
                </div>
              </div>
              <div className="auth-control">
                <label htmlFor="access-username">Username</label>
                <div className="auth-input">
                  <input id="access-username" required name="username" maxLength={20}
                    autoComplete="username" autoCapitalize="none" spellCheck={false}
                    defaultValue={details.username} readOnly={busy} {...validation('username')} />
                </div>
                {invalid === 'username' && <p className="form-error" id="auth-error" role="alert">{error}</p>}
              </div>
            </>}
            {(login || signup || step === 'forgot') && <div className="auth-control">
              <label htmlFor="access-email">{login ? 'Email or username' : 'Email'}</label>
              <div className="auth-input">
                <input id="access-email" required name="email" type={login ? 'text' : 'email'}
                  autoComplete={login ? 'username' : 'email'} autoCapitalize="none" spellCheck={false}
                  maxLength={254} readOnly={busy} value={address} onChange={e => setAddress(e.target.value)}
                  {...validation('email')} />
              </div>
            </div>}
            {codeStep && <CodeField key={challenge?.attempt} seconds={expiresIn} busy={busy} invalid={invalid === 'code'} />}
            {(signup || login || reset) && <div className="auth-password">
              <SecretField key={step} signup={!login} busy={busy} invalid={invalid === 'password'} {...visibility} />
              {!login && <div className="auth-help">
                <small id="password-help">At least 8 characters</small>
              </div>}
            </div>}
            {(signup || reset) && <SecretField confirm signup busy={busy} invalid={invalid === 'repeat'} {...visibility} />}
            {login && <button type="button" disabled={busy} className="auth-link forgot"
              onClick={() => { if (!address.includes('@')) setAddress(''); change('forgot') }}>
              Forgot password?
            </button>}
            {notice && <p role="status" className="auth-notice">{notice}</p>}
            {invalid !== 'username' && <p className="form-error" id="auth-error" role="alert">
              {offline ? 'Reconnect to continue.' : error}
            </p>}
            <button type="submit" className="auth-submit" disabled={busy || offline || (codeStep && !expiresIn)}>
              {busy ? 'Please wait…' : submitText}
            </button>
            {codeStep && <div className="auth-options">
              {expiresIn > 0 ? <button type="submit" id="resend" disabled={busy || offline || remaining > 0}
                className="auth-link">{remaining ? 'Resend in ' + remaining + 's' : 'Resend code'}</button>
                : <button type="button" className="auth-link" disabled={busy || offline || remaining > 0}
                  onClick={() => change(step === 'verify' ? 'signup' : 'forgot', step === 'verify' ? 'Re-enter your password to request a new code.' : '')}>Request new code</button>}
              <button type="button" className="auth-link" disabled={busy}
                onClick={() => change(step === 'verify' ? 'signup' : 'forgot')}>Change email</button>
            </div>}
          </form>
          <button disabled={busy} className="switch-account"
            onClick={() => {
              if (!address.includes('@')) setAddress('')
              change(login ? 'signup' : 'login')
            }}>
            {login ? 'New to Krikbuzz? ' : signup || step === 'verify' ? 'Already registered? ' : ''}
            <span>{login ? 'Sign up' : signup || step === 'verify' ? 'Log in' : 'Back to login'}</span>
          </button>
        </div>
      </div>
    </dialog>
  )
}

export function RoleBadge({ role }: { role: string }) {
  return (
    <span className="role-badge">
      <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor"
        strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <path d="M3 15 13 5l5 5L8 20zM15.5 7.5l5-5M12 7l4 4" />
        <circle cx="18.5" cy="18" r="3" />
      </svg>
      {role}
    </span>
  )
}

export function Avatar() {
  const { login, session, requestLogout } = useAccount()
  const [open, set] = useState(false)
  const btn = useRef<HTMLButtonElement>(null),
    box = useRef<HTMLDivElement>(null)
  const { pathname } = useLocation()
  useEffect(() => {
    set(false)
  }, [pathname])
  useEffect(() => {
    if (!open) return
    function outside(e: Event) {
      if (!box.current?.contains(e.target as Node)) set(false)
    }
    function key(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        set(false)
        btn.current?.focus({ preventScroll: true })
      }
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('focusin', outside)
    document.addEventListener('keydown', key)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('focusin', outside)
      document.removeEventListener('keydown', key)
    }
  }, [open])
  const status = useStatus()
  if (!session)
    return (
      <button className="login-button" aria-label="Log in" disabled={status !== 'Live simulation'} onClick={login}>
        <User aria-hidden size={22} strokeWidth={1.8} /><span>Log in</span>
      </button>
    )
  const { name, role, username } = session.user
  return (
    <div ref={box} className="relative">
      <button
        ref={btn}
        className="avatar"
        aria-label="Account" title="Account"
        data-current={pathname === '/profile' || pathname === '/settings'}
        aria-expanded={open}
        aria-controls={open ? 'account-links' : undefined}
        onClick={() => set(!open)}
      >
        {initials(name)}
      </button>
      {open && (
        <div id="account-links" className="menu panel" onClick={() => set(false)}>
          <div className="flex gap-3 items-center">
            <span className="avatar">{initials(name)}</span>
            <div className="menu-identity">
              <b>{name}</b>
              {username ? <p>@{username}</p> : <RoleBadge role={role} />}
            </div>
          </div>
          <hr />
          <Link to="/profile" aria-current={pathname === '/profile' ? 'page' : undefined}>
            <User size={19} />
            Profile
          </Link>
          <Link to="/settings" aria-current={pathname === '/settings' ? 'page' : undefined}>
            <Settings size={19} />
            Settings
          </Link>
          <hr />
          <button className="menu-logout" onClick={() => requestLogout(btn.current!)}>
            <LogOut size={18} aria-hidden /> Log out
          </button>
        </div>
      )}
    </div>
  )
}
function UsernameClaim({ session }: { session: Session }) {
  const { save } = useAccount()
  const [error, report] = useState('')
  const [pending, wait] = useState(false)
  if (session.user.username) return <p className="muted">@{session.user.username}</p>
  async function claim(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const username = String(new FormData(event.currentTarget).get('username'))
    if (!handlePattern.test(username)) return report(handleHint)
    wait(true)
    try {
      save(await api<Session>('/api/auth/username', { username }, session.token))
    } catch (e) {
      report(e instanceof ApiError ? 'Choose an available, non-reserved username.' : 'Please try again.')
    } finally {
      wait(false)
    }
  }
  return <form className="claim-username" onSubmit={claim}>
    <label htmlFor="claim">Choose a permanent username</label>
    <div className="row">
      <input id="claim" name="username" autoComplete="username" autoCapitalize="none" maxLength={20} required />
      <button type="submit" className="primary" disabled={pending}>Claim</button>
    </div>
    <small>{handleHint}</small>
    {error && <p role="alert">{error}</p>}
  </form>
}

export function Preferences({ children }: { children?: ReactNode }) {
  const { session, requestLogout } = useAccount()
  const [theme, change] = useState(localStorage.theme || 'System')
  const [reduce, set] = useState(localStorage.reduce === 'true')
  const [standardCursor, setStandardCursor] = useState(localStorage.standardCursor === 'true')
  const [message, report] = useState('')
  const [busy, wait] = useState(false)
  const status = useStatus()
  const disabled = busy || status !== 'Live simulation'
  useEffect(() => {
    function sync() {
      change(localStorage.theme || 'System')
      set(localStorage.reduce === 'true')
      setStandardCursor(localStorage.standardCursor === 'true')
    }
    window.addEventListener('storage', sync)
    return () => window.removeEventListener('storage', sync)
  }, [])
  async function checkSimulator() {
    if (disabled || !session) return
    wait(true)
    report('Checking simulator…')
    try {
      await api(base + '/simulate', {}, session.token)
      report('Simulator running')
    } catch (e) {
      report(e instanceof ApiError ? e.message : 'Connection interrupted. Try again.')
    } finally {
      wait(false)
    }
  }
  return (
    <div className="settings stack">
      <Link className="flex gap-2" to="/profile">
        <ArrowLeft /> Back to profile
      </Link>
      <h1>Settings</h1>
      <section className="panel">
        <h2>Appearance</h2>
        <div className="choices" role="group" aria-label="Appearance">
          {['System', 'Light', 'Dark'].map((t) => (
            <button
              key={t}
              aria-pressed={theme === t}
              onClick={() => {
                change(t)
                localStorage.theme = t
                dispatchEvent(new Event('appearance'))
              }}
            >
              {t === 'System' ? <Monitor size={16} /> : t === 'Light' ? <Sun size={16} /> : <Moon size={16} />} {t}
            </button>
          ))}
        </div>
        {theme === 'System' && <p className="muted mt-2">Follows your device theme</p>}
      </section>
      <Alerts />
      {children}
      <section className="panel">
        <h2>Accessibility</h2>
        <label className="row">
          Reduced motion
          <input
            type="checkbox"
            role="switch"
            checked={reduce}
            onChange={() => {
              localStorage.reduce = String(!reduce)
              set(!reduce)
              dispatchEvent(new Event('appearance'))
            }}
          />
        </label>
        <label className="row mt-2">
          Use standard cursor
          <input
            type="checkbox"
            role="switch"
            checked={standardCursor}
            onChange={(event) => {
              const enabled = event.currentTarget.checked
              localStorage.standardCursor = String(enabled)
              setStandardCursor(enabled)
              dispatchEvent(new Event('appearance'))
            }}
          />
        </label>
      </section>
      <section className="panel">
        <h2>Account</h2>
        {session && <UsernameClaim session={session} />}
        {session?.user.provisional ? <small>Guest account. Log out and sign up with a username to verify your email. Guest activity stays separate.</small> : session?.user.verified === false && <small>To verify your email, log out and use Forgot password to set a new password.</small>}
        <div className="row">
          <div>
            <b>{session?.user.name}</b>
            {session && <RoleBadge role={session.user.role} />}
          </div>
          <button disabled={disabled} className="outline-btn logout" onClick={e => requestLogout(e.currentTarget)}>
            <LogOut size={16} />
            Log out
          </button>
        </div>
        {session?.user.role === 'admin' && (
          <button className="link" disabled={disabled} onClick={checkSimulator}>
            Check simulator
          </button>
        )}
        <p role="status">{message || (disabled ? 'Reconnect to manage your account.' : '')}</p>
      </section>
    </div>
  )
}

export function LogoutDialog({ trigger, dismiss, success }: {
  trigger: HTMLElement; dismiss: () => void; success: () => void
}) {
  const { session } = useAccount()
  const navigate = useNavigate()
  const dialog = useRef<HTMLDialogElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const confirm = useRef<HTMLButtonElement>(null)
  const processing = useRef(false)
  const [busy, wait] = useState(false)
  const [error, report] = useState('')
  const [closing, leave] = useState(false)
  useEffect(() => {
    const box = dialog.current!
    box.showModal()
    cancel.current?.focus()
    return () => {
      box.close()
      if (trigger.isConnected) trigger.focus({ preventScroll: true })
      else document.querySelector<HTMLElement>('header .login-button')?.focus({ preventScroll: true })
    }
  }, [trigger])

  function close() {
    if (processing.current || closing) return
    if (document.documentElement.dataset.reduce === 'true' || matchMedia('(prefers-reduced-motion: reduce)').matches) dismiss()
    else leave(true)
  }

  // Animation events can be suppressed by browser settings or a theme change.
  useEffect(() => {
    if (!closing) return
    const timer = window.setTimeout(dismiss, 200)
    return () => clearTimeout(timer)
  }, [closing, dismiss])

  async function logout() {
    if (!session || processing.current || closing) return
    processing.current = true
    wait(true)
    report('')
    try {
      await api('/api/auth/logout', {}, session.token)
    } catch (e) {
      processing.current = false
      wait(false)
      if (!(e instanceof ApiError && e.status === 401))
        report('Couldn’t confirm logout. Check your connection and try again.')
      return
    }
    try { localStorage.removeItem('alerts') } catch { /* Storage can be unavailable. */ }
    success()
    navigate('/', { replace: true })
  }

  return (
    <dialog className="panel logout-confirm" ref={dialog} aria-labelledby="logout-title"
      aria-describedby="logout-description" data-closing={closing}
      onAnimationEnd={e => { if (closing && e.animationName === 'logout-leave') dismiss() }}
      onCancel={e => { e.preventDefault(); close() }}
      onClick={e => {
        if (e.target !== e.currentTarget) return
        const r = e.currentTarget.getBoundingClientRect()
        if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) close()
      }}
      onKeyDown={e => {
        if (e.key !== 'Tab') return
        e.preventDefault()
        if (document.activeElement === cancel.current) confirm.current?.focus()
        else cancel.current?.focus()
      }}>
      <h2 id="logout-title">Log out?</h2>
      <p id="logout-description">Are you sure you want to log out of Krikbuzz Live?</p>
      {error && <p role="alert">{error}</p>}
      <div className="logout-actions">
        <button ref={cancel} aria-disabled={busy} onClick={close}>Cancel</button>
        <button ref={confirm} aria-disabled={busy} onClick={logout}>{busy ? 'Logging out…' : 'Log out'}</button>
      </div>
    </dialog>
  )
}
