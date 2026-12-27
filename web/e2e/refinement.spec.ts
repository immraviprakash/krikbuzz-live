import { test, expect } from '@playwright/test'

// On the running demo, all private writes stay inside this browser context.
if (process.env.KRIKBUZZ_UI_ONLY === '1') test.use({ baseURL: 'http://127.0.0.1:8000' })
test.use({ serviceWorkers: 'block' })

test('guest keyboard, narrow navigation and match context', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto('/')
  await expect(page.getByText(/Live simulation/).first()).toBeVisible()
  await page.keyboard.press('Tab')
  await page.keyboard.press('Tab')
  const match = page.getByRole('link', { name: 'Match', exact: true })
  await expect(match).toBeFocused()
  await expect(match).toHaveAttribute('aria-current', 'page')
  await expect(match).toHaveCSS('outline-style', 'solid')
  const trigger = page.getByRole('button', { name: 'Log in', exact: true })
  await trigger.click()
  await expect(page.getByLabel('Email')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(trigger).toBeFocused()
  for (const [width, height] of [
    [1920, 1080],
    [1440, 900],
    [1366, 768],
    [768, 1024],
    [720, 450],
    [390, 844],
    [360, 800],
  ]) {
    await page.setViewportSize({ width, height })
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme })
      await expect(page.locator('html')).toHaveAttribute('data-dark', String(colorScheme === 'dark'))
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
      if (width >= 1366) {
        await expect(page.locator('.ask input:visible')).toBeInViewport({ ratio: 1 })
        if (await page.locator('.delivery').count())
          await expect(page.locator('.delivery').first()).toBeInViewport({ ratio: 1 })
      }
    }
  }
  for (const route of ['Scorecard', 'Predictions', 'Rankings', 'Fan Chat']) {
    const tab = page.getByRole('link', { name: route, exact: true })
    await tab.click()
    await expect(tab).toHaveAttribute('aria-current', 'page')
    await expect(tab).toBeInViewport({ ratio: 0.99 })
    await expect(page.locator('.context-row')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
    if (route === 'Predictions') {
      await expect(page.locator('.stats')).toHaveCount(0)
      const positions = page.locator('.recent-scoring .balls li[aria-label^="Ball "]')
      await expect(positions).toHaveCount(6)
      expect(
        await positions.evaluateAll(
          (nodes) => new Set(nodes.map((n) => n.getBoundingClientRect().top)).size,
        ),
      ).toBe(1)
    }
  }
  await expect(page.getByText(/Local moderation|Local checks/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Log in to chat' })).toBeEnabled()
  await page.getByText('Community guidelines').click()
  await expect(page.getByText('No abuse or personal attacks.')).toBeVisible()
  expect(errors).toEqual([])
})

test('live deliveries keep Ask focus, text, scroll position and a single match socket', async ({
  page,
}) => {
  let count = 0
  page.on('websocket', (ws) => {
    if (ws.url().includes('/ws?matchId=')) count++
  })
  await page.setViewportSize({ width: 1366, height: 768 })
  await page.goto('/')
  await expect(page.getByText(/Live simulation/).first()).toBeVisible()
  const ask = page.getByRole('textbox', { name: 'Ask the match' })
  await ask.fill('How many wickets?')
  const seq = async () => Number(await page.locator('[data-seq]').getAttribute('data-seq'))
  await expect(page.locator('.balls li[aria-label^="Ball "]')).toHaveCount(6)
  await page.evaluate(() => document.fonts.ready)
  await expect(page.locator('.total strong')).toHaveCSS('font-variant-numeric', /tabular-nums/)
  await expect(page.locator('tbody td').first()).toHaveCSS('font-variant-numeric', /tabular-nums/)
  const start = await seq()
  const top = await page.evaluate(() => scrollY)
  await expect.poll(seq, { timeout: 13500 }).toBeGreaterThanOrEqual(start + 3)
  await expect(ask).toBeFocused()
  await expect(ask).toHaveValue('How many wickets?')
  expect(await page.evaluate(() => scrollY)).toBe(top)
  expect(count).toBe(1)
  const displayed = await page
    .locator('[data-delivery]')
    .evaluateAll((ns) => ns.map((n) => n.getAttribute('data-delivery')))
  expect(new Set(displayed).size).toBe(displayed.length)
})

test('isolated account UI, explicit pick confirmation, profile and settings', async ({ page }) => {
  const name = 'LongSyntheticAccountNameForMobileLayoutChecks'
  let signedIn = false
  let posts = 0
  const session = { user: { id: 9999999, role: 'fan', name }, token: 'ui-test-only' }
  const picks: Record<string, unknown>[] = []
  await page.route('**/api/**', async (route) => {
    const request = route.request(),
      path = new URL(request.url()).pathname
    const reply = (json: unknown) => route.fulfill({ json })
    if (path.endsWith('/session')) return reply(signedIn ? session : null)
    if (path.endsWith('/history')) return reply({ matches: [], next: null })
    if (path.endsWith('/career')) return reply({
      matches: Number(picks.length > 0), points: 0, correct: 0, total: 0, bestStreak: 0, recent: [],
    })
    if (path.endsWith('/signup')) return reply({attempt:'mock',retryAfter:60,expiresAt:new Date(Date.now()+300000).toISOString(),serverTime:new Date().toISOString(),destination:'u***@example.test'})
    if (path.endsWith('/signup/verify')) {
      signedIn = true
      return reply(session)
    }
    if (path.endsWith('/logout')) {
      signedIn = false
      return reply({ ok: true })
    }
    if (path.endsWith('/alerts')) return reply({ key: null })
    if (path.endsWith('/predictions')) {
      if (request.method() === 'POST') {
        posts++
        const pick = { ...request.postDataJSON(), status: 'pending', points: null, actual: null }
        picks.push(pick)
        return reply(pick)
      }
      const response = await page.request.get('/api/matches')
      return reply({ cycle: (await response.json())[0].cycle, picks, leaderboard: [] })
    }
    if (request.method() !== 'GET') return route.abort()
    return route.continue()
  })
  await page.goto('/predictions')
  await expect(page.getByText(/Live simulation/).first()).toBeVisible()
  const choice = page.getByRole('button', { name: '6–10', exact: true })
  await expect(choice).toBeEnabled({ timeout: 30000 })
  const before = await page.locator('.predict h2').innerText()
  await choice.click()
  await page.getByText('Log in to predict').click()
  await page.getByText(/New to Krikbuzz/).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Full name').fill(name)
  await dialog.getByLabel('Username', {exact:true}).fill('fan_ui')
  await dialog.getByLabel('Email').fill('ui@example.test')
  await dialog.locator('[name=password]').fill('ui-test-only')
  await dialog.locator('[name=repeat]').fill('ui-test-only')
  await dialog.getByText('Create account').click()
  await dialog.locator('#access-code').fill('123456')
  await dialog.getByText('Verify email').click()
  await expect(dialog).toHaveCount(0)
  expect(posts).toBe(0)
  if ((await page.locator('.predict h2').innerText()) === before)
    await expect(choice).toHaveAttribute('aria-pressed', 'true')
  else {
    await expect(choice).toBeEnabled({ timeout: 30000 })
    await choice.click()
  }
  await page.getByRole('button', { name: /^(Select a run range|Predict .+ runs for Over \d+)/i }).click()
  await expect.poll(() => posts).toBe(1)
  await expect(page.getByRole('cell', { name: /Accepted|Locked/ })).toBeVisible()
  await page.setViewportSize({ width: 360, height: 800 })
  const account = page.getByRole('button', { name: 'Account' })
  await account.click()
  await expect(page.getByText('Log out')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(account).toBeFocused()
  await account.click()
  await page.getByRole('link', { name: 'Profile' }).click()
  await expect(page.locator('[data-seq]')).toHaveCount(0)
  await expect(page.getByRole('heading', { name })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360)
  await page.getByRole('link', { name: 'Settings' }).click()
  await expect(page.locator('[data-seq]')).toHaveCount(0)
  await page.getByRole('button', { name: 'Dark' }).click()
  await page.getByRole('switch', { name: 'Reduced motion' }).check()
  await page.getByRole('switch', { name: 'Use standard cursor' }).check()
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-dark', 'true')
  await expect(page.getByRole('switch', { name: 'Reduced motion' })).toBeChecked()
  await expect(page.getByRole('switch', { name: 'Use standard cursor' })).toBeChecked()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360)
  await page.getByText('Log out').click()
  await page.getByRole('dialog').getByRole('button',{name:'Log out',exact:true}).click()
  await expect(page.getByRole('button', { name: 'Log in', exact: true })).toBeVisible()
})
