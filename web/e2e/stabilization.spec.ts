import { expect, test } from '@playwright/test'

test.use({
  serviceWorkers: 'block',
  reducedMotion: 'reduce',
  viewport: { width: 320, height: 640 },
})

test('keyboard reaches every match tab and resizing retains the active destination', async ({
  page,
}) => {
  await page.goto('/')
  await expect(page.locator('.scoreboard')).toBeVisible()
  const tabs = page.locator('nav a')
  await expect(tabs).toHaveCount(5)
  await tabs.first().focus()
  for (let i = 0; i < 5; i++) {
    const tab = tabs.nth(i)
    if (i) await page.keyboard.press('Tab')
    await expect(tab).toBeFocused()
    await expect(tab).toBeInViewport({ ratio: 0.99 })
    await page.keyboard.press('Enter')
    await expect(tab).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('nav a.active')).toHaveCount(1)
  }
  const active = page.locator('nav a[href="/chat"]')
  for (const width of [768, 430, 390, 375, 360, 320]) {
    await page.setViewportSize({ width, height: 640 })
    await expect(active).toBeInViewport({ ratio: 0.99 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    )
  }
})

test('account routes clear match selection through Back and Forward navigation', async ({
  page,
}) => {
  await page.route('**/api/matches/demo/history', r => r.fulfill({ json: { matches: [], next: null } }))
  await page.route('**/api/matches/demo/career', r => r.fulfill({
    json: { matches: 0, points: 0, correct: 0, total: 0, bestStreak: 0, recent: [] },
  }))
  const user = { id: 14, name: 'Account Fixture', role: 'fan' }
  await page.route('**/api/auth/session', (r) => r.fulfill({ json: { user, token: 'ui-only' } }))
  await page.route('**/api/alerts', (r) => r.fulfill({ json: { key: null } }))
  await page.route('**/api/matches/demo/predictions', async (r) => {
    const [{ cycle }] = await (await page.request.get('/api/matches')).json()
    await r.fulfill({ json: { cycle, picks: [], leaderboard: [] } })
  })
  await page.goto('/rankings')
  const account = page.getByRole('button', { name: 'Account' })
  const selected = page.locator('nav a.active, nav a[aria-current="page"]')
  await expect(selected).toHaveAttribute('href', '/rankings')
  await account.press('Enter')
  await page.keyboard.press('Tab')
  await page.getByRole('link', { name: 'Profile', exact: true }).press('Enter')
  const profile = page.getByRole('heading', { name: user.name })
  await expect(profile).toBeVisible()
  await expect(selected).toHaveCount(0)
  await expect
    .poll(() =>
      page
        .locator('nav a')
        .evaluateAll((links) =>
          links.every((link) => getComputedStyle(link, '::after').opacity === '0'),
        ),
    )
    .toBe(true)
  await page.getByRole('link', { name: 'Settings', exact: true }).click()
  await expect(page.locator('.settings')).toBeVisible()
  await expect(selected).toHaveCount(0)
  await page.goBack()
  await expect(profile).toBeVisible()
  await expect(selected).toHaveCount(0)
  await page.goBack()
  await expect(selected).toHaveAttribute('href', '/rankings')
  await page.goForward()
  await expect(profile).toBeVisible()
  await expect(selected).toHaveCount(0)
  await account.click()
  await page.keyboard.press('Escape')
  await expect(account).toBeFocused()
})

test('empty guest chat keeps the draft and restores focus after login dismissal', async ({
  page,
}) => {
  let posts = 0
  await page.route('**/api/matches/demo/chat*', (r) => {
    if (r.request().method() === 'POST') posts++
    return r.fulfill({ json: { messages: [], moderation: true, aiModeration: false } })
  })
  await page.goto('/chat')
  const input = page.getByRole('textbox', { name: 'Message', exact: true })
  const login = page.getByRole('button', { name: 'Log in to chat' })
  await expect(login).toBeEnabled()
  await expect(page.locator('.thread article')).toHaveCount(0)
  await input.fill('What a finish!')
  await page.setViewportSize({ width: 320, height: 380 })
  await input.scrollIntoViewIfNeeded()
  await expect(input).toBeInViewport({ ratio: 0.99 })
  await login.click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(login).toBeFocused()
  await expect(input).toHaveValue('What a finish!')
  expect(posts).toBe(0)
  await page.setViewportSize({ width: 1280, height: 800 })
  await login.hover()
  const labelHeight = await login.evaluate((button) => {
    const range = document.createRange()
    range.selectNodeContents(button)
    return range.getBoundingClientRect().height
  })
  expect(labelHeight).toBeLessThan(28)
})

