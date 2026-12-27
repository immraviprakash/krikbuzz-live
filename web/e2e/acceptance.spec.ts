import { register } from './mail'
import { test, expect, type Page } from '@playwright/test'
import { join } from 'node:path'

async function capture(page: Page, name: string) {
  const dir = process.env.E2E_SCREEN_DIR
  if (!dir) return
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({ path: join(dir, name + '.png'), fullPage: true, animations: 'disabled' })
}

// Only the test server created by scripts/browser.py sets this flag. Never
// register synthetic accounts against an ordinary demo or preview instance.
if (process.env.KRIKBUZZ_BROWSER_FIXTURE === '1') {
  test('independent fans, first-wide lock, reconnect and real settlement', async ({
    page,
    browser,
    baseURL,
  }) => {
    test.setTimeout(80000)
    const other = await browser.newPage({ baseURL })
    const viewers = [page, other]
    const names = ['Isha Rao', 'Aryan Shah']
    const endpoint = '/api/matches/demo/predictions'
    try {
      const headers = await Promise.all(
        viewers.map(async (fan, i) => {
          const response = await register(fan.request, {
            data: {
              name: names[i],
              email: 'settle' + i + '@example.test',
              password: 'test-browser-only',
            },
          })
          expect(response.ok()).toBeTruthy()
          await fan.goto('/predictions')
          await expect(fan.getByRole('button', { name: 'Account' })).toBeVisible()
          return { Authorization: 'Bearer ' + (await response.json()).token }
        }),
      )

      // Use a fresh window to give both browser contexts time to submit.
      await expect
        .poll(
          async () => {
            const s = await (await page.request.get('/api/matches/demo/snapshot')).json()
            return !!s.lastSeq && s.lastSeq % 7 <= 3 && !!s.window
          },
          { timeout: 22000 },
        )
        .toBe(true)
      const picks = await Promise.all(
        viewers.map(async (fan, i) => {
          await fan.getByRole('button', { name: i ? '0–5' : '6–10', exact: true }).click()
          const accepted = fan.waitForResponse(
            (r) => r.url().endsWith(endpoint) && r.request().method() === 'POST',
          )
          await fan.getByRole('button', { name: /^Predict .+ runs for Over \d+/i }).click()
          const response = await accepted
          expect(response.status()).toBe(200)
          return response.request().postDataJSON()
        }),
      )
      expect(picks[1]).toEqual({ ...picks[0], bucket: '0-5' })
      const repeat = () => page.request.post(endpoint, { headers: headers[0], data: picks[0] })
      const duplicate = await repeat()
      expect(duplicate.status()).toBe(409)
      expect((await duplicate.json()).detail).toMatch(/already saved/i)

      await Promise.all(viewers.map((fan) => fan.locator('nav a[href="/rankings"]').click()))
      const seq = (fan: Page) => fan.locator('[data-seq]').getAttribute('data-seq').then(Number)
      const before = await seq(other)
      await other.context().setOffline(true)
      await expect.poll(() => seq(page), { timeout: 10500 }).toBeGreaterThanOrEqual(before + 2)
      await other.context().setOffline(false)
      await expect.poll(() => seq(other), { timeout: 9000 }).toBeGreaterThanOrEqual(before + 2)
      await expect(other.getByText(/Live simulation/).first()).toBeVisible()
      await expect
        .poll(() => seq(page), { timeout: 22000 })
        .toBeGreaterThanOrEqual((picks[0].over - 1) * 7 + 1)
      const late = await repeat()
      expect(late.status()).toBe(409)
      expect((await late.json()).detail).toMatch(/window closed/i)

      await Promise.all(
        viewers.map(async (fan, i) => {
          await expect(fan.locator('.ranks .hot')).toContainText(names[i], { timeout: 22000 })
          const data = await (await fan.request.get(endpoint, { headers: headers[i] })).json()
          expect(data.picks).toEqual([
            expect.objectContaining({ status: 'settled', points: i ? 3 : 10, actual: 7 }),
          ])
          for (const name of names) {
            const entry = data.leaderboard.find((r: { name: string }) => r.name === name)
            const cells = fan.locator('.ranks tbody tr').filter({ hasText: name }).locator('td, th')
            await expect(cells.first()).toHaveText(String(entry.rank))
            await expect(cells.last()).toHaveText(String(entry.points))
          }
        }),
      )
      await capture(page, 'rankings')
      await page.goto('/profile')
      await expect(page.getByRole('heading', { name: names[0] })).toBeVisible()
      await expect(page.locator('.career-grid dd')).toHaveText(['1', '10', '1/1', '1'])
      await expect(page.locator('.live-numbers dd')).toHaveText(['10', '#1', '1/1', '100%'])
      await capture(page, 'profile')
      await page.getByRole('link', { name: 'My predictions' }).click()
      await expect(page.getByRole('cell', { name: /\+10/ })).toBeVisible()
      await page.goBack()
      await page.getByRole('link', { name: 'Settings' }).click()
      await expect(page.getByText('Log out')).toBeVisible()
      await expect(page.getByText(/server has wicket alerts turned off/)).toBeVisible()
      await capture(page, 'settings')

      await other.goto('/chat')
      await page.goto('/chat')
      await expect(page.getByRole('button', { name: 'Account' })).toBeVisible()
      for (const [sender, text] of [
        [other, 'Great over!'],
        [page, 'Great shot!'],
      ] as const) {
        const input = sender.getByRole('textbox', { name: 'Message', exact: true })
        await input.fill(text)
        await input.press('Enter')
        await expect(page.locator('article p').filter({ hasText: text })).toHaveCount(1)
      }
      await capture(page, 'chat')
      await page.setViewportSize({ width: 390, height: 844 })
      await capture(page, 'mobile-chat')
    } finally {
      await other.close()
    }
  })
}

