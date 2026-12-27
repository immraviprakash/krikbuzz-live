// Injected by the build with the exact static entry assets.
const CACHE = 'krik-shell-' + VERSION
self.addEventListener('install', (event) =>
  event.waitUntil(
    caches
      .open(CACHE)
      .then((c) => c.addAll(SHELL))
      .then(() => self.skipWaiting()),
  ),
)
self.addEventListener('activate', (event) =>
  event.waitUntil(
    (async () => {
      for (const key of await caches.keys())
        if (key.startsWith('krik-shell-') && key !== CACHE) await caches.delete(key)
      await self.clients.claim()
    })(),
  ),
)
self.addEventListener('fetch', (event) => {
  const req = event.request,
    u = new URL(req.url)
  if (
    req.method !== 'GET' ||
    u.origin !== location.origin ||
    u.search ||
    req.headers.has('Authorization')
  )
    return
  const path =
    req.mode === 'navigate' &&
    ['/', '/scorecard', '/predictions', '/rankings', '/chat', '/profile', '/settings'].includes(
      u.pathname,
    )
      ? '/'
      : u.pathname
  if (!SHELL.includes(path)) return
  if (req.mode === 'navigate') {
    // Fetch current HTML on revisits so the previous shell never pins obsolete asset hashes.
    event.respondWith(
      (async () => {
        try {
          const page = await fetch(req, { cache: 'no-cache', signal: AbortSignal.timeout(4500) })
          if (page.ok) return page
        } catch {
          /* Offline or unreachable. */
        }
        return (await (await caches.open(CACHE)).match('/')) || Response.error()
      })(),
    )
    return
  }
  event.respondWith(
    caches.open(CACHE).then(async (cache) => (await cache.match(path)) || fetch(req)),
  )
})
self.addEventListener('push', (event) => {
  const { text, seq } = event.data.json()
  event.waitUntil(
    self.registration.showNotification('Krikbuzz · Wicket', {
      body: text,
      tag: 'ball-' + seq,
      icon: '/mark.svg',
    }),
  )
})
self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  event.waitUntil(self.clients.openWindow('/'))
})