test('double-digit over with boundaries, two wickets and extras has distinct labels', async ({
  page,
}) => {
  const snapshot = { cycle: 43, battingOrder: ['Mumbai Waves', 'Bengaluru Bolts'] }
  // Previous nine overs are complete. The final over has a wide, NB+4, two
  // wickets and 28 runs, and all eight events must remain individually visible.
  const bowler = 'G. Nair'
  const pair = ['S. Kale', 'V. Anand'] as const
  const batter = { r: 0, b: 0, four: 0, six: 0, out: null }
  let runs = 0,
    legalBalls = 54,
    wickets = 0
  const balls = ['wd', 'nb4', '4', '6', '6', 'W', 'W', '6'].map((outcome, i) => {
    const legal = i > 1
    const batterRuns = outcome === 'nb4' ? 4 : Number(outcome) || 0
    const extras = Number(!legal)
    const ballInOver = legalBalls - 53
    const striker = [pair[1], 'D. Joshi', 'P. Shah'][wickets]
    legalBalls += Number(legal)
    wickets += Number(outcome === 'W')
    runs += extras + batterRuns
    return {
      seq: 55 + i,
      cycle: snapshot.cycle,
      innings: 1,
      over: 10,
      bowler,
      striker,
      legal,
      batterRuns,
      extras,
      wicket: outcome === 'W',
      totalRuns: extras + batterRuns,
      ballInOver,
      outcome,
      overRuns: runs,
      score: { runs, legalBalls, wickets },
    }
  })
  const card = {
    number: 1,
    wd: 1,
    nb: 1,
    legalBalls,
    runs,
    wickets,
    freeHit: false,
    ended: false,
    falls: [
      ['V. Anand', 22, 58],
      ['D. Joshi', 22, 59],
    ],
    overs: [...Array(9).fill(0), runs],
    active: [pair[0], 'P. Shah'],
    bowler,
    partnership: [6, 1],
    bowl: { [bowler]: { r: runs, b: 6, w: wickets } },
    bat: {
      [pair[0]]: { ...batter, b: 30 },
      [pair[1]]: { ...batter, r: 20, b: 29, four: 2, six: 2, out: 'b ' + bowler },
      'D. Joshi': { ...batter, b: 1, out: 'b ' + bowler },
      'P. Shah': { ...batter, r: 6, b: 1, six: 1 },
    },
  }
  await page.route('**/api/matches/demo/snapshot', (r) =>
    r.fulfill({
      json: {
        ...snapshot,
        lastSeq: 62,
        balls,
        cards: [card],
        result: null,
        window: { innings: 1, over: 11 },
      },
    }),
  )
  await page.route('**/api/matches/demo/recent?*', (r) => r.fulfill({ json: [] }))
  await page.route('**/api/matches/demo/enrichments?*', (r) => r.fulfill({ json: [] }))
  await page.routeWebSocket('**/ws?*', (ws) => ws.send(JSON.stringify({ type: 'ready' })))
  await page.goto('/')
  const tile = page.locator('.tile[data-over="10"]')
  await expect(tile.locator('strong')).toHaveText('28')
  await expect(tile.locator('i')).toHaveText('2W')
  await expect(tile.locator('.boundary-marks span')).toHaveText(['4', '6'])
  await page.evaluate(() => document.fonts.ready)
  await tile.focus()
  await page.keyboard.press('Enter')
  const preview = page.locator('.over-preview.pinned')
  await expect(preview).toBeInViewport({ ratio: 0.99 })
  await expect(preview.locator('li')).toHaveCount(8)
  await page.keyboard.press('Escape')
  await expect(tile).toBeFocused()
  await expect(tile).toBeInViewport({ ratio: 0.99 })
  const overlaps = await tile.evaluate((el) => {
    const labels = el.querySelectorAll('strong, span:not(.boundary-marks), i')
    const boxes: DOMRect[] = []
    for (const label of labels) {
      const range = document.createRange()
      range.selectNodeContents(label)
      const box = range.getBoundingClientRect()
      if (
        boxes.some(
          (other) =>
            Math.min(box.right, other.right) - Math.max(box.left, other.left) > 0.5 &&
            Math.min(box.bottom, other.bottom) - Math.max(box.top, other.top) > 1,
        )
      )
        return true
      boxes.push(box)
    }
    return false
  })
  expect(overlaps).toBe(false)
  await page.locator('.insights-button').click()
  await expect(page.locator('.marker')).toBeVisible()
  await expect(page.locator('.chart-controls button').nth(9)).toHaveAccessibleName(/28 runs.*2W/)
})