async function signedInFixture(page: Page) {
  await page.route('**/api/auth/session', (r) =>
    r.fulfill({
      json: { user: { id: 105, name: 'Test Fan', role: 'fan' }, token: 'test-session' },
    }),
  )
  await page.route('**/api/matches/demo/predictions', async (r) => {
    const response = await page.request.get('/api/matches')
    await r.fulfill({
      json: { cycle: (await response.json())[0].cycle, picks: [], leaderboard: [] },
    })
  })
}

test('wicket alerts use mock permission and subscription, with retry and opt-out', async ({
  page,
}) => {
  await signedInFixture(page)
  const actions: boolean[] = []
  await page.route('**/api/alerts', async (r) => {
    if (r.request().method() === 'GET') return r.fulfill({ json: { key: 'mock-only' } })
    const subscribed = !!r.request().postDataJSON().keys
    actions.push(subscribed)
    return r.fulfill({ json: { subscribed } })
  })
  await page.addInitScript(() => {
    let on = false,
      first = true
    const subscription = {
      endpoint: 'https://fixture.invalid/push',
      toJSON: () => ({ keys: { auth: 'test', p256dh: 'test' } }),
      unsubscribe: async () => {
        on = false
        return true
      },
    }
    Object.defineProperty(window, 'Notification', {
      value: { permission: 'default', requestPermission: async () => 'granted' },
    })
    Object.defineProperty(navigator.serviceWorker, 'ready', {
      value: Promise.resolve({
        pushManager: {
          getSubscription: async () => (on ? subscription : null),
          subscribe: async () => {
            if (first) {
              first = false
              throw Error('Mock subscription failed')
            }
            on = true
            return subscription
          },
        },
      }),
    })
  })
  await page.goto('/settings')
  const toggle = page.getByRole('switch', { name: 'Wicket alerts' })
  await toggle.click()
  await expect(page.getByText(/Could not update wicket alerts/)).toBeVisible()
  await toggle.click()
  await expect(toggle).toBeChecked()
  await toggle.click()
  await expect(toggle).not.toBeChecked()
  await page.evaluate(() => {
    Object.assign(Notification, { requestPermission: async () => 'denied' })
  })
  await toggle.click()
  await expect(toggle).toBeDisabled()
  await expect(page.getByText(/Notification permission denied/)).toBeVisible()
  expect(actions).toEqual([true, false])
})

test('rate limit, moderation outage and retry preserve the draft', async ({ page }) => {
  await signedInFixture(page)
  let attempts = 0
  await page.route('**/api/matches/demo/chat', (r) => {
    if (r.request().method() === 'GET')
      return r.fulfill({ json: { messages: [], moderation: true } })
    const status = ++attempts === 1 ? 429 : 503
    const detail = status === 429 ? 'Retry in 10 seconds.' : 'Moderation offline'
    return r.fulfill({ status, json: { detail } })
  })
  await page.goto('/chat')
  const input = page.getByRole('textbox', { name: 'Message', exact: true })
  await expect(page.getByRole('button', { name: 'Account' })).toBeVisible()
  await expect(page.getByText(/Live simulation/).first()).toBeVisible()
  await expect(input).toBeEnabled()
  await input.fill('Good over!')
  await input.press('Enter')
  await expect(page.getByRole('alert')).toContainText(/10 seconds|retry|too many/i)
  await input.press('Enter')
  await expect(page.getByRole('alert')).toContainText('Your draft is still here')
  await expect(input).toBeEnabled()
  await expect(input).toHaveValue('Good over!')
  await page.getByRole('button', { name: 'Retry message' }).click()
  await expect(input).toBeEnabled()
  await expect(input).toHaveValue('Good over!')
  await expect.poll(() => attempts).toBe(3)
})
