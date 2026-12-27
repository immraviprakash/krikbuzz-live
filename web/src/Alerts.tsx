import { useEffect, useState } from 'react'
import { api, useStatus } from './live'
import { useAccount } from './Account'

const supported =
  import.meta.env.PROD &&
  'PushManager' in window &&
  'serviceWorker' in navigator &&
  'Notification' in window
const denied = 'Notification permission denied. Allow notifications in your browser settings.'

export function Alerts() {
  const { session } = useAccount(),
    status = useStatus()
  const [key, save] = useState(''),
    [on, set] = useState(false),
    [busy, wait] = useState(false),
    [error, fail] = useState(''),
    [hint, describe] = useState('Checking availability…'),
    [retry, check] = useState(0)
  const token = session?.token
  const online = status === 'Live simulation'
  useEffect(() => {
    if (!supported || !online || !token) return
    const ctrl = new AbortController()
    const timer = setTimeout(() => {
      ctrl.abort()
      fail('Could not check wicket alerts.')
    }, 10000)
    save('')
    fail('')
    describe('Checking availability…')
    api<{ key: string | null }>('/api/alerts', undefined, token, ctrl.signal)
      .then(async (data) => {
        if (ctrl.signal.aborted) return
        if (!data.key) {
          set(false)
          return describe('The match server has wicket alerts turned off.')
        }
        const sub = await (await navigator.serviceWorker.ready).pushManager.getSubscription()
        if (ctrl.signal.aborted) return
        save(data.key)
        set(!!sub && localStorage.alerts === String(session?.user.id))
        describe(Notification.permission === 'denied' ? denied : '')
      })
      .catch(() => {
        if (!ctrl.signal.aborted) fail('Could not check wicket alerts.')
      })
      .finally(() => clearTimeout(timer))
    return () => {
      clearTimeout(timer)
      ctrl.abort()
    }
  }, [token, session?.user.id, online, retry])
  async function toggle() {
    if (busy || !online || !key) return
    wait(true)
    fail('')
    try {
      if (!on) {
        const permission = await Notification.requestPermission()
        if (permission === 'denied') return describe(denied)
        if (permission !== 'granted') return fail('Permission dismissed. Alerts are still off.')
      }
      const manager = (await navigator.serviceWorker.ready).pushManager
      const sub =
        (await manager.getSubscription()) ||
        (!on ? await manager.subscribe({ userVisibleOnly: true, applicationServerKey: key }) : null)
      if (sub) {
        const keys = on ? null : sub.toJSON().keys
        if (!on && !keys) throw Error()
        const result = await api<{ subscribed: boolean }>(
          '/api/alerts',
          { endpoint: sub.endpoint, keys },
          token,
        )
        if (result.subscribed !== !on) throw Error()
        if (on) {
          // The server already removed this endpoint, even if browser cleanup fails.
          await sub
            .unsubscribe()
            .catch(() => fail('Alerts are off. Check your browser subscription settings.'))
        }
      }
      localStorage.alerts = on ? '' : String(session?.user.id)
      set(!on)
      describe(Notification.permission === 'denied' ? denied : '')
    } catch {
      fail('Could not update wicket alerts. Check your connection and try again.')
    } finally {
      wait(false)
    }
  }
  const message = !supported
    ? 'This browser does not support wicket alerts.'
    : !online
      ? 'Reconnect to manage alerts.'
      : busy
        ? 'Updating alerts…'
        : hint ||
          (on ? 'Wicket alerts are on for this device.' : 'Get notified when a wicket falls.')
  return (
    <section className="panel">
      <h2>Notifications</h2>
      <label className="row">
        Wicket alerts
        <input
          type="checkbox"
          role="switch"
          checked={on}
          aria-describedby="alerts-status"
          disabled={busy || !online || !key || (!on && hint === denied)}
          onChange={toggle}
        />
      </label>
      <p id="alerts-status" className="muted mt-2 text-sm" role="status">
        {error ? '' : message}
      </p>
      {error && <p role="alert">{error}</p>}
      {online && error && !key && (
        <button className="link" onClick={() => check(retry + 1)}>
          Retry
        </button>
      )}
    </section>
  )
}
