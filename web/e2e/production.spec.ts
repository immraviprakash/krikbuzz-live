import { expect, test } from '@playwright/test'

test('fresh and stale offline visits resume at the snapshot cursor and cache only public resources', async ({
  page,
  context,
}) => {
  const cursors: number[] = []
  const requests: string[] = []
  page.on('request', (req) => requests.push(req.url()))
  page.on('websocket', (socket) => cursors.push(Number(new URL(socket.url()).searchParams.get('since'))))
  await page.goto('/scorecard')
  await expect(page.getByText(/Live simulation/).first()).toBeVisible()
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready
    const old = JSON.parse(localStorage.getItem('public-score-v1')!)
    old.stamp -= 45 * 86400000
    old.match.lastSeq = 0
    localStorage.setItem('public-score-v1', JSON.stringify(old))
  })
  await context.setOffline(true)
  await page.reload()
  await expect(page.getByText(/Offline · saved score/).first()).toBeVisible()
  await context.setOffline(false)
  await expect(page.getByText(/Live simulation/).first()).toBeVisible()
  expect(requests.filter((url) => url.endsWith('/snapshot')).length).toBeGreaterThanOrEqual(2)
  expect(requests.some((url) => url.includes('/balls?since=0'))).toBe(false)
  expect(cursors.at(-1)).toBeGreaterThan(0)
  const cached = await page.evaluate(async () => {
    const entries = await Promise.all((await caches.keys()).map(async (key) => (await caches.open(key)).keys()))
    return entries.flat().map((r) => new URL(r.url).pathname)
  })
  expect(cached).toContain('/appearance.js')
  expect(cached.some((path) => path.startsWith('/api/'))).toBe(false)
})

test('direct navigation loads each production route and missing assets do not return stale HTML', async ({ request }) => {
  for (const path of ['/', '/scorecard', '/predictions', '/rankings', '/chat', '/profile', '/settings']) {
    const result = await request.get(path)
    expect(result.status()).toBe(200)
    expect(await result.text()).toContain('id="root"')
    expect(result.headers()['cache-control']).toBe('no-cache')
  }
  expect((await request.get('/assets/not-a-real-build.js')).status()).toBe(404)
  expect((await request.get('/sw.js')).headers()['cache-control']).toBe('no-cache')
})
