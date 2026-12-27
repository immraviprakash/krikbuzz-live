import { chromium } from '@playwright/test'
import { spawn } from 'node:child_process'
import assert from 'node:assert/strict'
if (!/^browser_[0-9a-f]{32}$/.test(process.env.TEST_SCHEMA || ''))
  throw Error('Run scripts/browser.py --restart against a disposable schema')
const url = 'http://127.0.0.1:8011'
async function launch() {
  const p = spawn(
    process.env.KRIKBUZZ_TEST_PYTHON || 'python',
    [
      '-c',
      `import uvicorn,threading,sys; server=uvicorn.Server(uvicorn.Config('app.main:app',port=8011,access_log=False)); threading.Thread(target=lambda:(sys.stdin.readline(),setattr(server,'should_exit',True)),daemon=True).start();server.run()`,
    ],
    {
      cwd: '../server',
      windowsHide: true,
      stdio: ['pipe', 'inherit', 'inherit'],
      env: { ...process.env, ORIGINS: url },
    },
  )
  for (let i = 0; i < 80; i++) {
    if (
      await fetch(url + '/api/health')
        .then((r) => r.ok)
        .catch(() => false)
    )
      return p
    await new Promise((r) => setTimeout(r, 150))
  }
  p.stdin.end()
  throw Error('server unavailable')
}
const browser = await chromium.launch({ channel: 'chrome' })
let p
try {
  p = await launch()
  const a = await browser.newPage(),
    b = await browser.newPage()
  const seq = async (page) => Number(await page.locator('[data-seq]').getAttribute('data-seq'))
  await Promise.all([a.goto(url), b.goto(url)])
  const login = await a.request.post(url + '/api/auth/login', {
    data: { email: 'restart@example.test', password: 'test-restart-only' },
  })
  assert(login.ok())
  const token = (await login.json()).token
  const start = Math.max(await seq(a), await seq(b))
  await b
    .getByText(/Live simulation/)
    .first()
    .waitFor()
  await b.context().setOffline(true)
  await a.waitForFunction(
    (x) => Number(document.querySelector('[data-seq]').dataset.seq) >= x,
    start + 2,
  )
  await b.context().setOffline(false)
  await b.waitForFunction(
    (x) => Number(document.querySelector('[data-seq]').dataset.seq) >= x,
    start + 2,
  )
  const before = await seq(b)
  const snapshot = async () => (await a.request.get(url + '/api/matches/demo/snapshot')).json()
  const toss = (await snapshot()).toss
  assert(toss?.winner)
  p.stdin.end()
  await new Promise((r) => p.once('exit', r))
  await a
    .getByText(/Reconnecting/)
    .first()
    .waitFor()
  p = await launch()
  for (const page of [a, b])
    await page.waitForFunction(
      (x) => Number(document.querySelector('[data-seq]').dataset.seq) > x,
      before,
    )
  assert(Math.abs((await seq(a)) - (await seq(b))) <= 1)
  const session = await a.request.get(url + '/api/matches/demo/predictions', {
    headers: { Authorization: 'Bearer ' + token },
  })
  assert(session.ok())
  assert.deepEqual((await snapshot()).toss,toss)
  console.log({ start, before, after: [await seq(a), await seq(b)] })
} finally {
  p?.stdin.end()
  await browser.close()
}
