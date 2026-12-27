import { register } from './mail'
import { expect, test } from '@playwright/test'

test.use({ serviceWorkers: 'block' })

if (process.env.KRIKBUZZ_BROWSER_FIXTURE === '1') {
  test('account validation, login, refresh, and server-expired session', async ({ page }) => {
    const demo = {
      name: 'Practice Fan',
      email: 'practice@example.test',
      password: 'fixture-access-only',
    }
    const signup = await register(page.request, { data: demo })
    expect(signup.status()).toBe(200)
    const token = (await signup.json()).token
    await page.request.post('/api/auth/logout', { headers: { Authorization: 'Bearer ' + token } })
    await page.goto('/')
    await page.getByRole('button', { name: 'Log in', exact: true }).click()
    const box = page.getByRole('dialog')
    await box.getByText(/New to Krikbuzz/).click()
    await box.locator('[name=username]').fill('PrAcTiCe')
    await box.locator('[name=name]').fill(demo.name)
    await box.locator('[name=email]').fill(demo.email)
    await box.locator('[name=password]').fill(demo.password)
    await box.locator('[name=repeat]').fill('unmatched')
    await box.getByText('Create account').click()
    await expect(box.getByRole('alert')).toContainText('Passwords must match')
    await box.locator('[name=repeat]').fill(demo.password)
    await box.getByText('Create account').click()
    await expect(box.getByRole('alert')).toContainText('reserved or taken')
    await box.getByText(/Already registered/).click()
    await box.locator('[name=email]').fill(demo.email)
    const pass = box.locator('[name=password]')
    await pass.fill('invalid-fixture')
    await pass.press('Enter')
    await expect(box.getByRole('alert')).toContainText('Invalid email, username or password')
    await pass.fill(demo.password)
    await pass.press('Enter')
    await expect(box).toHaveCount(0)
    await page.goto('/profile')
    await expect(page.getByRole('heading', { name: demo.name })).toBeVisible()
    const restored = await page.request.post('/api/auth/session', { data: {} })
    const expired = await page.request.post('/api/auth/logout', {
      headers: { Authorization: 'Bearer ' + (await restored.json()).token },
    })
    expect(expired.status()).toBe(200)
    await page.evaluate(() => window.dispatchEvent(new Event('live:rankings')))
    await expect(page.getByText(/Session expired/)).toBeVisible()
    await expect(page.getByText('Log in to view your account')).toBeVisible()
  })
}

test('Ask handles provider fallback, clear, refusal, and simulated AI result', async ({ page }) => {
  let index = 0
  await page.route('**/api/matches/demo/ask', async (r) => {
    const m = (await (await page.request.get('/api/matches')).json())[0]
    const card = m.cards.at(-1)
    const mode = ['unavailable', 'ai'][index++]
    if (!mode) return r.continue()
    await r.fulfill({
      json: {
        answer: 'Score ' + card.runs + '/' + card.wickets,
        mode,
        source: {
          cycle: m.cycle,
          innings: m.innings,
          overs: Math.floor(card.legalBalls / 6) + '.' + (card.legalBalls % 6),
          seq: m.lastSeq,
        },
      },
    })
  })
  await page.goto('/')
  await page.getByText('Who is the top scorer?').click()
  const box = page.locator('.ask')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(box.getByText(/AI unavailable/)).toBeVisible()
  const question = box.getByRole('textbox')
  await question.fill('Current score?')
  await question.press('Enter')
  await expect(box.getByText(/AI assisted/)).toBeVisible()
  await box.getByRole('button', { name: 'Clear conversation' }).click()
  await expect(box.getByText(/As of/)).toHaveCount(0)
  await question.fill('Who will win the next tournament?')
  await question.press('Enter')
  await expect(box.getByText(/Verified facts/)).toBeVisible()
  await expect(box.locator('[aria-live] p')).toHaveText(/only answer questions grounded/i)
})

test('inline answers keep their own over and remaining ball count', async ({ page }) => {
  let replies = 0
  await page.route('**/api/matches/demo/ask', async (r) => {
    const m = (await (await page.request.get('/api/matches')).json())[0]
    const first = replies++ === 0
    await r.fulfill({ json: {
      answer: first ? '74 legal balls remaining.' : '11.5 overs remaining (71 legal balls).',
      mode: 'deterministic',
      source: { cycle: m.cycle, innings: m.innings, overs: first ? '7.4' : '8.1', seq: first ? 46 : 49 }
    } })
  })
  await page.setViewportSize({ width: 320, height: 660 })
  await page.goto('/')
  const input = page.getByRole('textbox', { name: 'Ask the match' })
  const turns = page.locator('.ask article')
  for (const [index, q] of ['Balls left?', 'Overs remaining?'].entries()) {
    await input.fill(q)
    await input.press('Enter')
    await expect(turns).toHaveCount(index + 1)
    await expect(input).toBeFocused()
  }
  await page.getByRole('button', { name: 'Expand conversation' }).click()
  await expect(page.getByRole('button', { name: 'Collapse conversation' })).toBeVisible()
  await expect(turns.first()).toContainText(/As of 8.1 overs.*11 overs and 5 balls remaining .*71 legal balls/)
  await expect(turns.last()).toContainText(/As of 7.4 overs.*12 overs and 2 balls remaining .*74 legal balls/)
})

test('earlier chat pages, duplicate events, reading position, draft and jump to latest', async ({
  page,
}) => {
  const make = (id: number) => ({
    id,
    uid: 1,
    name: 'Fan',
    text: 'Message ' + id,
    created: '2026-12-22T12:00:00Z',
  })
  await page.route('**/api/matches/demo/chat*', (r) => {
    const end = Number(new URL(r.request().url()).searchParams.get('before') || 81)
    return r.fulfill({
      json: {
        messages: Array.from({ length: 40 }, (_, i) => make(i + end - 40)),
        moderation: true,
      },
    })
  })
  await page.goto('/chat')
  const thread = page.locator('.thread')
  const input = page.getByRole('textbox', { name: 'Message', exact: true })
  await expect(thread.locator('article')).toHaveCount(40)
  await input.fill('Unsent message')
  await thread.evaluate((t) => (t.scrollTop = 0))
  await thread.getByText('Earlier messages').click()
  await expect(thread.locator('article')).toHaveCount(80)
  const position = await thread.evaluate((t) => t.scrollTop)
  expect(position).toBeGreaterThan(0)
  await page.evaluate((m) => {
    for (let i = 0; i < 2; i++) dispatchEvent(new CustomEvent('live:chat', { detail: m }))
  }, make(81))
  await expect(thread.locator('article')).toHaveCount(81)
  await expect(input).toHaveValue('Unsent message')
  expect(Math.abs((await thread.evaluate((t) => t.scrollTop)) - position)).toBeLessThan(2)
  await page.getByText(/New messages/).click()
  await expect(thread.getByText('Message 81')).toBeInViewport()
})
