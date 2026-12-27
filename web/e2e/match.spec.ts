import { test, expect, type Page, type WebSocketRoute } from '@playwright/test'

if (process.env.KRIKBUZZ_UI_ONLY === '1') test.use({ baseURL: 'http://127.0.0.1:8000' })
test.use({ serviceWorkers: 'block', reducedMotion: 'reduce' })

async function fixture(page: Page) {
  const bat = { r: 0, b: 0, four: 0, six: 0, out: null }
  const base = {
    wd: 1,
    nb: 1,
    freeHit: false,
    partnership: [2, 1],
    active: ['N. Rao', 'V. Das'],
    bat: { 'N. Rao': bat, 'V. Das': bat },
    bowl: {},
    ended: false,
  }
  let runs = 0,
    legalBalls = 0
  const balls = ['wd', 'nb4', '0', 'W', '1', '2', '6', '1'].map((outcome, i) => {
    const legal = !outcome.startsWith('nb') && outcome !== 'wd'
    const batterRuns = outcome === 'nb4' ? 4 : Number(outcome) || 0
    const extras = legal ? 0 : 1,
      totalRuns = extras + batterRuns
    const ballInOver = legalBalls + 1
    if (legal) legalBalls++
    runs += totalRuns
    return {
      seq: i + 1,
      cycle: 3,
      innings: 1,
      over: 1,
      ballInOver,
      batterRuns,
      totalRuns,
      extras,
      legal,
      overRuns: runs,
      outcome,
      wicket: outcome === 'W',
      striker: 'D. Singh',
      bowler: 'K. Patel',
      score: { runs, legalBalls, wickets: i >= 3 ? 1 : 0 },
    }
  })
  const snapshot = {
    balls,
    cards: [
      {
        ...base,
        number: 1,
        runs,
        legalBalls,
        wickets: 1,
        overs: [runs],
        falls: [['D. Singh', 6, 2]],
      },
    ],
    cycle: 3,
    lastSeq: 8,
    window: { innings: 1, over: 2 },
  }
  let socket: WebSocketRoute
  await page.route('**/api/matches/demo/snapshot', (r) => r.fulfill({ json: snapshot }))
  await page.route('**/api/matches/demo/recent?*', (r) =>
    r.fulfill({ json: balls.slice().reverse() }),
  )
  await page.routeWebSocket('**/ws?*', (ws) => {
    socket = ws
    ws.send(JSON.stringify({ type: 'ready' }))
  })
  await page.goto('/')
  await expect(page.getByText(/Live simulation/).first()).toBeVisible()
  return () =>
    socket.send(
      JSON.stringify({
        ...balls[4],
        seq: 9,
        type: 'ball',
        innings: 2,
        ballInOver: 1,
        score: { runs: 1, legalBalls: 1, wickets: 0 },
        overRuns: 1,
        patch: {
          ...base,
          wd: 0,
          nb: 0,
          active: ['S. Kale', 'V. Anand'],
          bat: { 'S. Kale': bat, 'V. Anand': bat },
        },
        striker: 'S. Kale',
        bowler: undefined,
      }),
    )
}
test('over details, filters, chart, and live innings switch', async ({ page }) => {
  const switchSide = await fixture(page)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect(page.locator('.field-ball')).toBeHidden()
  await expect(page.locator('main')).toHaveCSS('cursor', /cricket-bat\.svg.*3 3, auto/)
  await expect(page.locator('.total strong')).toHaveCSS('cursor', 'auto')
  await expect(page.locator('nav a').first()).not.toHaveCSS('cursor', /cricket-bat/)
  await expect(page.locator('.batting .strike')).toHaveCount(1)
  await expect(page.locator('.batting th:has(.strike)')).toContainText('N. Rao')
  await expect(page.locator('.total strong')).toHaveCSS('color', 'rgb(171, 67, 9)')
  await expect(page.locator('.tile')).toHaveCount(20)
  await expect(page.locator('.tile i')).toHaveText('W')
  const tile = page.locator('.tile').first()
  const marks = await tile.locator('.boundary-marks').boundingBox()
  const total = await tile.locator('strong').evaluate((el) => {
    const r = document.createRange()
    r.selectNodeContents(el)
    return r.getBoundingClientRect().right
  })
  expect(marks!.x).toBeGreaterThan(total)
  await expect(page.locator('.tile:disabled')).toHaveCount(19)
  await expect(page.locator('.balls li')).toHaveCount(8)
  await expect(page.locator('.balls .indicator.extra')).toHaveText(['1Wd', '4Nb'])
  await expect(page.locator('.delivery .indicator.extra')).toHaveText(['4Nb', '1Wd'])
  const boundary = page.locator('.scoreboard .indicator.four')
  await boundary.hover()
  await expect(page.locator('.ball-detail')).toContainText('4 off the bat + 1 no-ball')
  await page.mouse.move(0,0)
  await page.locator('.scoreboard .indicator').first().focus()
  await page.keyboard.press('Tab')
  await expect(page.locator('.ball-detail')).toContainText('5 runs')
  await page.keyboard.press('Escape')
  await expect(page.locator('.ball-detail')).toHaveCount(0)
  const first = page.locator('.tile').first()
  await first.hover()
  await expect(page.locator('.over-preview li')).toHaveCount(8)
  await expect(page.locator('.preview-score b')).toHaveText('16/1')
  await expect(page.locator('.over-preview .extra')).toHaveText(['1Wd', '4Nb'])
  await first.click()
  await page.mouse.move(1, 1)
  await expect(page.locator('.over-preview.pinned')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(first).toBeFocused()
  await expect(page.locator('.over-preview')).toHaveCount(0)
  await page.keyboard.press('Shift+Tab')
  await page.keyboard.press('Tab')
  await expect(page.locator('.over-preview')).toBeVisible()
  await page.keyboard.press('Enter')
  await expect(page.getByLabel('Close over')).toHaveCount(0)
  await first.click()
  await expect(page.locator('.over-preview')).toHaveCount(0)
  await page.getByRole('button', { name: 'Boundaries', exact: true }).click()
  await expect(page.locator('.delivery')).toHaveCount(2)
  await page.locator('.filters').getByText('Wickets').click()
  await expect(page.locator('.delivery')).toHaveCount(1)
  await page.locator('.insights-button').click()
  await expect(page.locator('.marker')).toHaveCount(1)
  switchSide()
  await expect(page.locator('.batting th:has(.strike)')).toContainText('S. Kale')
  await expect(page.locator('.total strong')).toHaveCSS('color', 'rgb(23, 77, 181)')
  await expect(page.locator('.projected')).toHaveCount(0)
  await expect(page.locator('.tile.current strong')).toHaveText('1')
  await page.getByText('Progression').click()
  await expect(page.locator('.chart-key')).toContainText('Bulls 6')
  const picker = page.getByRole('button', { name: /History innings/ })
  await picker.press('Enter')
  await expect(page.getByRole('menuitemradio', { checked: true })).toContainText('Innings 2')
  await page.keyboard.press('Escape')
  await expect(picker).toBeFocused()
  await picker.press('ArrowDown')
  await page.keyboard.press('Home')
  await page.keyboard.press('Enter')
  await expect(picker).toBeFocused()
  await expect(picker).toContainText('Innings 1')
  await expect(first).not.toHaveAttribute('title')
  await expect(first.locator('strong')).toHaveText('16')
  await page.emulateMedia({ colorScheme: 'dark' })
  await expect(page.locator('.total strong')).toHaveCSS('color', 'rgb(115, 174, 255)')
  await page.getByText('Progression').click()
  await expect(page.locator('.plot polyline')).toHaveCount(2)
})
test('synthetic enrichment replaces one delivery with an attributed line', async ({ page }) => {
  await page.route('**/api/matches/demo/enrichments?*', (r) =>
    r.fulfill({
      json: [
        { cycle: 2, innings: 1, seq: 8, text: 'Expired cycle', commentStatus: 'ai' },
        {
          cycle: 3,
          innings: 1,
          seq: 8,
          text: 'D. Singh takes a single off K. Patel.',
          commentStatus: 'ai',
        },
      ],
    }),
  )
  await fixture(page)
  await expect(page.locator('[data-delivery="8"]')).toHaveCount(1)
  await expect(page.locator('[data-delivery="8"]')).toContainText(
    'D. Singh takes a single off K. Patel.',
  )
  await expect(page.locator('[data-delivery="8"]')).toContainText('AI assisted')
  await expect(page.getByText('Expired cycle')).toHaveCount(0)
})

test('narrow over sheet fits and dismisses outside', async ({ browser, baseURL }) => {
  const page = await browser.newPage({
    baseURL,
    hasTouch: true,
    viewport: { width: 360, height: 680 },
    serviceWorkers: 'block',
  })
  try {
    await fixture(page)
    await page.locator('.tile').first().tap()
    await expect(page.getByRole('dialog')).toBeInViewport({ ratio: 1 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(360)
    await page.touchscreen.tap(8, 10)
    await expect(page.getByRole('dialog')).toHaveCount(0)
  } finally {
    await page.close()
  }
})
test('pending and void picks do not change accuracy or streak', async ({ page }) => {
  const user = { id: 15, name: 'Test fan', role: 'fan' }
  await page.route('**/api/auth/session', (r) =>
    r.fulfill({ json: { user, token: 'local-ui-only' } }),
  )
  await page.route('**/api/matches/demo/predictions', (r) =>
    r.fulfill({
      json: {
        cycle: 3,
        leaderboard: [{ ...user, rank: 1, points: 13, total: 2, correct: 1 }],
        picks: [
          { over: 1, status: 'settled', actual: 12, points: 3 },
          { over: 2, status: 'settled', actual: 8, points: 10 },
          { over: 3, status: 'void', actual: null, points: null },
          { over: 4, status: 'pending', actual: null, points: null },
        ].map((p) => ({ ...p, bucket: '6-10', innings: 1 })),
      },
    }),
  )
  await fixture(page)
  await page.locator('nav a[href="/rankings"]').click()
  await expect(page.locator('.accuracy')).toContainText('Accuracy 50% · Correct streak 1')
  await expect(page.locator('.ranks .hot')).toContainText('(You)')
  await expect(page.getByText(/awaiting settlement/)).toBeVisible()
  await page.locator('nav a[href="/predictions"]').click()
  await expect(page.getByRole('cell', { name: 'Void' })).toBeVisible()
  await expect(page.getByRole('cell', { name: 'Locked' })).toBeVisible()
})

test('floating score drags, persists, minimises and returns to the score', async ({page}) => {
  await page.setViewportSize({width: 1440, height: 740})
  await fixture(page)
  const score = page.locator('.floating-score')
  const grip = score.getByRole('link')
  await page.evaluate(() => scrollTo(0, document.body.scrollHeight))
  await expect(grip).toBeVisible()
  const r = (await grip.boundingBox())!
  await page.mouse.move(r.x + 9, r.y + 9)
  await expect(grip).toHaveCSS('cursor', 'grab')
  await page.mouse.down()
  await page.mouse.move(r.x + 12, r.y + 12)
  await expect(grip).toHaveCSS('cursor', 'grab')
  await page.mouse.move(420, 520, { steps: 8 })
  await expect(grip).toHaveCSS('cursor', 'grabbing')
  await page.mouse.up()
  expect((await score.boundingBox())!.x).toBeLessThan(500)
  await expect(score).toBeVisible()
  await expect(score.locator('[title]')).toHaveCount(0)
  await grip.press('ArrowLeft')
  await grip.press('Tab')
  const tip = score.getByRole('tooltip')
  await expect(tip).toHaveText('Minimise')
  await page.keyboard.press('Escape')
  await expect(tip).toHaveCount(0)
  const saved = (await score.boundingBox())!.x
  await score.getByLabel('Minimise score').click()
  await expect(score).toHaveAttribute('data-mini','true')
  await score.getByLabel('Expand score').click()
  await page.reload()
  await page.waitForSelector('[data-seq]')
  await page.evaluate(() => scrollTo(0, document.body.scrollHeight))
  await expect(grip).toBeVisible()
  expect((await score.boundingBox())!.x).toBeCloseTo(saved, 0)
  await score.getByLabel('Reset score position').click()
  await score.getByRole('link').click()
  await expect(score).toHaveAttribute('inert','')
  await expect(page.locator('.scoreboard')).toBeInViewport()
})

test('the field ball follows mouse strokes and stops for reduced motion', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await fixture(page)
  const ball = page.locator('.field-ball')
  await expect(ball).toBeVisible()
  await expect(ball).toHaveCSS('pointer-events', 'none')
  const y = () => ball.evaluate((el) => el.getBoundingClientRect().y)
  const start = await y()
  await page.mouse.move(40, 280)
  await page.mouse.move(40, 590, { steps: 16 })
  await expect.poll(y).toBeGreaterThan(start + 5)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect(ball).toBeHidden()
})

test('Fan Chat keeps field gaps, typing and nested controls separate', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.route('**/api/matches/demo/chat*', route => route.fulfill({ json: {
    moderation: true, aiModeration: false,
    messages: [{ id: 1, cycle: 3, uid: 3, name: 'Fan', text: 'Good shot', created: new Date().toISOString() }],
  } }))
  await fixture(page)
  await page.locator('nav a[href="/chat"]').click()
  const bat = /cricket-bat[.]svg/
  for (const selector of ['.chat', '.thread', '.conversation h1 svg', '.chat-message', '.chat-message p']) {
    await expect(page.locator(selector).first()).toHaveCSS('cursor', bat)
  }
  await expect(page.locator('.chat-message p span').first()).toHaveCSS('cursor', 'text')
  await expect(page.locator('.guidelines summary svg')).toHaveCSS('cursor', 'pointer')
  const input = page.locator('.conversation input')
  await expect(input).toHaveCSS('cursor', 'text')
  await expect(page.locator('.conversation .field')).toHaveCSS('cursor', 'text')
  await input.focus()
  const ball = page.locator('.field-ball')
  const position = await ball.getAttribute('style')
  await input.fill('A draft')
  await page.mouse.move(12, 400, { steps: 15 })
  await expect(ball).toHaveAttribute('style', position!)
  await expect(input).toBeFocused()
})
